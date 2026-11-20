/** @file
 * @brief Dispatches authenticated RPC entries on one bounded
 * multiplex connection without owning executor threads.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>

#include "rpc/MultiplexedChannel.h"
#include "rpc/Server.h"

namespace arena::internal_rpc
{
/** @brief Retains real handler loans through cancellation, completion
 * captures, deadline callbacks and terminal response writes.
 *
 * Request IDs must increase within this connection. A timeout or
 * Cancel sends one terminal response, without completing the actual
 * handler. Keep the socket executor pumping until stats().stopped
 * before retiring handler dependencies. Admission, handler execution
 * and cancellation share the channel owner strand; Completion may
 * run on any thread and must denote actual business completion.
 */
class MultiplexedServer final
{
public:
    struct Stats
    {
        /// Physical handler loans, including response and callback
        /// tails.
        std::size_t active{0};
        /// Actual handler admission, completion and cancellation
        /// counts.
        std::uint64_t accepted{0}, completed{0}, cancelled{0};
        /// The channel and every admitted handler/callback loan
        /// drained.
        bool stopped{false};
        /// Results holding a physical loan on the private stream.
        std::size_t reservedResults{0};
        /// Admission notices queued to the private stream.
        std::uint64_t admissionNotices{0};
    };

    /** @brief Takes one connected loopback socket and the existing
     * unary application contract. No listener or retry is created.
     * Config governs admission and request deadlines. The channel
     * supplies bounded buffers and explicit stop; unary per-frame
     * readTimeout/writeTimeout behavior is not inherited.
     */
    MultiplexedServer(
        boost::asio::ip::tcp::socket,
        Server::Config,
        Server::Handlers,
        MultiplexedChannel::Limits = {},
        std::size_t maxAwaitingResults = 0
    );
    ~MultiplexedServer() noexcept;
    MultiplexedServer(const MultiplexedServer&) = delete;
    MultiplexedServer& operator=(const MultiplexedServer&) = delete;

    /** @brief Starts bounded receive and completion polling once. */
    void start();
    /** @brief Fences admission and cancels jobs without faking
     * Completion. */
    void stop() noexcept;
    /** @brief Observes physical ownership from any thread. */
    Stats stats() const noexcept;

private:
    struct State;
    std::shared_ptr<State> m_state;
};
} // namespace arena::internal_rpc