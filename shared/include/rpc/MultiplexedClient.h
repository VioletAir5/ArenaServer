/** @file
 * @brief Owns independently bounded calls on one multiplex channel.
 */
#pragma once

#include <cstddef>
#include <expected>
#include <functional>
#include <memory>

#include <boost/asio/ip/tcp.hpp>

#include "rpc/Client.h"
#include "rpc/MultiplexedChannel.h"

namespace arena::internal_rpc
{
/** @brief Exchanges real RPC messages without sharing call deadlines.
 * Accepted calls complete once on the shared channel owner. No call
 * is retried. Keep that executor running through stats().stopped.
 */
class MultiplexedClient final
{
    struct State;

public:
    struct Config
    {
        /// Includes canceled entries awaiting their peer terminal.
        std::size_t maxActive{32};
        /// Data admission reserves one Cancel prefix per active cap.
        MultiplexedChannel::Limits channel;
        /// Zero uses the single-stage window. Otherwise caps offers
        /// still awaiting peer admission or a terminal response.
        std::size_t maxPendingOffers{0};
        /// Optional fixed service metrics for selected terminal
        /// calls.
        std::shared_ptr<arena::metrics::Registry> metrics{};
    };
    using Completion = Client::Completion;
    /** @brief Copyable cancellation identity without retaining the
     * transport or allocating a callback. */
    class Cancellation
    {
    public:
        Cancellation() = default;
        explicit operator bool() const noexcept
        {
            return m_id != 0;
        }
        void operator()() const noexcept;

    private:
        friend struct State;
        Cancellation(std::weak_ptr<State>, std::uint64_t) noexcept;
        std::weak_ptr<State> m_state;
        std::uint64_t m_id{0};
    };
    struct OfferCredits
    {
        /// Offers with an acquired split-window credit.
        std::uint64_t acquired{0};
        /// Credits released by a correlated admission or response.
        std::uint64_t decided{0};
        /// Credits released by transport drain without a peer
        /// decision.
        std::uint64_t drained{0};
        /// Monotonic residence from acquire to peer decision.
        std::uint64_t residenceNanos{0}, maxResidenceNanos{0};
        std::size_t peakPending{0};
        /// First capacity gate which refused a call.
        std::uint64_t activeFull{0}, offerFull{0}, outboxFull{0};

        void merge(const OfferCredits&) noexcept;
    };
    struct Stats
    {
        /// Physical entries, including terminal callback bodies and
        /// canceled entries whose correlated reply has not arrived.
        std::size_t active{0};
        /// Channel, owner pump, timer and callbacks have drained.
        bool stopped{false};
        /// Started and still eligible for new calls.
        bool accepting{false};
        /// Offers for which the peer still owes a decision.
        std::size_t pendingOffers{0};
        /// Peer notices observed on the configured private stream.
        std::uint64_t admissionNotices{0};
        OfferCredits offerCredits{};
    };

    /** @brief Takes an already connected loopback socket. */
    MultiplexedClient(boost::asio::ip::tcp::socket, Config);
    ~MultiplexedClient() noexcept;
    MultiplexedClient(const MultiplexedClient&) = delete;
    MultiplexedClient& operator=(const MultiplexedClient&) = delete;

    /** @brief Starts reception before accepting calls. */
    void start();
    /** @brief Admits one exact request without posting rejected work.
     * IDs and deadlines are assigned under the send-order lock.
     * Cancellation sends only this entry's control frame; a failed
     * control send closes the channel without replaying requests.
     */
    std::expected<Cancellation, arena::rpc::Status>
        call(arena::rpc::Request, Options, Completion);
    /** @brief Fences calls and drains accepted work as cancellation.
     * A connection failure otherwise selects OUTCOME_UNKNOWN for
     * sent entries whose result has not already been selected.
     */
    void stop() noexcept;
    Stats stats() const noexcept;

private:
    std::shared_ptr<State> m_state;
};
} // namespace arena::internal_rpc
