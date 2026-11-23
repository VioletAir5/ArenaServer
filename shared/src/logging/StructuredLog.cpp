/** @file
 * @brief Encodes a finite event schema and retains bounded sink work.
 */
#include "logging/StructuredLog.h"

#include <algorithm>
#include <charconv>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <utility>
#include <vector>

#include <openssl/evp.h>
#include <openssl/rand.h>

namespace arena::logging
{
namespace
{
constexpr std::array<ErrorDescriptor, rpcStatusCount> catalog{
    {{"OK", Severity::Info, Retryability::Never, false},
     {"INVALID_ARGUMENT",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"NOT_FOUND", Severity::Info, Retryability::ExplicitOnly, false},
     {"UNAVAILABLE",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"OVERLOADED",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"DEADLINE_EXCEEDED",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"CANCELLED", Severity::Info, Retryability::ExplicitOnly, false},
     {"CONFLICT",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"INTERNAL", Severity::Error, Retryability::ExplicitOnly, true},
     {"OUTCOME_UNKNOWN",
      Severity::Critical,
      Retryability::Never,
      true},
     {"UNAUTHENTICATED",
      Severity::Warning,
      Retryability::ExplicitOnly,
      false},
     {"INCOMPATIBLE_VERSION",
      Severity::Error,
      Retryability::Never,
      true},
     {"CALL_CYCLE", Severity::Error, Retryability::Never, true}}};
constexpr std::array<std::string_view, 6> services{
    "gateway", "lobby", "room", "storage", "auth", "match"};
constexpr std::array<std::string_view, 7> kinds{
    "rpc_request",
    "rpc_result",
    "lifecycle",
    "diagnostic",
    "error_summary",
    "public_result",
    "chat_audit"};
constexpr std::array<std::string_view, 4> operations{
    "rpc", "connection", "process", "persistence"};
constexpr std::array<std::string_view, 4> severities{
    "info", "warning", "error", "critical"};
constexpr std::string_view digits = "0123456789abcdef";
thread_local bool insideSink = false;

void hexWord(char* output, std::uint64_t value) noexcept
{
    for (unsigned i = 0; i < 16; ++i)
        output[i] = digits[(value >> (60 - i * 4)) & 15];
}
bool validUtf8(std::string_view text) noexcept
{
    for (std::size_t i = 0; i < text.size();)
    {
        const auto first = static_cast<unsigned char>(text[i++]);
        if (first < 0x80)
            continue;
        unsigned count = 0, lower = 0x80, upper = 0xbf;
        if (first >= 0xc2 && first <= 0xdf)
            count = 1;
        else if (first >= 0xe0 && first <= 0xef)
        {
            count = 2;
            if (first == 0xe0)
                lower = 0xa0;
            if (first == 0xed)
                upper = 0x9f;
        }
        else if (first >= 0xf0 && first <= 0xf4)
        {
            count = 3;
            if (first == 0xf0)
                lower = 0x90;
            if (first == 0xf4)
                upper = 0x8f;
        }
        else
            return false;
        if (count > text.size() - i)
            return false;
        const auto second = static_cast<unsigned char>(text[i++]);
        if (second < lower || second > upper)
            return false;
        for (unsigned n = 1; n < count; ++n)
        {
            const auto next = static_cast<unsigned char>(text[i++]);
            if (next < 0x80 || next > 0xbf)
                return false;
        }
    }
    return true;
}
struct Writer
{
    /// Fixed output bytes; no input view escapes encoding.
    Record record;
    /// Any overflow prevents the whole record from publication.
    bool valid{true};
    void append(std::string_view value) noexcept
    {
        if (!valid ||
            value.size() > record.bytes.size() - record.size)
        {
            valid = false;
            return;
        }
        std::copy(
            value.begin(),
            value.end(),
            record.bytes.begin() + record.size
        );
        record.size += value.size();
    }
    void number(std::uint64_t value) noexcept
    {
        std::array<char, 20> buffer{};
        const auto result = std::to_chars(
            buffer.data(),
            buffer.data() + buffer.size(),
            value
        );
        if (result.ec != std::errc{})
        {
            valid = false;
            return;
        }
        append(
            {buffer.data(),
             static_cast<std::size_t>(result.ptr - buffer.data())}
        );
    }
    void string(std::string_view value) noexcept
    {
        append("\"");
        for (const auto byte : value)
        {
            const auto c = static_cast<unsigned char>(byte);
            switch (c)
            {
            case '"':
                append("\\\"");
                break;
            case '\\':
                append("\\\\");
                break;
            case '\b':
                append("\\b");
                break;
            case '\f':
                append("\\f");
                break;
            case '\n':
                append("\\n");
                break;
            case '\r':
                append("\\r");
                break;
            case '\t':
                append("\\t");
                break;
            default:
                if (c < 0x20)
                {
                    const std::array<char, 6> escaped{
                        '\\',
                        'u',
                        '0',
                        '0',
                        digits[c >> 4],
                        digits[c & 15]};
                    append({escaped.data(), escaped.size()});
                }
                else
                    append({&byte, 1});
            }
        }
        append("\"");
    }
};
void counters(Writer& out, const CodeCounters& value) noexcept
{
    out.append("\"seen\":");
    out.number(value.seen);
    out.append(",\"emitted\":");
    out.number(value.emitted);
    out.append(",\"suppressed\":");
    out.number(value.suppressed);
    out.append(",\"dropped\":");
    out.number(value.dropped);
    out.append(",\"pending\":");
    out.number(value.pending);
}
void bump(std::uint64_t& value, Stats& stats) noexcept
{
    if (value == std::numeric_limits<std::uint64_t>::max())
        stats.counterOverflow = true;
    else
        ++value;
}
} // namespace

std::optional<ErrorDescriptor> describeRpcStatus(std::uint32_t status
) noexcept
{
    return status < catalog.size() ? std::optional(catalog[status])
                                   : std::nullopt;
}
std::string_view TraceId::view() const noexcept
{
    return m_request ? std::string_view(m_text.data(), m_text.size())
                     : std::string_view{};
}
std::uint64_t TraceId::requestId() const noexcept
{
    return m_request;
}
std::expected<TraceId, EncodeError> makeTraceId(
    std::uint64_t high, std::uint64_t low, std::uint64_t request
) noexcept
{
    if ((!high && !low) || !request)
        return std::unexpected(EncodeError::InvalidEvent);
    TraceId value;
    std::copy_n("trace-", 6, value.m_text.begin());
    hexWord(value.m_text.data() + 6, high);
    value.m_text[22] = '-';
    hexWord(value.m_text.data() + 23, low);
    value.m_text[39] = '-';
    hexWord(value.m_text.data() + 40, request);
    value.m_request = request;
    return value;
}
std::expected<TraceId, EncodeError> readTraceId(std::string_view value
) noexcept
{
    if (value.size() != 56 || !value.starts_with("trace-") ||
        value[22] != '-' || value[39] != '-')
        return std::unexpected(EncodeError::InvalidEvent);
    std::array<std::uint64_t, 3> words{};
    constexpr std::array<std::size_t, 3> offsets{6, 23, 40};
    for (std::size_t i = 0; i < words.size(); ++i)
        for (std::size_t digit = 0; digit < 16; ++digit)
        {
            const auto c = value[offsets[i] + digit];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
                return std::unexpected(EncodeError::InvalidEvent);
            words[i] = (words[i] << 4) |
                       static_cast<std::uint64_t>(
                           c <= '9' ? c - '0' : c - 'a' + 10
                       );
        }
    return makeTraceId(words[0], words[1], words[2]);
}
TraceSource::TraceSource()
{
    std::array<unsigned char, 16> nonce{};
    if (RAND_bytes(nonce.data(), static_cast<int>(nonce.size())) != 1)
        throw std::runtime_error("logging root nonce unavailable");
    for (std::size_t i = 0; i < 8; ++i)
    {
        m_high = (m_high << 8) | nonce[i];
        m_low = (m_low << 8) | nonce[i + 8];
    }
    if (!m_high && !m_low)
        throw std::runtime_error("logging root nonce unavailable");
}
TraceSource::TraceSource(std::uint64_t high, std::uint64_t low)
    : m_high(high)
    , m_low(low)
{
    if (!high && !low)
        throw std::invalid_argument("invalid logging root nonce");
}
std::expected<TraceId, EncodeError> TraceSource::next() noexcept
{
    auto before = m_next.load(std::memory_order_relaxed);
    while (before != std::numeric_limits<std::uint64_t>::max())
        if (m_next.compare_exchange_weak(
                before,
                before + 1,
                std::memory_order_relaxed
            ))
            return makeTraceId(m_high, m_low, before + 1);
    auto failures = m_exhaustions.load(std::memory_order_relaxed);
    while (failures != std::numeric_limits<std::uint64_t>::max() &&
           !m_exhaustions.compare_exchange_weak(
               failures,
               failures + 1,
               std::memory_order_relaxed
           ))
    {
    }
    return std::unexpected(EncodeError::TooLarge);
}
std::expected<TraceId, EncodeError> TraceSource::select(
    std::string_view correlation, bool parentExpected
) noexcept
{
    if (auto trace = readTraceId(correlation))
        return trace;
    if (correlation.empty() && !parentExpected)
        return next();
    auto before = m_discontinuities.load(std::memory_order_relaxed);
    while (before != std::numeric_limits<std::uint64_t>::max() &&
           !m_discontinuities.compare_exchange_weak(
               before,
               before + 1,
               std::memory_order_relaxed
           ))
    {
    }
    return next();
}
std::uint64_t TraceSource::discontinuities() const noexcept
{
    return m_discontinuities.load(std::memory_order_relaxed);
}
std::uint64_t TraceSource::exhaustions() const noexcept
{
    return m_exhaustions.load(std::memory_order_relaxed);
}
TraceSource& processTraceSource()
{
    static TraceSource source;
    return source;
}
std::string_view PlayerHash::view() const noexcept
{
    return m_valid ? std::string_view(m_hex.data(), m_hex.size())
                   : std::string_view{};
}
PlayerHasher::PlayerHasher(std::span<const unsigned char> key)
{
    if (key.size() < 32 || key.size() > m_key.size())
        throw std::invalid_argument("invalid logging hash key length"
        );
    std::copy(key.begin(), key.end(), m_key.begin());
    m_keySize = key.size();
}
PlayerHasher::~PlayerHasher() noexcept
{
    volatile unsigned char* bytes = m_key.data();
    for (std::size_t i = 0; i < m_key.size(); ++i)
        bytes[i] = 0;
}
std::expected<PlayerHash, EncodeError>
PlayerHasher::hash(std::uint64_t player) const noexcept
{
    if (!player)
        return std::unexpected(EncodeError::InvalidEvent);
    constexpr std::string_view domain = "arena-player-log-v1:";
    std::array<unsigned char, domain.size() + 8> input{};
    std::copy(domain.begin(), domain.end(), input.begin());
    for (unsigned i = 0; i < 8; ++i)
        input[domain.size() + i] = static_cast<unsigned char>(
            player >> (56 - i * 8)
        );
    std::array<unsigned char, 32> digest{};
    std::size_t length = 0;
    if (!EVP_Q_mac(
            nullptr,
            "HMAC",
            nullptr,
            "SHA256",
            nullptr,
            m_key.data(),
            m_keySize,
            input.data(),
            input.size(),
            digest.data(),
            digest.size(),
            &length
        ) ||
        length != digest.size())
        return std::unexpected(EncodeError::CryptoFailure);
    PlayerHash value;
    for (std::size_t i = 0; i < digest.size(); ++i)
    {
        value.m_hex[2 * i] = digits[digest[i] >> 4];
        value.m_hex[2 * i + 1] = digits[digest[i] & 15];
    }
    value.m_valid = true;
    return value;
}
std::string_view Record::view() const noexcept
{
    return {bytes.data(), std::min(size, bytes.size())};
}
std::expected<Record, EncodeError> jsonString(std::string_view value
) noexcept
{
    if (value.size() > 96)
        return std::unexpected(EncodeError::TooLarge);
    if (!validUtf8(value))
        return std::unexpected(EncodeError::InvalidUtf8);
    Writer out;
    out.string(value);
    return out.record;
}
std::expected<Record, EncodeError> encode(
    Service service, const TypedEvent& event, const Stats* summary
) noexcept
{
    const auto s = static_cast<std::size_t>(service);
    const auto k = static_cast<std::size_t>(event.kind);
    const auto operation = static_cast<std::size_t>(event.operation);
    const auto descriptor = describeRpcStatus(event.status);
    if (s >= services.size() || k >= kinds.size() ||
        operation >= operations.size() || !descriptor ||
        !event.requestId ||
        event.trace.requestId() != event.requestId ||
        event.trace.view().size() != 56 ||
        (event.playerHash && event.playerHash->view().size() != 64) ||
        ((event.kind == Kind::ErrorSummary) != (summary != nullptr)
        ) ||
        (summary && event.status != 0) ||
        ((event.kind == Kind::PublicResult) !=
         bool(event.publicResponse)) ||
        (event.publicResponse &&
         (service != Service::Gateway ||
          event.operation != Operation::Connection ||
          event.rpcRequestId != 0)) ||
        ((event.kind == Kind::ChatAudit) != bool(event.chatAudit)) ||
        (event.chatAudit &&
         (service != Service::Lobby ||
          event.operation != Operation::Connection ||
          event.status != 0 || !event.playerHash ||
          !event.chatAudit->eventId || event.chatAudit->outcome < 1 ||
          event.chatAudit->outcome > 7 ||
          (event.chatAudit->direct && event.chatAudit->room) ||
          (!event.chatAudit->direct && event.chatAudit->recipient) ||
          (event.chatAudit->recipient &&
           event.chatAudit->recipient->view().size() != 64))))
        return std::unexpected(EncodeError::InvalidEvent);
    Writer out;
    out.append("{\"schema_version\":1,\"service\":");
    out.string(services[s]);
    out.append(",\"event\":");
    out.string(kinds[k]);
    out.append(",\"operation\":");
    out.string(operations[operation]);
    out.append(",\"request_id\":");
    out.number(event.requestId);
    out.append(",\"rpc_request_id\":");
    out.number(event.rpcRequestId);
    out.append(",\"trace_id\":");
    out.string(event.trace.view());
    out.append(",\"player_hash\":");
    if (event.playerHash)
        out.string(event.playerHash->view());
    else
        out.append("null");
    out.append(",\"error_code\":");
    out.number(event.status);
    out.append(",\"error_name\":");
    out.string(descriptor->name);
    out.append(",\"severity\":");
    out.string(
        severities[static_cast<std::size_t>(descriptor->severity)]
    );
    out.append(",\"retryability\":");
    out.string(
        descriptor->retryability == Retryability::Never
            ? "never"
            : "explicit_only"
    );
    out.append(",\"retryable\":");
    out.append(
        event.retryableHint &&
                descriptor->retryability == Retryability::ExplicitOnly
            ? "true"
            : "false"
    );
    out.append(",\"timestamp_unix_ms\":");
    out.number(event.timestampUnixMs);
    out.append(",\"duration_ns\":");
    out.number(event.durationNs);
    if (event.publicResponse)
    {
        out.append(",\"public_request_id\":");
        out.number(event.publicResponse->requestId);
        out.append(",\"public_message_id\":");
        out.number(event.publicResponse->messageId);
        out.append(",\"public_error_code\":");
        out.number(event.publicResponse->errorCode);
    }
    if (event.chatAudit)
    {
        out.append(",\"chat_event_id\":");
        out.number(event.chatAudit->eventId);
        out.append(",\"chat_scope\":");
        out.string(event.chatAudit->direct ? "direct" : "room");
        out.append(",\"chat_room_id\":");
        out.number(event.chatAudit->room);
        out.append(",\"chat_recipient_hash\":");
        if (event.chatAudit->recipient)
            out.string(event.chatAudit->recipient->view());
        else
            out.append("null");
        out.append(",\"chat_outcome\":");
        out.number(event.chatAudit->outcome);
    }
    if (summary)
    {
        out.append(",\"totals\":{");
        counters(out, *summary);
        out.append("},\"errors\":[");
        for (std::size_t i = 0; i < summary->codes.size(); ++i)
        {
            if (i)
                out.append(",");
            out.append("{\"code\":");
            out.number(i);
            out.append(",");
            counters(out, summary->codes[i]);
            out.append("}");
        }
        out.append("]");
    }
    out.append("}\n");
    if (!out.valid)
        return std::unexpected(EncodeError::TooLarge);
    return out.record;
}

struct StructuredLog::State
{
    struct Slot
    {
        /// Encoded owning bytes; no caller strings survive admission.
        Record record;
        /// Global sequence orders ordinary and reserved records.
        std::uint64_t sequence{0};
        /// Partial sink progress, never replayed from byte zero.
        std::size_t offset{0};
        /// Existing bounded RPC status index for counter accounting.
        std::uint32_t code{0};
        /// Remains true through partial writes and failed drains.
        bool occupied{false};
    };
    /// Protects all queue, aggregate and admission state.
    mutable std::mutex mutex;
    /// Fixed immutable service and sampling policy.
    Config config;
    /// Injected finite, nonblocking write operation.
    Write write;
    /// Constructor-allocated ordinary FIFO ring.
    std::vector<Slot> queue;
    /// Dedicated first-critical slots, independent of ordinary
    /// capacity.
    std::array<Slot, rpcStatusCount> critical{};
    /// A successfully retained first critical is never replaced.
    std::array<bool, rpcStatusCount> firstCritical{};
    /// Sampling advances only for valid non-summary attempts.
    std::array<std::uint64_t, rpcStatusCount> validSeen{};
    /// All counters use the same lock as their physical records.
    Stats counts;
    /// Ordinary FIFO cursor and retained occupancy.
    std::size_t head{0}, size{0};
    /// Never reused or wrapped; overflow invalidates diagnostics.
    std::uint64_t sequence{0};
    /// Exactly one drain callback can borrow a slot at a time.
    bool draining{false};

