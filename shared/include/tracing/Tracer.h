/** @file
 * @brief Records bounded spans and exports OpenTelemetry trace data.
 */
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string_view>

#include "logging/StructuredLog.h"
#include "tracing/TraceParent.h"

namespace arena::tracing
{
enum class Service
{
    Gateway,
    Lobby,
    Auth,
    Room,
    Storage
};

enum class SpanKind : std::uint8_t
{
    Internal = 1,
    Server = 2,
    Client = 3
};

namespace detail
{
struct TracerState;
struct SpanState;
} // namespace detail

/** @brief Owns one span through its terminal event.
 *
 * Only its current owner may move or finish it. The tracer's sink
 * can outlive the original tracer while a request is in flight.
 */
class Span final
{
public:
    Span() noexcept;
    Span(const Span&) = delete;
    Span& operator=(const Span&) = delete;
    Span(Span&& other) noexcept;
    Span& operator=(Span&& other) noexcept;
    ~Span() noexcept;

    /** @brief Returns this operation's context for its child work. */
    const std::optional<TraceParent>& context() const noexcept;

    /** @brief Ends the span once. The terminal owner supplies its
     * status.
     * @param[in] error Whether the operation failed.
     */
    void finish(bool error) noexcept;

private:
    friend class Tracer;
    explicit Span(std::unique_ptr<detail::SpanState> state) noexcept;

    /// Inactive spans own no record storage.
    std::unique_ptr<detail::SpanState> m_state;
};

/** @brief Creates and exports spans for one service. */
class Tracer final
{
public:
    struct Stats
    {
        /// Spans that received a valid recording context.
        std::uint64_t started{0};
        /// Completed records accepted by the local writer.
        std::uint64_t exported{0};
        /// Refused context generation or failed record delivery.
        std::uint64_t dropped{0};
    };

    /** @brief Installs a writer that accepts complete OTLP JSON
     * records.
     * @param[in] service Fixed service identity for the resource.
     * @param[in] write Nonblocking writer that supports concurrent
     * calls.
     */
    Tracer(Service service, logging::StructuredLog::Write write);
    Tracer(const Tracer&) = delete;
    Tracer& operator=(const Tracer&) = delete;

    /** @brief Starts a root or child, with an empty span on refusal.
     * @param[in] name Bounded instrumentation name.
     * @param[in] kind OTLP span kind.
     * @param[in] parent Optional validated context from the caller.
     */
    Span start(
        std::string_view name,
        SpanKind kind,
        const TraceParent* parent = nullptr
    ) const noexcept;

    /** @brief Reads process-local counters for this writer. */
    Stats stats() const noexcept;

private:
    /// Shared lifetime with active spans, each holding their own
    /// gate.
    std::shared_ptr<detail::TracerState> m_state;
};

/** @brief Opens the configured nonblocking span sink, if enabled.
 * @param[in] service Fixed service identity for outgoing spans.
 * @return No tracer when ARENA_TRACE_SPAN_SOCKET is absent.
 */
std::shared_ptr<Tracer> configuredTracer(Service service);
} // namespace arena::tracing
