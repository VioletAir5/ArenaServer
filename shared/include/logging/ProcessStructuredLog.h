/** @file
 * @brief Owns the optional process-level nonblocking JSON log.
 */
#pragma once

#include <array>
#include <chrono>
#include <cstdlib>
#include <memory>
#include <optional>
#include <ostream>
#include <span>
#include <stdexcept>
#include <stop_token>
#include <string_view>
#include <thread>

#include <openssl/crypto.h>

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
        if (service == Service::Lobby || service == Service::Auth)
            m_playerHasher = loadPlayerHasher();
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

    /** @brief Shares the optional process-owned player pseudonym key.
     */
    const std::shared_ptr<const PlayerHasher>&
    playerHasher() const noexcept
    {
        return m_playerHasher;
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
    /** @brief Reads and decodes a dedicated 32–64 byte hexadecimal
     * key. */
    static std::shared_ptr<const PlayerHasher> loadPlayerHasher()
    {
        const auto* configured = std::getenv(
            "ARENA_STRUCTURED_LOG_PLAYER_KEY"
        );
        if (!configured)
            return {};
        const std::string_view text(configured);
        if (text.size() < 64 || text.size() > 128 || text.size() % 2)
            throw std::invalid_argument("invalid logging player key");
        const auto digit = [](unsigned char value) -> int
        {
            if (value >= '0' && value <= '9')
                return value - '0';
            if (value >= 'a' && value <= 'f')
                return value - 'a' + 10;
            if (value >= 'A' && value <= 'F')
                return value - 'A' + 10;
            return -1;
        };
        struct DecodedKey
        {
            std::array<unsigned char, 64> bytes{};
            ~DecodedKey()
            {
                OPENSSL_cleanse(bytes.data(), bytes.size());
            }
        } decoded;
        const auto size = text.size() / 2;
        for (std::size_t i = 0; i < size; ++i)
        {
            const auto high = digit(text[2 * i]),
                       low = digit(text[2 * i + 1]);
            if (high < 0 || low < 0)
                throw std::invalid_argument(
                    "invalid logging player key"
                );
            decoded.bytes[i] = static_cast<unsigned char>(
                (high << 4) | low
            );
        }
        return std::make_shared<const PlayerHasher>(
            std::span(decoded.bytes).first(size)
        );
    }

    /// Shared only by handlers that verify a stable player identity.
    std::shared_ptr<const PlayerHasher> m_playerHasher;
    /// Owns the descriptor independently of borrowed logger handles.
    std::shared_ptr<const StructuredLog::Write> m_transport;
    /// Shared by configured callers and the single drain thread.
    std::shared_ptr<StructuredLog> m_log;
    /// Stopped and joined before the final close-time drain.
    std::jthread m_drain;
};
} // namespace arena::logging