    State(Config c, Write sink)
        : config(c)
        , write(std::move(sink))
        , queue(c.queueCapacity)
    {
    }
    void seen(std::uint32_t code) noexcept
    {
        bump(counts.seen, counts);
        if (code < rpcStatusCount)
            bump(counts.codes[code].seen, counts);
    }
    void dropped(std::uint32_t code) noexcept
    {
        bump(counts.dropped, counts);
        if (code < rpcStatusCount)
            bump(counts.codes[code].dropped, counts);
    }
};
StructuredLog::StructuredLog(Config config, Write write)
{
    if (static_cast<std::size_t>(config.service) >= services.size() ||
        !config.queueCapacity || config.queueCapacity > 1024 ||
        !config.sampleEvery || config.sampleEvery > 1000000 || !write)
        throw std::invalid_argument(
            "invalid structured logging configuration"
        );
    m_state = std::make_unique<State>(config, std::move(write));
}
StructuredLog::~StructuredLog() noexcept = default;
EmitResult StructuredLog::emit(const TypedEvent& event) noexcept
{
    auto& state = *m_state;
    std::lock_guard lock(state.mutex);
    const auto snapshot = event.kind == Kind::ErrorSummary
                              ? std::optional(state.counts)
                              : std::nullopt;
    state.seen(event.status);
    if (insideSink)
    {
        state.dropped(event.status);
        bump(state.counts.recursive, state.counts);
        return EmitResult::Recursive;
    }
    if (!state.counts.accepting)
    {
        state.dropped(event.status);
        return EmitResult::Closed;
    }
    auto record = encode(
        state.config.service,
        event,
        snapshot ? &*snapshot : nullptr
    );
    if (!record)
    {
        state.dropped(event.status);
        bump(state.counts.invalid, state.counts);
        return EmitResult::Invalid;
    }
    const auto descriptor = catalog[event.status];
    auto& valid = state.validSeen[event.status];
    bump(valid, state.counts);
    const bool firstCritical = descriptor.preserveFirst &&
                               !state.firstCritical[event.status];
    if (!firstCritical && event.status && valid != 1 &&
        valid % state.config.sampleEvery)
    {
        bump(state.counts.suppressed, state.counts);
        bump(
            state.counts.codes[event.status].suppressed,
            state.counts
        );
        return EmitResult::Suppressed;
    }
    if ((!firstCritical && state.size == state.queue.size()) ||
        state.sequence == std::numeric_limits<std::uint64_t>::max())
    {
        if (state.sequence ==
            std::numeric_limits<std::uint64_t>::max())
            state.counts.counterOverflow = true;
        state.dropped(event.status);
        return EmitResult::Dropped;
    }
    auto& slot = firstCritical ? state.critical[event.status]
                               : state.queue
                                     [(state.head + state.size) %
                                      state.queue.size()];
    slot.record = std::move(*record);
    slot.offset = 0;
    slot.sequence = ++state.sequence;
    slot.code = event.status;
    slot.occupied = true;
    if (firstCritical)
    {
        state.firstCritical[event.status] = true;
        ++state.counts.pendingCritical;
    }
    else
        ++state.size;
    bump(state.counts.pending, state.counts);
    bump(state.counts.codes[event.status].pending, state.counts);
    return EmitResult::Queued;
}
DrainResult StructuredLog::drain(std::size_t maxWrites) noexcept
{
    auto& state = *m_state;
    DrainResult result;
    {
        std::lock_guard lock(state.mutex);
        if (state.draining || insideSink || !maxWrites)
            return result;
        state.draining = true;
    }
    struct Finish
    {
        State& state;
        ~Finish()
        {
            std::lock_guard lock(state.mutex);
            state.draining = false;
        }
    } finish{state};
    for (std::size_t n = 0;
         n < std::min<std::size_t>(maxWrites, 4096);
         ++n)
    {
        State::Slot* selected = nullptr;
        bool critical = false;
        {
            std::lock_guard lock(state.mutex);
            if (state.size)
                selected = &state.queue[state.head];
            for (auto& slot : state.critical)
                if (slot.occupied &&
                    (!selected || slot.sequence < selected->sequence))
                {
                    selected = &slot;
                    critical = true;
                }
            if (!selected)
                break;
        }
        WriteResult outcome{0, WriteState::Failed};
        const auto remaining = selected->record.view().substr(
            selected->offset
        );
        struct SinkScope
        {
            SinkScope()
            {
                insideSink = true;
            }
            ~SinkScope()
            {
                insideSink = false;
            }
        };
        try
        {
            SinkScope guard;
            outcome = state.write(remaining);
        }
        catch (...)
        {
            // No exception text enters the diagnostic schema.
        }
        std::lock_guard lock(state.mutex);
        if (outcome.state == WriteState::WouldBlock &&
            !outcome.consumed)
        {
            result.stalled = true;
            break;
        }
        if (outcome.state != WriteState::Progress ||
            !outcome.consumed || outcome.consumed > remaining.size())
        {
            bump(state.counts.sinkFailures, state.counts);
            state.counts.healthy = false;
            result.failed = true;
            break;
        }
        selected->offset += outcome.consumed;
        if (selected->offset != selected->record.size)
            continue;
        selected->occupied = false;
        --state.counts.pending;
        --state.counts.codes[selected->code].pending;
        bump(state.counts.emitted, state.counts);
        bump(
            state.counts.codes[selected->code].emitted,
            state.counts
        );
        bump(state.counts.recordsWritten, state.counts);
        if (critical)
            --state.counts.pendingCritical;
        else
        {
            state.head = (state.head + 1) % state.queue.size();
            --state.size;
        }
        ++result.records;
    }
    return result;
}
void StructuredLog::close() noexcept
{
    std::lock_guard lock(m_state->mutex);
    m_state->counts.accepting = false;
}
Stats StructuredLog::stats() const noexcept
{
    std::lock_guard lock(m_state->mutex);
    return m_state->counts;
}
} // namespace arena::logging
