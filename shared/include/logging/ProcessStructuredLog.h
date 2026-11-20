/** @file
 * @brief Owns the optional process-level nonblocking JSON log.
 */
#pragma once

#include <chrono>
#include <cstdlib>
#include <memory>
#include <optional>
#include <ostream>
#include <stop_token>
#include <string_view>
#include <thread>

#include "logging/UnixDatagramSink.h"

namespace arena::logging
{
/** @brief Runs bounded log drains outside the RPC owner threads. */
class ProcessStructuredLog final
{
public:
    /** @brief Enables logging when the collector socket is
     * configured.
     * @param[in] service Fixed service identity recorded in each
     * event.
     */
    explicit ProcessStructuredLog(Service service)
    {
        const auto* path = std::getenv("ARENA_STRUCTURED_LOG_SOCKET");
        if (!path)
            return;
        m_transport = std::make_shared<const StructuredLog::Write>(
            unixDatagramWriter(path)
        );
        m_log = std::make_shared<StructuredLog>(
            StructuredLog::Config{service},
            [transport = std::weak_ptr(m_transport
             )](std::string_view record) noexcept -> WriteResult
            {
                if (const auto write = transport.lock())
                    return (*write)(record);
                return {0, WriteState::Failed};
            }
        );
        m_drain = std::jthread(
            [log = m_log](std::stop_token stop)
            {
                while (!stop.stop_requested())
                {
                    log->drain();
                    std::this_thread::sleep_for(
                        std::chrono::milliseconds(10)
                    );
                }
            }
        );
    }

    /** @brief Releases the sink on exception and partial startup. */
    ~ProcessStructuredLog()
    {
        close();
    }

    /** @brief Shares the existing RPC diagnostic interface. */
    const std::shared_ptr<StructuredLog>& logger() const noexcept
    {
        return m_log;
    }

    /** @brief Stops the drain thread and reports remaining records.
     * Call after RPC owners finish so terminal events can drain.
     */
    std::optional<Stats> close() noexcept
    {
        if (!m_log)
            return std::nullopt;
        m_drain = std::jthread{};
        m_log->close();
        m_log->drain(4096);
        const auto result = m_log->stats();
        m_transport.reset();
        m_log.reset();
        return result;
    }

    /** @brief Reports close-time loss and retained records.
     * @param[in,out] output Process diagnostic stream.
     * @param[in] service Fixed name of the emitting service.
     */
    void reportClose(std::ostream& output, std::string_view service)
    {
        if (const auto stats = close())
            output << "structured_log_close service=" << service
                   << " written=" << stats->recordsWritten
                   << " pending=" << stats->pending
                   << " dropped=" << stats->dropped
                   << " critical_pending=" << stats->pendingCritical
                   << " sink_failures=" << stats->sinkFailures
                   << '\n';
    }

private:
    /// Owns the descriptor independently of borrowed logger handles.
    std::shared_ptr<const StructuredLog::Write> m_transport;
    /// Shared by configured callers and the single drain thread.
    std::shared_ptr<StructuredLog> m_log;
    /// Stopped and joined before the final close-time drain.
    std::jthread m_drain;
};
} // namespace arena::logging
