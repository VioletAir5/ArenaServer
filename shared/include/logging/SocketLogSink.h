/** @file
 * @brief Owns one nonblocking Unix stream for bounded log writes.
 */
#pragma once

#include <memory>

#include "logging/StructuredLog.h"

namespace arena::logging
{
/** @brief Adopts a connected Unix socket without changing shared
 * status flags. No thread or queue is created. Use all writer copies
 * with one logger's serialized drainer; different loggers must not
 * interleave this stream. Keep each callback object alive through its
 * invocation. Each copy retains the descriptor after the
 * SocketLogSink handle is destroyed.
 */
class SocketLogSink final
{
public:
    /** @brief Takes exclusive descriptor ownership on every return
     * path. Requires connected AF_UNIX/SOCK_STREAM and O_NONBLOCK.
     * Invalid adoption throws std::system_error and closes an owned
     * nonnegative descriptor. Only descriptor-local FD_CLOEXEC may be
     * set; no F_SETFL or dup occurs.
     * @param[in] ownedFd Descriptor relinquished by the caller, even
     * on error.
     */
    explicit SocketLogSink(int ownedFd);
    ~SocketLogSink() noexcept;
    SocketLogSink(const SocketLogSink&) = delete;
    SocketLogSink& operator=(const SocketLogSink&) = delete;
    SocketLogSink(SocketLogSink&&) noexcept;
    SocketLogSink& operator=(SocketLogSink&&) noexcept;

    /** @brief Copies a strong FD owner into the existing logger
     * callback. Each nonempty healthy call makes one
     * send(MSG_DONTWAIT|MSG_NOSIGNAL). Partial progress is exact;
     * EAGAIN/EWOULDBLOCK/EINTR consume zero bytes. Empty input
     * returns WouldBlock without a syscall. Callback construction may
     * allocate; no allocation occurs while sending.
     */
    StructuredLog::Write writer() const;
    /** @brief Returns the first permanent send errno, or zero while
     * healthy. Safe concurrently with the serialized drainer.
     * Moved-from handles return EBADF. A permanent failure is sticky
     * and is never retried.
     */
    int error() const noexcept;

private:
    struct State;
    /// Shared ownership, never a duplicated open file description.
    std::shared_ptr<State> m_state;
};
} // namespace arena::logging
