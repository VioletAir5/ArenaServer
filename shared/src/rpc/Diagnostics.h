/** @file
 * @brief Retains one RPC's typed terminal result, never its payload.
 */
#pragma once

#include <chrono>
#include <cstdint>
#include <memory>
#include <optional>
#include <string_view>
#include <utility>

#include "logging/StructuredLog.h"
#include "metrics/Registry.h"
#include "rpc.pb.h"
#include "tracing/Tracer.h"

namespace arena::internal_rpc::detail
{
/** @brief Owns optional diagnostics through exactly one terminal
 * gate. Only the request owner mutates this object. Moving transfers
 * that gate; beginning a request never emits an unconditional OK.
 */
class RpcTrace
{
public:
    enum class Side
    {
        Client,
        Server
    };
    RpcTrace() = default;
    /** @brief Selects a trace without changing transport correlation.
     * @param[in] logger Optional bounded logger, strongly retained.
     * @param[in] source Process-owned source, initialized by enabled
     * owner.
     * @param[in] correlation Existing wire correlation bytes.
     * @param[in] parentExpected Distinguishes a new root from missing
     * context.
     * @param[in] metrics Optional independent terminal registry.
     * @param[in] side Fixed observation direction, never a label
     * input.
     */
    RpcTrace(
        std::shared_ptr<logging::StructuredLog> logger,
        logging::TraceSource* source,
        std::string_view correlation,
        bool parentExpected,
        std::shared_ptr<arena::metrics::Registry> metrics = {},
        Side side = Side::Client
    ) noexcept
        : m_logger(std::move(logger))
        , m_metrics(std::move(metrics))
        , m_side(side)
    {
        if (m_metrics)
            m_metricsBegan = Clock::now();
        if (!m_logger)
            return;
        // Enabled owners establish source before any request can
        // arrive. No lazy RNG initialization or exception is possible
        // here.
        if (const auto trace = source->select(
                correlation,
                parentExpected
            ))
            m_trace = *trace;
        else
        {
            // Source.exhaustions records this refusal.
            m_logger.reset();
        }
    }
    RpcTrace(const RpcTrace&) = delete;
    RpcTrace& operator=(const RpcTrace&) = delete;
    RpcTrace(RpcTrace&& other) noexcept
        : m_logger(std::move(other.m_logger))
        , m_metrics(std::move(other.m_metrics))
        , m_span(std::move(other.m_span))
        , m_side(other.m_side)
        , m_metricsBegan(other.m_metricsBegan)
        , m_trace(other.m_trace)
        , m_started(other.m_started)
        , m_hop(other.m_hop)
        , m_began(other.m_began)
        , m_finished(other.m_finished)
    {
    }
    RpcTrace& operator=(RpcTrace&&) = delete;
    /** @brief Reports an otherwise abandoned decoded operation as
     * INTERNAL. */
    ~RpcTrace() noexcept
    {
        finish(arena::rpc::INTERNAL);
    }
    /** @brief Borrows only the selected canonical identity.
     * A fresh outbound request may use it; explicit parent bytes stay
     * intact.
     */
    std::string_view correlation() const noexcept
    {
        return m_trace.view();
    }
    /** @brief Retains the hop and start time without emitting a
     * record.
     * @param[in] hop Local RPC sequence, zero before ID assignment.
     */
    void start(std::uint64_t hop) noexcept
    {
        if (!m_logger || m_started)
            return;
        m_started = true;
        m_hop = hop;
        m_began = Clock::now();
    }
    /** @brief Starts a server span for an authenticated context.
     * Downstream work inherits the span that owns the handler
     * context.
     */
    void startServerSpan(
        const tracing::Tracer* tracer,
        std::string_view method,
        std::optional<tracing::TraceParent>& parent
    ) noexcept
    {
        if (!tracer || !parent)
            return;
        m_span = tracer->start(
            method,
            tracing::SpanKind::Server,
            &*parent
        );
        if (m_span.context())
            parent = m_span.context();
    }

    /** @brief Records selected status, never network or durable ACK.
     * @param[in] status Original final RPC status.
     * @param[in] retryable Original response hint, without retrying.
     * @param[in] hop Local RPC sequence if no request was recorded
     * yet.
     * @param[in] player Optional locally authenticated pseudonym.
     */
    void finish(
        arena::rpc::Status status,
        bool retryable = false,
        std::uint64_t hop = 0,
        const std::optional<logging::PlayerHash>& player = {}
    ) noexcept
    {
        if ((!m_logger && !m_metrics && !m_span.context()) ||
            m_finished)
            return;
        start(hop);
        m_finished = true;
        m_span.finish(status != arena::rpc::OK);
        if (m_metrics)
        {
            const auto elapsed = Clock::now() - m_metricsBegan;
            const auto
                nanos = elapsed > Clock::duration::zero()
                            ? static_cast<std::uint64_t>(
                                  std::chrono::duration_cast<
                                      std::chrono::nanoseconds>(
                                      elapsed
                                  )
                                      .count()
                              )
                            : 0;
            if (m_side == Side::Server)
                m_metrics->recordRpcServer(status, nanos);
            else
                m_metrics->recordRpcClient(status, nanos);
        }
        if (m_logger)
            emit(status, retryable, player);
    }

private:
    using Clock = std::chrono::steady_clock;
    void emit(
        arena::rpc::Status status,
        bool retryable,
        const std::optional<logging::PlayerHash>& player
    ) noexcept
    {
        logging::TypedEvent event;
        event.kind = logging::Kind::RpcResult;
        event.requestId = m_trace.requestId();
        event.rpcRequestId = m_hop;
        event.trace = m_trace;
        event.playerHash = player;
        event.status = status;
        event.retryableHint = retryable;
        const auto unixMs =
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()
            )
                .count();
        event.timestampUnixMs = unixMs > 0
                                    ? static_cast<std::uint64_t>(
                                          unixMs
                                      )
                                    : 0;
        const auto elapsed = Clock::now() - m_began;
        event.durationNs = elapsed > Clock::duration::zero()
                               ? static_cast<std::uint64_t>(
                                     std::chrono::duration_cast<
                                         std::chrono::nanoseconds>(
                                         elapsed
                                     )
                                         .count()
                                 )
                               : 0;
        m_logger->emit(event);
    }
    /// Optional shared owner; moved-from objects cannot emit.
    std::shared_ptr<logging::StructuredLog> m_logger;
    /// Strong independent metrics owner; no trace generation is
    /// needed.
    std::shared_ptr<arena::metrics::Registry> m_metrics;
    /// Moves with the terminal gate on the transport strand.
    tracing::Span m_span;
    Side m_side{Side::Client};
    Clock::time_point m_metricsBegan{};
    /// Validated opaque identity, never arbitrary input text.
    logging::TraceId m_trace;
    /// Owner-only request/result gates and actual hop ID.
    bool m_started{false};
    std::uint64_t m_hop{0};
    Clock::time_point m_began{};
    bool m_finished{false};
};
} // namespace arena::internal_rpc::detail
