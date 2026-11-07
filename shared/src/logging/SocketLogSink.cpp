/** @file
 * @brief Adopts one validated socket and never blocks or retries a
 * write.
 */
#include "logging/SocketLogSink.h"

#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <system_error>
#include <utility>

namespace arena::logging
{
namespace
{
/** @brief Closes adoption failures, including allocation failure. */
struct Adoption
{
    /// Descriptor ownership transfers to State only after
    /// construction.
    int fd;
    ~Adoption() noexcept
    {
        if (fd >= 0)
            ::close(fd);
    }
    [[noreturn]] void fail(int code) const
    {
        throw std::system_error(
            code,
            std::generic_category(),
            "log socket adoption"
        );
    }
};
} // namespace

struct SocketLogSink::State
{
    explicit State(int ownedFd) noexcept
        : fd(ownedFd)
    {
    }
    ~State() noexcept
    {
        // Linux releases the descriptor even on EINTR; retry could
        // close reuse.
        ::close(fd);
    }
    WriteResult write(std::string_view bytes) noexcept
    {
        if (failure.load(std::memory_order_relaxed))
            return {0, WriteState::Failed};
        if (bytes.empty())
            return {0, WriteState::WouldBlock};
        const auto sent = ::send(
            fd,
            bytes.data(),
            bytes.size(),
            MSG_DONTWAIT | MSG_NOSIGNAL
        );
        if (sent > 0)
            return {
                static_cast<std::size_t>(sent),
                WriteState::Progress};
        const auto code = sent < 0 ? errno : EIO;
        if (code == EAGAIN || code == EWOULDBLOCK || code == EINTR)
            return {0, WriteState::WouldBlock};
        int expected = 0;
        failure.compare_exchange_strong(
            expected,
            code,
            std::memory_order_relaxed
        );
        return {0, WriteState::Failed};
    }
    /// Exclusively adopted descriptor, closed after the last callback
    /// copy.
    const int fd;
    /// Observer-safe permanent error; no arbitrary diagnostic text.
    std::atomic<int> failure{0};
};

SocketLogSink::SocketLogSink(int ownedFd)
{
    Adoption adopted{ownedFd};
    if (ownedFd < 0)
        adopted.fail(EBADF);
    int domain = 0, type = 0;
    socklen_t size = sizeof(domain);
    if (::getsockopt(ownedFd, SOL_SOCKET, SO_DOMAIN, &domain, &size) <
        0)
        adopted.fail(errno);
    if (domain != AF_UNIX)
        adopted.fail(EAFNOSUPPORT);
    size = sizeof(type);
    if (::getsockopt(ownedFd, SOL_SOCKET, SO_TYPE, &type, &size) < 0)
        adopted.fail(errno);
    if (type != SOCK_STREAM)
        adopted.fail(EPROTOTYPE);
    const auto status = ::fcntl(ownedFd, F_GETFL);
    if (status < 0)
        adopted.fail(errno);
    if (!(status & O_NONBLOCK))
        adopted.fail(EINVAL);
    sockaddr_storage peer{};
    size = sizeof(peer);
    if (::getpeername(
            ownedFd,
            reinterpret_cast<sockaddr*>(&peer),
            &size
        ) < 0)
        adopted.fail(errno);
    if (peer.ss_family != AF_UNIX)
        adopted.fail(EAFNOSUPPORT);
    const auto descriptorFlags = ::fcntl(ownedFd, F_GETFD);
    if (descriptorFlags < 0)
        adopted.fail(errno);
    if (!(descriptorFlags & FD_CLOEXEC) &&
        ::fcntl(ownedFd, F_SETFD, descriptorFlags | FD_CLOEXEC) < 0)
        adopted.fail(errno);
    m_state = std::make_shared<State>(ownedFd);
    adopted.fd = -1;
}
SocketLogSink::~SocketLogSink() noexcept = default;
SocketLogSink::SocketLogSink(SocketLogSink&&) noexcept = default;
SocketLogSink&
SocketLogSink::operator=(SocketLogSink&&) noexcept = default;
StructuredLog::Write SocketLogSink::writer() const
{
    if (!m_state)
        throw std::system_error(
            EBADF,
            std::generic_category(),
            "log socket writer"
        );
    return [state = m_state](std::string_view bytes) noexcept
    { return state->write(bytes); };
}
int SocketLogSink::error() const noexcept
{
    return m_state ? m_state->failure.load(std::memory_order_relaxed)
                   : EBADF;
}
} // namespace arena::logging
