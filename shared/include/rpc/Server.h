/** @file
 * @brief Serves bounded authenticated RPC without owning executor
 * threads.
 */
#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <utility>

#include "logging/StructuredLog.h"
#include "rpc/Client.h"

namespace arena::tracing
{
class Tracer;
}
namespace arena::internal_rpc
{
namespace detail
{
struct ServerState;
}

/** @brief Owns one strict-version loopback listener and its real
 * handler loans.
 *
 * The caller keeps the executor pumping until stats().stopped, then
 * releases dependencies. Handlers and cancellation run on one strand
 * and must not block. Completion may run on any thread and means the
 * actual job has ended. A deadline or peer close cancels the job and
 * retires its response, but retains its admission loan until
 * Completion. A handler that throws must not have started external
 * work. Constructor failure releases the listener immediately.
 */
class Server final
{
public:
    using Cancellation = std::function<void()>;
    /** @brief Handler result with optional process-local diagnostics.
     */
    struct Reply
    {
        /// The only bytes serialized on the wire.
        arena::rpc::Response response;
        /// Supplied by handlers after verifying the player.
        std::optional<logging::PlayerHash> playerHash;

        Reply(
            arena::rpc::Response value,
            std::optional<logging::PlayerHash> player = {}
        )
            : response(std::move(value))
            , playerHash(std::move(player))
        {
        }
    };
    using Completion = std::function<void(Reply)>;
    using Handler = std::function<
        Cancellation(arena::rpc::Request, Context, Completion)>;
    using Handlers = std::map<std::string, Handler>;

    struct Config
    {
        /// Exact target identity, also appended to the validated
        /// service path.
        std::string service;
        /// Loopback listener; port zero selects an ephemeral port.
        boost::asio::ip::tcp::endpoint endpoint{
            boost::asio::ip::address_v4::loopback(), 0};
        /// Each caller role has its own secret; request labels do not
        /// grant roles.
        std::map<std::string, std::string> callerTokens;
        /// Maximum owned health/read/write sockets, independently of
        /// jobs.
        std::size_t maxPeers{64};
        /// Includes cancelled jobs and completed jobs whose deadline
        /// callbacks or cancellation closures have not retired.
        std::size_t maxActive{32};
        /// Bound includes all protobuf metadata and payload bytes.
        std::size_t maxFrame{Client::maxFrame};
        /// Clipped once when admitting the incoming absolute parent
        /// deadline.
        std::chrono::milliseconds maxBudget{1000};
        /// Covers the entire header and body read, not each partial
        /// read.
        std::chrono::milliseconds readTimeout{250};
        /// A slow reader cannot retain a completed response
        /// indefinitely.
        std::chrono::milliseconds writeTimeout{250};
        /// Optional short owner-strand business admission gate.
        std::function<bool(const arena::rpc::Request&)> admission;
        /// Optional bounded diagnostics, retained through peer
        /// completion.
        std::shared_ptr<logging::StructuredLog> diagnostics;
        /// Both peers must opt in; each socket still owns only one
        /// request at a time.
        bool allowConnectionReuse{false};
        /// Rejects unknown/repeated-singular or oversized metadata
        /// wire fields before protobuf allocation; opt-in
        /// closed-schema mode.
        bool strictRequestWire{false};
        /// Optional decoded-request terminal metrics, independent of
        /// logging and retained through peer completion.
        std::shared_ptr<arena::metrics::Registry> metrics;
        /// Opt-in spans for requests with authenticated W3C context.
        std::shared_ptr<arena::tracing::Tracer> tracer{};
    };

    struct Stats
    {
        /// Actual sockets currently retained by the owner.
        std::size_t peers{0};
        /// Actual accepted handlers, including response-retired
        /// cleanup jobs.
        std::size_t active{0};
        /// Accepted business handlers, excluding metadata/transport
        /// rejection.
        std::uint64_t accepted{0};
        /// Requests or peers rejected before business admission.
        std::uint64_t rejected{0};
        /// Physical handler completions, each counted exactly once.
        std::uint64_t completed{0};
        /// Accepted jobs signalled for cancellation, each counted
        /// once.
        std::uint64_t cancelled{0};
        /// Admission has been fenced, even before the owner processes
        /// stop.
        bool stopping{false};
        /// Listener and peers are closed and every physical handler
        /// has ended.
        bool stopped{false};
        /// Includes canceled callbacks until their final owner-strand
        /// return.
        std::size_t pendingHandlers{0};
        /// Peer owners including closed sockets whose callbacks have
        /// not retired.
        std::size_t physicalPeers{0};
        /// Includes completed jobs until all owned timer/cancel tails
        /// are destroyed.
        std::size_t physicalJobs{0};
    };

    /** @brief Validates and binds synchronously, then starts
     * accepting on owner. */
    Server(boost::asio::any_io_executor, Config, Handlers);
    ~Server() noexcept;
    Server(const Server&) = delete;
    Server& operator=(const Server&) = delete;

    /** @brief Returns the actual bound TCP port. */
    std::uint16_t port() const noexcept;
    /** @brief Reads concurrent observation counters without executing
     * work. */
    Stats stats() const noexcept;
    /** @brief Counts validated requests refused at the physical
     * active job limit. */
    std::uint64_t activeOverloads() const noexcept;
    /** @brief Fences admission immediately; the first call owns the
     * finite grace. Accepted handlers may finish during grace.
     * Afterwards cancellation is sent once; stats().stopped still
     * waits for their real Completion. No callbacks or threads are
     * created for repeated stop requests.
     */
    void stop(
        std::chrono::milliseconds grace =
            std::chrono::milliseconds::zero()
    );

private:
    /// Physical jobs retain state only until their once-only
    /// completion handoff.
    const std::shared_ptr<detail::ServerState> m_state;
};
} // namespace arena::internal_rpc
