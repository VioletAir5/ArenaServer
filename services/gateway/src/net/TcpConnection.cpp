/** @file
 * @brief Owns a nonblocking TCP socket and its buffered I/O.
 */
#include "net/TcpConnection.h"

#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <system_error>
#include <utility>

#include "net/Channel.h"
#include "net/EventLoop.h"
#include "net/Socket.h"

#include "ConnectionId.h"

namespace service::gateway
{
namespace
{
// Limit how much one socket dispatches before queued owner work can
// run.
constexpr std::size_t kReadDispatchBytes = 16 * 1024;
// Coalesce immediate replies while one inbound chunk is being
// delivered.
constexpr std::size_t kReadReplyBatchBytes = 16 * 1024;

EventLoop* requireConnectionLoop(EventLoop* loop)
{
    if (loop == nullptr || !loop->isInLoopThread())
    {
        throw std::logic_error(
            "TcpConnection construction requires "
            "owner EventLoop thread"
        );
    }
    return loop;
}
} // namespace

TcpConnection::TcpConnection(EventLoop* loop, Socket socket)
    : m_loop(requireConnectionLoop(loop))
    , m_id(detail::nextConnectionId())
    , m_socket(std::move(socket))
    , m_channel(m_socket.get())
{
    m_channel.enableReading();
    m_channel.enablePeerClose();
    m_channel.enableEdgeTriggered();

    m_channel.setReadCallback([this]() { handleRead(); });

    m_channel.setWriteCallback([this]() { handleWrite(); });

    m_channel.setCloseCallback([this]() { handleRead(); });

    m_channel.setErrorCallback([this]() { handleError(); });

    m_channel.setEventLoopCallback(
        [this]() { m_loop->updateChannel(&this->channel()); }
    );

    m_loop->addChannel(&m_channel);
}

TcpConnection::~TcpConnection() noexcept
{
    if (!m_loop->isInLoopThread())
    {
        // A destructor cannot marshal its remaining members back to
        // owner.
        std::terminate();
    }
}

std::uint64_t TcpConnection::id() const noexcept
{
    return m_id;
}

void TcpConnection::send(std::span<const std::byte> data)
{
    if (data.empty())
    {
        return;
    }
    const bool owner = m_loop->isInLoopThread();
    if (!owner && weak_from_this().expired())
    {
        throw std::logic_error(
            "TcpConnection foreign send requires shared ownership"
        );
    }
    // An output callback may close and release the caller on the
    // owner.
    auto keepAlive = owner ? weak_from_this().lock()
                           : std::shared_ptr<TcpConnection>{};
    bool overflow = false;
    bool scheduleDrain = false;
    bool drainNow = owner;
    {
        std::lock_guard lock(m_sendMutex);
        if (!m_acceptingSends)
        {
            return;
        }
        if (data.size() > kHardOutputLimit - m_pendingBytes)
        {
            m_acceptingSends = false;
            overflow = true;
        }
        else
        {
            // Only ingress buffers are mutable; the owner has not
            // borrowed this tail for a socket write.
            if (!m_sendQueue.empty() &&
                m_sendQueue.back().size() + data.size() <= 64 * 1024)
            {
                auto& tail = m_sendQueue.back();
                tail.insert(tail.end(), data.begin(), data.end());
            }
            else
            {
                m_sendQueue.emplace_back(data.begin(), data.end());
            }
            m_pendingBytes += data.size();
            if (owner && m_reading &&
                !m_outputBuffer.readableBytes() &&
                m_pendingBytes < kReadReplyBatchBytes)
            {
                m_readRepliesPending = true;
                drainNow = false;
            }
            else if (!owner && !m_sendDrainPosted)
            {
                m_sendDrainPosted = true;
                scheduleDrain = true;
            }
        }
    }
    if (overflow)
    {
        if (owner)
        {
            close();
        }
        else
        {
            m_loop->queueInLoop(
                [weak = weak_from_this()]
                {
                    if (auto self = weak.lock())
                    {
                        self->close();
                    }
                }
            );
        }
        return;
    }
    if (drainNow)
    {
        drainSendQueue();
    }
    else if (scheduleDrain)
    {
        m_loop->queueInLoop(
            [weak = weak_from_this()]
            {
                if (auto self = weak.lock())
                {
                    self->drainSendQueue();
                }
            }
        );
    }
}

void TcpConnection::drainSendQueue()
{
    if (!m_loop->isInLoopThread())
    {
        throw std::logic_error(
            "TcpConnection send drain requires owner"
        );
    }
    if (m_drainingSends)
    {
        return;
    }
    m_drainingSends = true;
    struct ResetFlag
    {
        bool& flag;
        ~ResetFlag()
        {
            flag = false;
        }
    } reset{m_drainingSends};
    for (;;)
    {
        std::deque<std::vector<std::byte>> incoming;
        {
            std::lock_guard lock(m_sendMutex);
            incoming.swap(m_sendQueue);
            m_sendDrainPosted = false;
            m_readRepliesPending = false;
        }
        if (incoming.empty() ||
            m_state == TcpConnectionState::Disconnected)
        {
            break;
        }
        for (const auto& bytes : incoming)
        {
            if (m_state == TcpConnectionState::Disconnected)
            {
                break;
            }
            sendInLoop(bytes);
        }
    }
    if (m_state == TcpConnectionState::WriteDraining ||
        m_state == TcpConnectionState::WriteDrainingPeerClosed)
    {
        finishShutdownWrite();
    }
    else if (
        m_state == TcpConnectionState::PeerHalfClosed &&
        pendingBytes() == 0
    )
    {
        close();
    }
}

void TcpConnection::sendInLoop(std::span<const std::byte> data)
{
    const char* ptr = reinterpret_cast<const char*>(data.data());
    std::size_t remaining = data.size();
    if (m_outputBuffer.readableBytes() == 0)
    {
        while (remaining != 0)
        {
            const ssize_t n = ::send(
                m_socket.get(),
                ptr,
                remaining,
                MSG_NOSIGNAL
            );
            if (n > 0)
            {
                m_lastActivity = std::chrono::steady_clock::now();
                ptr += n;
                remaining -= static_cast<std::size_t>(n);
                {
                    std::lock_guard lock(m_sendMutex);
                    m_pendingBytes -= static_cast<std::size_t>(n);
                }
                continue;
            }
            if (n < 0 && errno == EINTR)
            {
                continue;
            }
            if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
            {
                break;
            }
            handleIoError(errno);
            return;
        }
    }
    if (remaining != 0)
    {
        if (!m_outputBuffer.append(ptr, remaining))
        {
            std::cerr << "TcpConnection output limit reached fd="
                      << fd() << '\n';
            close();
            return;
        }
        notifyOutputChanged();
        if (m_state == TcpConnectionState::Disconnected)
        {
            return;
        }
        if (!m_channel.isWriting())
        {
            m_channel.enableWriting();
        }
    }
    else
    {
        notifyOutputChanged();
    }
}
bool TcpConnection::connected() const noexcept
{
    return m_state != TcpConnectionState::Disconnected;
}

std::size_t TcpConnection::pendingBytes() const noexcept
{
    std::lock_guard lock(m_sendMutex);
    return m_pendingBytes;
}

void TcpConnection::handleRead()
{
    if (m_state == TcpConnectionState::PeerHalfClosed ||
        m_state == TcpConnectionState::WriteDrainingPeerClosed ||
        m_state == TcpConnectionState::Disconnected || m_readPaused ||
        m_reading || m_readContinuationPosted)
    {
        return;
    }

    // resumeRead during a business callback must not invalidate its
    // input view.
    m_reading = true;
    struct ResetRead
    {
        bool& flag;
        ~ResetRead()
        {
            flag = false;
        }
    } reset{m_reading};
    const auto weak = weak_from_this();
    std::size_t
        remainingBudget = weak.expired()
                              ? std::numeric_limits<std::size_t>::max(
                                )
                              : kReadDispatchBytes;
    char buffer[8192];
    while (!m_readPaused)
    {
        const ssize_t n = ::read(
            m_socket.get(),
            buffer,
            std::min(sizeof(buffer), remainingBudget)
        );

        if (n > 0)
        {
            m_lastActivity = std::chrono::steady_clock::now();
            if (!m_inputBuffer.append(buffer, static_cast<size_t>(n)))
            {
                close();
                return;
            }

            const size_t readable = m_inputBuffer.readableBytes();
            if (m_messageCallback)
            {
                try
                {
                    m_messageCallback(
                        *this,
                        std::string_view(
                            m_inputBuffer.readPtr(),
                            readable
                        )
                    );
                }
                catch (...)
                {
                    if (m_readRepliesPending)
                        drainSendQueue();
                    throw;
                }
            }
            m_inputBuffer.skip(readable);
            if (m_readRepliesPending)
                drainSendQueue();

            if (m_state == TcpConnectionState::Disconnected)
            {
                return;
            }
            remainingBudget -= static_cast<std::size_t>(n);
            if (remainingBudget == 0 && !m_readPaused)
            {
                // An unread ET socket may supply no further edge.
                // Post one weak continuation after this callback
                // yields.
                m_loop->queueInLoop(
                    [weak]
                    {
                        if (auto self = weak.lock())
                        {
                            self->m_readContinuationPosted = false;
                            self->handleRead();
                        }
                    }
                );
                m_readContinuationPosted = true;
                return;
            }
            continue;
        }

        if (n == 0)
        {
            if (m_state == TcpConnectionState::WriteHalfClosed)
            {
                close();
            }
            else if (m_state == TcpConnectionState::WriteDraining)
            {
                m_state = TcpConnectionState::WriteDrainingPeerClosed;
                if (pendingBytes() == 0)
                {
                    finishShutdownWrite();
                }
                else if (m_outputBuffer.readableBytes() != 0)
                {
                    m_channel.enableWriting();
                }
            }
            else if (pendingBytes() == 0)
            {
                close();
            }
            else
            {
                m_state = TcpConnectionState::PeerHalfClosed;
                if (m_outputBuffer.readableBytes() != 0)
                {
                    m_channel.enableWriting();
                }
            }
            return;
        }

        if (errno == EINTR)
        {
            continue;
        }

        if (errno == EAGAIN || errno == EWOULDBLOCK)
        {
            return;
        }

        handleIoError(errno);
        return;
    }
}

void TcpConnection::handleWrite()
{
    if (m_state == TcpConnectionState::Disconnected)
    {
        return;
    }

    while (m_outputBuffer.readableBytes() > 0)
    {
        const ssize_t n = ::send(
            m_socket.get(),
            m_outputBuffer.readPtr(),
            m_outputBuffer.readableBytes(),
            MSG_NOSIGNAL
        );

        if (n > 0)
        {
            m_lastActivity = std::chrono::steady_clock::now();
            m_outputBuffer.skip(static_cast<size_t>(n));
            {
                std::lock_guard lock(m_sendMutex);
                m_pendingBytes -= static_cast<std::size_t>(n);
            }
            continue;
        }

        if (n < 0 && errno == EINTR)
        {
            continue;
        }

        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
        {
            break;
        }

        handleIoError(errno);
        return;
    }

    notifyOutputChanged();
    if (m_state == TcpConnectionState::Disconnected ||
        m_outputBuffer.readableBytes() != 0)
    {
        return;
    }
    if (pendingBytes() != 0)
    {
        if (m_channel.isWriting())
        {
            m_channel.disableWriting();
        }
        return;
    }

    if (m_state == TcpConnectionState::WriteDraining ||
        m_state == TcpConnectionState::WriteDrainingPeerClosed)
    {
        finishShutdownWrite();
        return;
    }

    if (m_state == TcpConnectionState::PeerHalfClosed)
    {
        close();
        return;
    }

    if (m_channel.isWriting())
    {
        m_channel.disableWriting();
    }
}

void TcpConnection::close()
{
    if (m_state == TcpConnectionState::Disconnected)
    {
        return;
    }

    m_state = TcpConnectionState::Disconnected;
    {
        std::lock_guard lock(m_sendMutex);
        m_acceptingSends = false;
        m_sendQueue.clear();
        m_sendDrainPosted = false;
        m_readRepliesPending = false;
        m_pendingBytes = 0;
    }

    // The close callback arranges owner-side Channel removal and
    // final release after the active event dispatch. Do not close the
    // fd here.

    if (m_closeCallback)
    {
        m_closeCallback(this);
    }
}

void TcpConnection::handleError()
{
    if (m_state == TcpConnectionState::Disconnected)
    {
        return;
    }

    int error = 0;
    socklen_t len = sizeof(error);

    if (::getsockopt(
            m_socket.get(),
            SOL_SOCKET,
            SO_ERROR,
            &error,
            &len
        ) < 0)
    {
        error = errno;
    }

    if (error == 0)
    {
        // EPOLLHUP without SO_ERROR can be an orderly close. Drain
        // readable bytes/EOF instead of discarding pending output.
        handleRead();
        return;
    }

    handleIoError(error);
}

void TcpConnection::setCloseCallback(CloseCallback cb)
{
    m_closeCallback = std::move(cb);
}

void TcpConnection::setMessageCallback(MessageCallback cb)
{
    m_messageCallback = std::move(cb);
}

void TcpConnection::setOutputCallback(OutputCallback cb)
{
    m_outputCallback = std::move(cb);
}

void TcpConnection::shutdown()
{
    if (m_state != TcpConnectionState::Connected &&
        m_state != TcpConnectionState::PeerHalfClosed)
    {
        return;
    }
    {
        std::lock_guard lock(m_sendMutex);
        m_acceptingSends = false;
    }
    drainSendQueue();
    if (m_state == TcpConnectionState::Disconnected)
    {
        return;
    }
    m_state = m_state == TcpConnectionState::PeerHalfClosed
                  ? TcpConnectionState::WriteDrainingPeerClosed
                  : TcpConnectionState::WriteDraining;
    if (pendingBytes() == 0)
    {
        finishShutdownWrite();
    }
    else if (!m_channel.isWriting())
    {
        m_channel.enableWriting();
    }
}

void TcpConnection::pauseRead()
{
    if (m_state == TcpConnectionState::Disconnected ||
        m_state == TcpConnectionState::PeerHalfClosed ||
        m_state == TcpConnectionState::WriteDrainingPeerClosed ||
        m_readPaused)
    {
        return;
    }

    m_channel.disableReading();
    m_readPaused = true;
}

void TcpConnection::resumeRead()
{
    if (m_state == TcpConnectionState::Disconnected ||
        m_state == TcpConnectionState::PeerHalfClosed ||
        m_state == TcpConnectionState::WriteDrainingPeerClosed ||
        !m_readPaused)
    {
        return;
    }

    m_channel.enableReading();
    m_readPaused = false;

    // Re-enabling EPOLLIN in ET mode may not create another edge for
    // bytes already in the socket. Drain them before returning.
    handleRead();
}

Channel& TcpConnection::channel() noexcept
{
    return m_channel;
}

int TcpConnection::fd() const noexcept
{
    return m_socket.get();
}

std::chrono::steady_clock::time_point
TcpConnection::lastActivity() const noexcept
{
    return m_lastActivity;
}

void TcpConnection::notifyOutputChanged()
{
    if (m_outputCallback && connected())
    {
        auto callback = m_outputCallback;
        try
        {
            callback(pendingBytes());
        }
        catch (...)
        {
            close();
        }
    }
}

void TcpConnection::finishShutdownWrite()
{
    if ((m_state != TcpConnectionState::WriteDraining &&
         m_state != TcpConnectionState::WriteDrainingPeerClosed) ||
        pendingBytes() != 0)
    {
        return;
    }

    try
    {
        m_socket.shutdownWrite();
    }
    catch (const std::system_error& error)
    {
        std::cerr << "TcpConnection shutdown write failed fd=" << fd()
                  << ": " << error.what() << '\n';
        close();
        return;
    }

    if (m_state == TcpConnectionState::WriteDrainingPeerClosed)
    {
        close();
        return;
    }

    m_state = TcpConnectionState::WriteHalfClosed;
    if (m_channel.isWriting())
    {
        m_channel.disableWriting();
    }
}

void TcpConnection::handleIoError(int error)
{
    if (error == ECONNRESET)
    {
        std::cerr << "TcpConnection peer reset fd=" << fd()
                  << ", error=" << error << '\n';
    }
    else if (error == EPIPE)
    {
        std::cerr << "TcpConnection peer write closed fd=" << fd()
                  << ", error=" << error << '\n';
    }
    else
    {
        std::cerr << "TcpConnection I/O error fd=" << fd()
                  << ", error=" << error << '\n';
    }
    close();
}
} // namespace service::gateway
