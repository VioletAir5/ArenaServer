/** @file
 * @brief Owns the private RoomInput-only multiplex listener.
 */
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>

#include <boost/asio/any_io_executor.hpp>

#include "rpc/Server.h"

namespace service::lobby::app
{
/** @brief Permits one active or retiring session before accepting
 * another. The supplied native admission window is reserved by main.
 * Keep the executor pumping until stopped before retiring handlers.
 */
class RoomInputMultiplexListener final
{
public:
    struct Stats
    {
        std::size_t active{0};
        /// Real RPC counts across current and physically retired
        /// sessions.
        std::uint64_t accepted{0}, completed{0}, cancelled{0};
        /// Successful TCP accepts, including failed session
        /// construction.
        std::uint64_t sessions{0};
        bool ready{false}, stopped{false};
        std::size_t reservedResults{0};
        std::uint64_t admissionNotices{0};
    };
    /** @brief Binds loopback with backlog one and starts one accept
     * plus a fixed watchdog. Readiness is published only after owner
     * startup arms the listener; stopping revokes it immediately.
     */
    RoomInputMultiplexListener(
        boost::asio::any_io_executor,
        std::uint16_t port,
        std::size_t window,
        arena::internal_rpc::Server::Config,
        arena::internal_rpc::Server::Handler roomInput,
        std::shared_ptr<std::atomic<bool>> ready,
        std::size_t resultWindow = 0
    );
    ~RoomInputMultiplexListener() noexcept;
    RoomInputMultiplexListener(const RoomInputMultiplexListener&) =
        delete;
    RoomInputMultiplexListener&
    operator=(const RoomInputMultiplexListener&) = delete;

    std::uint16_t port() const noexcept;
    /** @brief Fences reconnection and cancels the current session. */
    void stop() noexcept;
    Stats stats() const noexcept;

private:
    struct State;
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby::app