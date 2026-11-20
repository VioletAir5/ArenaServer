/** @file
 * @brief Implements a nonblocking, record-preserving diagnostic sink.
 */
#include "logging/UnixDatagramSink.h"

#include <sys/socket.h>
#include <sys/un.h>

#include <atomic>
#include <cerrno>
#include <cstddef>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <utility>

#include "os/FileDescriptor.h"

namespace arena::logging
{
namespace
{
struct Destination
{
    /// No mutation or descriptor replacement occurs during writes.
    service::FileDescriptor socket;
    sockaddr_un address{};
    socklen_t length{0};
    /// A datagram cannot make partial progress. Refuse further writes
    /// if that contract is ever violated rather than retrying bytes.
    std::atomic<bool> unusable{false};

    Destination(
        service::FileDescriptor descriptor,
        const sockaddr_un& target,
        socklen_t targetLength
    ) noexcept
        : socket(std::move(descriptor))
        , address(target)
        , length(targetLength)
    {
    }
};

bool completeRecord(std::string_view record) noexcept
{
    // The typed encoder emits one compact JSON object and one final
    // newline. This framing check is not a JSON parser or a redactor.
    return record.size() >= 3 && record.size() <= maxRecordBytes &&
           record.front() == '{' && record.ends_with("}\n") &&
           record.find('\n') == record.size() - 1 &&
           record.find('\r') == std::string_view::npos;
}
} // namespace

StructuredLog::Write unixDatagramWriter(std::string_view path)
{
    sockaddr_un address{};
    if (path.empty() || path.front() != '/' ||
        path.size() >= sizeof(address.sun_path) ||
        path.find('\0') != std::string_view::npos)
        throw std::invalid_argument("invalid logging socket path");
    address.sun_family = AF_UNIX;
    std::memcpy(address.sun_path, path.data(), path.size());
    const auto length = static_cast<socklen_t>(
        offsetof(sockaddr_un, sun_path) + path.size() + 1
    );
    service::FileDescriptor descriptor(::socket(
        AF_UNIX,
        SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC,
        0
    ));
    if (!descriptor.valid())
        throw std::runtime_error("logging socket creation failed");
    auto destination = std::make_shared<Destination>(
        std::move(descriptor),
        address,
        length
    );
    return [destination = std::move(destination
            )](std::string_view record) noexcept -> WriteResult
    {
        if (!completeRecord(record) || destination->unusable.load())
            return {0, WriteState::Failed};
        const auto sent = ::sendto(
            destination->socket.get(),
            record.data(),
            record.size(),
            MSG_DONTWAIT | MSG_NOSIGNAL,
            reinterpret_cast<const sockaddr*>(&destination->address),
            destination->length
        );
        if (sent < 0)
        {
            const auto failure = errno;
            if (failure == EAGAIN || failure == EWOULDBLOCK ||
                failure == EINTR)
                return {0, WriteState::WouldBlock};
            return {0, WriteState::Failed};
        }
        if (static_cast<std::size_t>(sent) != record.size())
        {
            destination->unusable.store(true);
            return {0, WriteState::Failed};
        }
        return {record.size(), WriteState::Progress};
    };
}
} // namespace arena::logging
