/** @file
 * @brief Provides bounded asynchronous internal RPC on an external
 * executor.
 */
#pragma once

#include <chrono>
#include <cstddef>
#include <expected>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <boost/asio/any_io_executor.hpp>
#include <boost/asio/ip/tcp.hpp>

#include "logging/StructuredLog.h"
#include "metrics/Registry.h"
#include "rpc.pb.h"
#include "tracing/TraceParent.h"

namespace arena::internal_rpc
{
inline constexpr std::uint32_t protocolVersion = 1;
inline constexpr std::size_t maxServiceHops = 8;

namespace detail
{
struct Operation;
struct ClientState;
} // namespace detail

/** @brief Reserves space for a deferred result at the receiving
 * service. */
class ResultAdmission
{
public:
    virtual ~ResultAdmission() = default;

    /** @brief Acquires one result slot before accepting work. */
    virtual bool reserve() noexcept = 0;

    /** @brief Publishes admission after the service owns the work. */
    virtual void accepted() noexcept = 0;
};

/** @brief Carries the parent's monotonic deadline and correlation
 * identity. */
struct Context
{
    /// Absolute local deadline; children cannot extend it.
    std::chrono::steady_clock::time_point deadline;
    /// Bounded public correlation identity; never include
    /// credentials.
    std::string correlationId;
    /// Validated visited services, including the current handler's
    /// owner.
    std::vector<std::string> servicePath{};
    /// Optional local capability for handlers with deferred results.
    std::shared_ptr<ResultAdmission> resultAdmission{};
    /// Optional validated W3C parent, independent of correlationId.
    std::optional<tracing::TraceParent> traceParent{};
};

struct Options
{
    /// Maximum duration including executor waiting, in (0, 30s].
    std::chrono::milliseconds timeout{1000};
    /// Optional upstream budget clips timeout and supplies
    /// correlationId.
    std::optional<Context> context;
    /// Exact route captured for this admission; no global client
    /// retargeting.
    std::optional<boost::asio::ip::tcp::endpoint> endpoint{};
};

/** @brief Enables a finite, sequential-only idle connection cache. */
struct ClientConfig
{
    /// Zero preserves one connection per call; positive values cannot
    /// exceed admission.
    std::size_t maxIdleConnections{0};
    /// An idle connection expires without extending any call
    /// deadline.
    std::chrono::milliseconds idleTimeout{100};
};

/** @brief Cancels an accepted call without retaining its connection.
 */
class Call
{
public:
    Call() = default;
    /** @brief Requests cancellation from any thread; repeated calls
     * coalesce. */
    void cancel() const;

private:
    explicit Call(std::weak_ptr<detail::Operation> operation);
    friend class Client;
    /// Completion revokes this weak operation handle.
    std::weak_ptr<detail::Operation> m_operation;
};

/** @brief Exchanges bounded protobuf requests over loopback
 * connections.
 *
 * call(), stop() and inflight() are thread-safe. Only accepted calls
 * invoke completion, exactly once on a shared strand. Rejections
 * return synchronously without posting callbacks, so overload cannot
 * create a hidden callback queue. There are no automatic retries.
 * The optional finite cache reuses a socket sequentially only after a
 * complete validated response explicitly acknowledges reuse. Idle and
 * closing owners remain bounded; no checkout waits for another call.
 * Transport loss after write admission returns OUTCOME_UNKNOWN, never
 * retryable. Deadline/cancellation also never imply that a remote
 * mutation rolled back; resolve it using the same idempotency key.
 *
 * The caller owns the executor and must keep pumping it through
 * cancellation and completion. This object owns no threads. Callbacks
 * must be short and must not block the strand. Destructor requests
 * stop; it does not join the executor.
 */
class Client final
{
public:
    static constexpr std::size_t maxFrame = 256 * 1024;
    using Completion = std::function<void(arena::rpc::Response)>;
    using Config = ClientConfig;
    struct Stats
    {
        std::size_t inflight{0};
        /// Includes completed operations whose cancellation handlers
        /// have not retired.
        std::size_t physicalCalls{0};
        std::size_t idleConnections{0};
        /// Includes closing socket owners until their final callback
        /// releases them.
        std::size_t physicalConnections{0};
        std::size_t pendingIdleHandlers{0};
        std::uint64_t opened{0}, reused{0};
        bool stopping{false}, stopped{false};
    };

    /** @brief Binds one exact loopback endpoint and finite admission
     * limit. Enabled diagnostics initializes its nonce before
     * admission.
     * @param[in] diagnostics Optional shared logger, no sink I/O
     * here.
     * @param[in] config Optional globally bounded sequential idle
     * cache.
     * @param[in] metrics Optional terminal counters and duration;
     * independent of logging and transport correlation.
     */
    Client(
        boost::asio::any_io_executor,
        boost::asio::ip::tcp::endpoint,
        std::size_t maxInflight = 128,
        std::shared_ptr<logging::StructuredLog> diagnostics = {},
        Config config = {},
        std::shared_ptr<arena::metrics::Registry> metrics = {}
    );
    ~Client() noexcept;
    Client(const Client&) = delete;
    Client& operator=(const Client&) = delete;

    /** @brief Copies a request and admits bounded work without
     * waiting.
     * @param[in] request Typed method/payload/key/token. IDs and
     * deadline are assigned here; a nonempty correlation_id is
     * preserved without a parent.
     * @param[in] options Local timeout and optional parent deadline.
     * @param[in] completion Invoked once for accepted calls;
     * exceptions are isolated from the executor.
     * @return Cancellation handle or immediate admission/validation
     * failure.
     */
    std::expected<Call, arena::rpc::Status> call(
        arena::rpc::Request request,
        Options options,
        Completion completion
    );

    /** @brief Retains caller credit through actual Operation member
     * destruction, after its buffers, completion and timer retire.
     * An idle cached connection or caller-retained reply may outlive
     * this token.
     */
    std::expected<Call, arena::rpc::Status> call(
        arena::rpc::Request request,
        Options options,
        Completion completion,
        std::shared_ptr<const void> physicalLifetime
    );

    /** @brief Closes admission immediately, then cancels accepted
     * work. */
    void stop();
    /** @brief Counts admitted calls before their completion is
     * dispatched. */
    std::size_t inflight() const;
    /** @brief Observes logical and physical shutdown without pumping
     * the executor. */
    Stats stats() const;
    /** @brief Counts admitted calls refused while acquiring a
     * physical connection. */
    std::uint64_t connectionOverloads() const noexcept;

private:
    /// Registry owns operations; each operation only weakly
    /// references it.
    std::shared_ptr<detail::ClientState> m_state;
};
} // namespace arena::internal_rpc
