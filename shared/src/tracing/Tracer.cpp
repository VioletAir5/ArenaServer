/** @file
 * @brief Exports fixed-size OTLP/HTTP JSON records through a local
 * socket.
 */
#include "tracing/Tracer.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <limits>
#include <new>
#include <stdexcept>
#include <utility>

#include "logging/UnixDatagramSink.h"

namespace arena::tracing
{
namespace
{
constexpr char hexDigits[] = "0123456789abcdef";
constexpr std::size_t maxNameBytes = 64;

std::string_view serviceName(Service service) noexcept
{
    switch (service)
    {
    case Service::Gateway:
        return "gateway";
    case Service::Lobby:
        return "lobby";
    case Service::Auth:
        return "auth";
    case Service::Room:
        return "room";
    case Service::Storage:
        return "storage";
    }
    return {};
}

bool validKind(SpanKind kind) noexcept
{
    switch (kind)
    {
    case SpanKind::Internal:
    case SpanKind::Server:
    case SpanKind::Client:
        return true;
    }
    return false;
}

bool nameByte(char value) noexcept
{
    return (value >= 'a' && value <= 'z') ||
           (value >= 'A' && value <= 'Z') ||
           (value >= '0' && value <= '9') || value == '.' ||
           value == '-' || value == '_' || value == '/';
}

unsigned hexValue(char value) noexcept
{
    return value <= '9' ? value - '0' : value - 'a' + 10;
}

std::optional<TraceParent> childContext(const TraceParent& parent
) noexcept
{
    std::array<unsigned char, 8> random{};
    if (RAND_bytes(random.data(), static_cast<int>(random.size())) !=
        1)
        return std::nullopt;
    std::array<char, 55> wire{};
    const auto original = parent.view();
    std::copy(original.begin(), original.end(), wire.begin());
    for (std::size_t index = 0; index < random.size(); ++index)
    {
        wire[36 + index * 2] = hexDigits[random[index] >> 4];
        wire[37 + index * 2] = hexDigits[random[index] & 15];
    }
    if (std::string_view(wire.data() + 36, 16) == parent.parentId())
        return std::nullopt;
    // Send recording spans to the collector for its tail decision.
    wire[54] = hexDigits[hexValue(wire[54]) | 1];
    return parseTraceParent({wire.data(), wire.size()});
}

template <typename Duration>
std::uint64_t positiveNanos(Duration elapsed) noexcept
{
    const auto
        nanos = std::chrono::duration_cast<std::chrono::nanoseconds>(
                    elapsed
        )
                    .count();
    return nanos > 0 ? static_cast<std::uint64_t>(nanos) : 0;
}

/** @brief Writes one compact export request within a stack buffer. */
class OtlpRecord
{
public:
    void append(std::string_view value) noexcept
    {
        if (value.size() > m_bytes.size() - m_size)
        {
            m_failed = true;
            return;
        }
        std::copy(
            value.begin(),
            value.end(),
            m_bytes.data() + m_size
        );
        m_size += value.size();
    }

    void number(std::uint64_t value) noexcept
    {
        const auto* begin = m_bytes.data();
        const auto result = std::to_chars(
            m_bytes.data() + m_size,
            m_bytes.data() + m_bytes.size(),
            value
        );
        if (result.ec == std::errc{})
            m_size = static_cast<std::size_t>(result.ptr - begin);
        else
            m_failed = true;
    }

    std::string_view view() const noexcept
    {
        return m_failed ? std::string_view{}
                        : std::string_view(m_bytes.data(), m_size);
    }

private:
    /// Only fixed-size typed fields and the bounded name are
    /// serialized.
    std::array<char, 1024> m_bytes;
    /// Actual extent of structural, string and integer bytes.
    std::size_t m_size{0};
    /// Capacity failures prevent any partial record from leaving.
    bool m_failed{false};
};

static_assert(1024 <= logging::maxRecordBytes);
} // namespace

namespace detail
{
struct TracerState
{
    TracerState(
        std::string_view name, logging::StructuredLog::Write sink
    )
        : service(name)
        , write(std::move(sink))
    {
    }

    /// Fixed resource label with static lifetime.
    const std::string_view service;
    /// Owns the socket once and preserves concurrency on the live
    /// path.
    const logging::StructuredLog::Write write;
    /// Counter changes never synchronize with request execution.
    std::atomic<std::uint64_t> started{0}, exported{0}, dropped{0};
};
struct SpanState
{
    SpanState(
        std::shared_ptr<TracerState> tracer,
        TraceParent context,
        std::string_view name,
        SpanKind kind,
        const TraceParent* parent
    ) noexcept
        : tracer(std::move(tracer))
        , context(context)
        , nameSize(name.size())
        , kind(kind)
        , startUnixNs(positiveNanos(
              std::chrono::system_clock::now().time_since_epoch()
          ))
        , start(std::chrono::steady_clock::now())
    {
        std::copy(name.begin(), name.end(), nameBytes.begin());
        if (parent)
        {
            const auto id = parent->parentId();
            std::copy(id.begin(), id.end(), parentId.begin());
        }
    }

