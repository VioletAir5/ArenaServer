/** @file
 * @brief Exchanges independent internal RPC frames on a bounded
 * loopback TCP channel.
 */
#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <string>
#include <string_view>

#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/strand.hpp>
#include <boost/system/error_code.hpp>

namespace arena::internal_rpc
{
enum class MultiplexSide
{
    Client,
    Server
};

enum class MultiplexFrameKind : std::uint8_t
{
    Request = 1,
    Response = 2,
    Cancel = 3,
    Admission = 4
};

struct MultiplexFrame
{
    /// The sender's role determines which kinds it may transmit.
    MultiplexFrameKind kind;
    /// Nonzero ID scoped to this connection.
    std::uint64_t callId;
    /// Payload ownership passes to the receive handler.
    std::string payload;
};

enum class MultiplexSendError
{
    Unavailable,
    Invalid,
    Capacity
};

/** @brief Owns one connected socket and serializes callbacks on its
 * strand. Send admission and stop are safe from other threads.
 * Request handlers own authentication, deadlines and durable
 * outcomes.
 */
class MultiplexedChannel final
{
public:
    using Owner = boost::asio::strand<boost::asio::any_io_executor>;
    static constexpr std::size_t framePrefixBytes = 13;
    static constexpr std::size_t maximumQueuedFrames = 4096;

    struct Limits
    {
        /// Largest inbound or outbound frame body, excluding the
        /// fixed 13-byte transport prefix.
        std::size_t maxPayloadBytes{16 * 1024};
        /// All outbound frames, including the active write.
        std::size_t maxQueuedFrames{256};
        /// All outbound encoded bytes, including frame prefixes and
        /// the active write.
        std::size_t maxQueuedBytes{1024 * 1024};
        /// Absolute limit from the first received bytes of a frame.
        /// Zero leaves streaming reads governed by the adapter.
        std::chrono::milliseconds readTimeout{0};
        /// Absolute limit from the first active write of a frame.
        /// Zero leaves streaming writes governed by the adapter.
        std::chrono::milliseconds writeTimeout{0};
        /// Permits the server to send a correlated admission notice.
        bool admissionNotices{false};
    };

    struct Stats
    {
        /// Outbound credits held by queued frames and the active
        /// write.
        std::size_t pendingFrames{0}, pendingBytes{0};
        /// New sends can reserve credits while this flag is true.
        bool accepting{false};
        /// The socket, buffer loans and closure callback have
        /// drained.
        bool stopped{false};
    };

    using Receive = std::function<void(MultiplexFrame)>;
    using Closed = std::function<void(boost::system::error_code)>;

    /** @brief Takes a connected loopback socket. The caller starts
     * execution after both handlers are ready.
     */
    MultiplexedChannel(
        boost::asio::ip::tcp::socket socket,
        MultiplexSide side,
        Limits limits,
        Receive receive,
        Closed closed
    );
    /** @brief Uses the adapter's existing serialization domain. */
    MultiplexedChannel(
        Owner owner,
        boost::asio::ip::tcp::socket socket,
        MultiplexSide side,
        Limits limits,
        Receive receive,
        Closed closed
    );
    ~MultiplexedChannel() noexcept;
    MultiplexedChannel(const MultiplexedChannel&) = delete;
    MultiplexedChannel& operator=(const MultiplexedChannel&) = delete;

    /** @brief Starts reception once. The socket executor must run
     * until a started channel delivers its closure callback.
     */
    void start();

    /** @brief Reserves and queues one complete frame in FIFO order.
     * Admission does not acknowledge peer receipt or application
     * work. An optional loan survives the active write and full
     * buffer retirement.
     */
    std::expected<void, MultiplexSendError> trySend(
        MultiplexFrameKind kind,
        std::uint64_t callId,
        std::string_view payload = {},
        std::shared_ptr<const void> physicalLifetime = {}
    );

    /** @brief Fences sends and closes the socket. A started channel
     * reports closure once on its strand after pending I/O drains.
     */
    void stop() noexcept;
    /** @brief Reads outbound credits and shutdown state from any
     * thread. */
    Stats stats() const noexcept;

private:
    struct State;
    /// Asynchronous handlers retain the state through buffer
    /// retirement.
    std::shared_ptr<State> m_state;
};
} // namespace arena::internal_rpc