    /// Nonempty until the terminal event claims the span.
    std::shared_ptr<TracerState> tracer;
    /// Owned child context, including this span's ID.
    const std::optional<TraceParent> context;
    /// Borrow-free parent span ID, empty for roots.
    std::array<char, 16> parentId{};
    /// Bounded instrumentation name copied at start.
    std::array<char, maxNameBytes> nameBytes;
    /// Number of occupied bytes in the name array.
    const std::size_t nameSize;
    /// OTLP span kind of the operation.
    const SpanKind kind;
    /// OTLP start timestamp in nanoseconds since UNIX epoch.
    const std::uint64_t startUnixNs;
    /// Monotonic start used for elapsed time.
    const std::chrono::steady_clock::time_point start;
};
} // namespace detail

Span::Span() noexcept = default;

Span::Span(std::unique_ptr<detail::SpanState> state) noexcept
    : m_state(std::move(state))
{
}

Span::Span(Span&& other) noexcept = default;

Span& Span::operator=(Span&& other) noexcept
{
    if (this != &other)
    {
        finish(true);
        m_state = std::move(other.m_state);
    }
    return *this;
}

const std::optional<TraceParent>& Span::context() const noexcept
{
    static const std::optional<TraceParent> empty;
    return m_state ? m_state->context : empty;
}

Span::~Span() noexcept
{
    finish(true);
}

void Span::finish(bool error) noexcept
{
    if (!m_state || !m_state->tracer)
        return;
    const auto owner = std::move(m_state->tracer);
    const auto& span = *m_state;
    const auto duration = positiveNanos(
        std::chrono::steady_clock::now() - span.start
    );
    const auto end = span.startUnixNs +
                     std::min(
                         duration,
                         std::numeric_limits<std::uint64_t>::max() -
                             span.startUnixNs
                     );
    OtlpRecord record;
    record.append(
        R"({"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":")"
    );
    record.append(owner->service);
    record.append(
        R"("}}]},"scopeSpans":[{"scope":{"name":"arena.tracing"},"spans":[{"traceId":")"
    );
    record.append(span.context->traceId());
    record.append(R"(","spanId":")");
    record.append(span.context->parentId());
    if (span.parentId.front() != '\0')
    {
        record.append(R"(","parentSpanId":")");
        record.append({span.parentId.data(), span.parentId.size()});
    }
    record.append(R"(","name":")");
    record.append({span.nameBytes.data(), span.nameSize});
    record.append(R"(","kind":)");
    record.number(static_cast<std::uint8_t>(span.kind));
    record.append(R"(,"flags":)");
    const auto wire = span.context->view();
    record.number(hexValue(wire[53]) * 16 + hexValue(wire[54]));
    record.append(R"(,"startTimeUnixNano":")");
    record.number(span.startUnixNs);
    record.append(R"(","endTimeUnixNano":")");
    record.number(end);
    record.append(R"(","status":{"code":)");
    record.number(error ? 2 : 1);
    record.append("}}]}]}]}\n");
    const auto bytes = record.view();
    if (!bytes.empty())
        try
        {
            const auto result = owner->write(bytes);
            if (result.state == logging::WriteState::Progress &&
                result.consumed == bytes.size())
            {
                owner->exported.fetch_add(
                    1,
                    std::memory_order_relaxed
                );
                return;
            }
        }
        catch (...)
        {
            // In-process observation cannot fail the original
            // operation.
        }
    owner->dropped.fetch_add(1, std::memory_order_relaxed);
}

Tracer::Tracer(Service service, logging::StructuredLog::Write write)
{
    const auto name = serviceName(service);
    if (name.empty() || !write)
        throw std::invalid_argument(
            "invalid span tracer configuration"
        );
    m_state = std::make_shared<detail::TracerState>(
        name,
        std::move(write)
    );
}

Span Tracer::start(
    std::string_view name, SpanKind kind, const TraceParent* parent
) const noexcept
{
    if (!name.empty() && name.size() <= maxNameBytes &&
        std::all_of(name.begin(), name.end(), nameByte) &&
        validKind(kind))
    {
        const auto context = parent ? childContext(*parent)
                                    : makeTraceParent(true);
        if (context)
        {
            std::unique_ptr<detail::SpanState> span(new (std::nothrow
            ) detail::SpanState(m_state, *context, name, kind, parent)
            );
            if (span)
            {
                m_state->started.fetch_add(
                    1,
                    std::memory_order_relaxed
                );
                return Span(std::move(span));
            }
        }
    }
    m_state->dropped.fetch_add(1, std::memory_order_relaxed);
    return {};
}

Tracer::Stats Tracer::stats() const noexcept
{
    return {
        m_state->started.load(std::memory_order_relaxed),
        m_state->exported.load(std::memory_order_relaxed),
        m_state->dropped.load(std::memory_order_relaxed)};
}

std::shared_ptr<Tracer> configuredTracer(Service service)
{
    const auto* path = std::getenv("ARENA_TRACE_SPAN_SOCKET");
    if (!path)
        return {};
    return std::make_shared<Tracer>(
        service,
        logging::unixDatagramWriter(path)
    );
}
} // namespace arena::tracing
