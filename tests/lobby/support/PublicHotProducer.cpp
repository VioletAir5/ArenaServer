/** @file
 * @brief Original absolute pacing and bounded full-duplex public TCP
 * IO.
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "PublicHotProducer.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <optional>
#include <string_view>
#include <thread>
#include <utility>

namespace service::test::public_hot
{
namespace
{
using Bytes = std::span<const std::byte>;
using Mutable = std::span<std::byte>;
constexpr std::uint32_t controlMagic = 0x41524850;
constexpr std::uint32_t loopback = 0x7f000001;
constexpr std::int64_t warmNanos = 10'000'000'000LL;
constexpr std::array<std::uint32_t, 9> publicCodes{
    1001, 1002, 1003, 1004, 1005, 1006, 2001, 2002, 9000};
std::uint64_t
get(Bytes bytes, std::size_t offset, std::size_t count) noexcept
{
    std::uint64_t result = 0;
    for (auto b : bytes.subspan(offset, count))
        result = (result << 8) | std::to_integer<unsigned>(b);
    return result;
}
void put(
    Mutable bytes,
    std::size_t offset,
    std::size_t count,
    std::uint64_t value
) noexcept
{
    for (auto i = count; i; --i)
    {
        bytes[offset + i - 1] = std::byte(value & 255);
        value >>= 8;
    }
}
bool zeros(Bytes bytes) noexcept
{
    return std::all_of(
        bytes.begin(),
        bytes.end(),
        [](auto b) { return b == std::byte{}; }
    );
}
bool nonzero(Bytes bytes) noexcept
{
    return !zeros(bytes);
}
void header(Mutable bytes, unsigned kind) noexcept
{
    put(bytes, 0, 4, controlMagic);
    put(bytes, 4, 2, 1);
    put(bytes, 6, 2, kind);
}
bool headerValid(
    Bytes bytes, std::size_t size, unsigned kind
) noexcept
{
    return bytes.size() == size && get(bytes, 0, 4) == controlMagic &&
           get(bytes, 4, 2) == 1 && get(bytes, 6, 2) == kind;
}
void endpointPut(
    Mutable bytes, std::size_t offset, const EndpointTuple& endpoint
) noexcept
{
    put(bytes, offset, 4, endpoint.localAddress);
    put(bytes, offset + 4, 4, endpoint.peerAddress);
    put(bytes, offset + 8, 2, endpoint.localPort);
    put(bytes, offset + 10, 2, endpoint.peerPort);
}
EndpointTuple endpointGet(Bytes bytes, std::size_t offset) noexcept
{
    return {
        static_cast<std::uint32_t>(get(bytes, offset, 4)),
        static_cast<std::uint32_t>(get(bytes, offset + 4, 4)),
        static_cast<std::uint16_t>(get(bytes, offset + 8, 2)),
        static_cast<std::uint16_t>(get(bytes, offset + 10, 2))};
}
bool endpointValid(const EndpointTuple& e) noexcept
{
    return e.localAddress == loopback && e.peerAddress == loopback &&
           e.localPort && e.peerPort;
}
bool goValid(const Go& g) noexcept
{
    const auto schedule = OriginalSchedule::at(g.startNanos);
    return nonzero(g.nonce) && nonzero(g.sourcePin) &&
           nonzero(g.bootId) && g.controllerPid &&
           g.controllerBirth && g.lobbyPid && g.lobbyBirth &&
           g.producerPid && g.producerBirth && schedule &&
           schedule->end() == g.endNanos &&
           endpointValid(g.endpoint) && g.reply.room &&
           g.reply.incarnation && g.reply.positionLimit > 0 &&
           g.reply.members[0].player &&
           g.reply.members[0].player < g.reply.members[1].player &&
           g.reply.members[0].session && g.reply.members[1].session &&
           g.reply.members[0].session != g.reply.members[1].session &&
           g.reply.members[0].epoch && g.reply.members[1].epoch;
}
std::int64_t monotonic() noexcept
{
    timespec time{};
    if (::clock_gettime(CLOCK_MONOTONIC, &time) || time.tv_sec < 0 ||
        time.tv_nsec < 0 || time.tv_nsec >= 1'000'000'000LL ||
        time.tv_sec > (INT64_MAX - time.tv_nsec) / 1'000'000'000LL)
        return -1;
    return time.tv_sec * 1'000'000'000LL + time.tv_nsec;
}
struct Fd
{
    int value{-1};
    explicit Fd(int fd = -1) noexcept
        : value(fd)
    {
    }
    Fd(const Fd&) = delete;
    ~Fd()
    {
        close();
    }
    int close() noexcept
    {
        if (value < 0)
            return 0;
        const auto owned = std::exchange(value, -1);
        return ::close(owned);
    }
};
bool nonblocking(int fd) noexcept
{
    const auto flags = ::fcntl(fd, F_GETFL);
    const auto descriptor = ::fcntl(fd, F_GETFD);
    return flags >= 0 && descriptor >= 0 &&
           ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 &&
           ::fcntl(fd, F_SETFD, descriptor | FD_CLOEXEC) == 0;
}
bool readFile(
    const char* path, std::span<char> buffer, std::size_t& used
) noexcept
{
    Fd fd(::open(path, O_RDONLY | O_CLOEXEC));
    if (fd.value < 0)
        return false;
    used = 0;
    while (used < buffer.size())
    {
        const auto n = ::read(
            fd.value,
            buffer.data() + used,
            buffer.size() - used
        );
        if (n > 0)
            used += static_cast<std::size_t>(n);
        else if (!n)
            return true;
        else if (errno != EINTR)
            return false;
    }
    return false;
}
std::uint64_t processBirth(std::uint64_t pid) noexcept
{
    if (!pid || pid > INT_MAX)
        return 0;
    std::array<char, 64> path{};
    std::snprintf(
        path.data(),
        path.size(),
        "/proc/%llu/stat",
        static_cast<unsigned long long>(pid)
    );
    std::array<char, 4096> buffer{};
    std::size_t used = 0;
    if (!readFile(path.data(), buffer, used))
        return 0;
    std::string_view text(buffer.data(), used);
    const auto end = text.rfind(')');
    if (end == std::string_view::npos || end + 2 >= text.size())
        return 0;
    text.remove_prefix(end + 2);
    for (unsigned field = 3; field <= 22; ++field)
    {
        const auto space = text.find(' ');
        if (field == 22)
        {
            const auto token = text.substr(0, space);
            std::uint64_t value = 0;
            const auto result = std::from_chars(
                token.data(),
                token.data() + token.size(),
                value
            );
            return result.ec == std::errc{} &&
                           result.ptr == token.data() + token.size()
                       ? value
                       : 0;
        }
        if (space == std::string_view::npos)
            return 0;
        text.remove_prefix(space + 1);
    }
    return 0;
}
bool bootIdentity(std::array<std::byte, 16>& result) noexcept
{
    std::array<char, 64> buffer{};
    std::size_t used = 0;
    if (!readFile("/proc/sys/kernel/random/boot_id", buffer, used) ||
        used != 37 || buffer[36] != '\n')
        return false;
    unsigned nibble = 0;
    std::size_t index = 0;
    for (std::size_t i = 0; i != 36; ++i)
    {
        if (i == 8 || i == 13 || i == 18 || i == 23)
        {
            if (buffer[i] != '-')
                return false;
            continue;
        }
        const char c = buffer[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
            return false;
        const unsigned value = c <= '9' ? c - '0' : c - 'a' + 10;
        if (!(nibble++ & 1))
            result[index] = std::byte(value << 4);
        else
            result[index++] |= std::byte(value);
    }
    return index == result.size() && nonzero(result);
}
bool socketIdentity(int tcp, int control, Takeover& takeover) noexcept
{
    errno = 0;
    int kind = 0, domain = 0, error = 0;
    socklen_t size = sizeof(int);
    if (::getsockopt(tcp, SOL_SOCKET, SO_TYPE, &kind, &size) ||
        kind != SOCK_STREAM)
        return false;
    takeover.socketType = static_cast<std::uint32_t>(kind);
    size = sizeof(int);
    if (::getsockopt(tcp, SOL_SOCKET, SO_DOMAIN, &domain, &size) ||
        domain != AF_INET)
        return false;
    int protocol = 0;
    size = sizeof(protocol);
    if (::getsockopt(
            tcp,
            SOL_SOCKET,
            SO_PROTOCOL,
            &protocol,
            &size
        ) ||
        protocol != IPPROTO_TCP)
        return false;
    size = sizeof(int);
    if (::getsockopt(tcp, SOL_SOCKET, SO_ERROR, &error, &size) ||
        error)
        return false;
    sockaddr_in local{}, peer{};
    size = sizeof(local);
    if (::getsockname(
            tcp,
            reinterpret_cast<sockaddr*>(&local),
            &size
        ) ||
        size != sizeof(local))
        return false;
    size = sizeof(peer);
    if (::getpeername(
            tcp,
            reinterpret_cast<sockaddr*>(&peer),
            &size
        ) ||
        size != sizeof(peer) || peer.sin_family != AF_INET)
        return false;
    takeover.endpoint = {
        ntohl(local.sin_addr.s_addr),
        ntohl(peer.sin_addr.s_addr),
        ntohs(local.sin_port),
        ntohs(peer.sin_port)};
    if (!endpointValid(takeover.endpoint))
        return false;
    size = sizeof(int);
    if (::getsockopt(control, SOL_SOCKET, SO_TYPE, &kind, &size) ||
        kind != SOCK_STREAM)
        return false;
    size = sizeof(int);
    if (::getsockopt(
            control,
            SOL_SOCKET,
            SO_DOMAIN,
            &domain,
            &size
        ) ||
        domain != AF_UNIX)
        return false;
    ucred credentials{};
    size = sizeof(credentials);
    if (::getsockopt(
            control,
            SOL_SOCKET,
            SO_PEERCRED,
            &credentials,
            &size
        ) ||
        size != sizeof(credentials) ||
        credentials.pid != ::getppid() ||
        credentials.uid != ::geteuid())
        return false;
    takeover.parentPid = static_cast<std::uint64_t>(credentials.pid);
    takeover.parentUid = credentials.uid;
    return nonblocking(tcp) && nonblocking(control);
}
bool clockIdentity(Takeover& takeover) noexcept
{
    // Linux steady_clock::sleep_until must use the same monotonic
    // epoch as GO.
    const auto before = monotonic();
    const auto
        steady = std::chrono::duration_cast<std::chrono::nanoseconds>(
                     std::chrono::steady_clock::now()
                         .time_since_epoch()
        )
                     .count();
    const auto after = monotonic();
    if (before < 0 || steady < before || steady > after)
        return false;
    for (const auto name : {"LD_PRELOAD", "LD_AUDIT"})
        if (const auto* value = std::getenv(name); value && *value)
            return false;
    takeover.monotonicNanos = after;
    takeover.clockId = CLOCK_MONOTONIC;
    return bootIdentity(takeover.bootId);
}
bool waitFd(int fd, short events, std::int64_t deadline) noexcept
{
    for (;;)
    {
        const auto now = monotonic();
        if (now < 0 || now >= deadline)
        {
            errno = now < 0 ? EIO : ETIMEDOUT;
            return false;
        }
        const auto timeout = static_cast<int>(std::min<std::int64_t>(
            100,
            (deadline - now + 999999) / 1000000
        ));
        pollfd value{fd, events, 0};
        const auto n = ::poll(&value, 1, timeout);
        if (n > 0)
        {
            if (value.revents & events)
                return true;
            errno = ECONNRESET;
            return false;
        }
        if (n < 0 && errno != EINTR)
            return false;
    }
}
bool controlWrite(int fd, Bytes bytes, std::int64_t deadline) noexcept
{
    std::size_t offset = 0;
    while (offset < bytes.size())
    {
        const auto now = monotonic();
        if (now < 0 || now >= deadline)
        {
            errno = now < 0 ? EIO : ETIMEDOUT;
            return false;
        }
        const auto count = ::send(
            fd,
            bytes.data() + offset,
            bytes.size() - offset,
            MSG_NOSIGNAL
        );
        if (count > 0)
            offset += static_cast<std::size_t>(count);
        else if (count < 0 && errno == EINTR)
            continue;
        else if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
        {
            if (!waitFd(fd, POLLOUT, deadline))
                return false;
        }
        else
        {
            if (!count)
                errno = 0;
            return false;
        }
    }
    return true;
}
bool controlRead(
    int fd, Mutable bytes, std::int64_t deadline
) noexcept
{
    std::size_t offset = 0;
    while (offset < bytes.size())
    {
        const auto now = monotonic();
        if (now < 0 || now >= deadline)
        {
            errno = now < 0 ? EIO : ETIMEDOUT;
            return false;
        }
        const auto count = ::recv(
            fd,
            bytes.data() + offset,
            bytes.size() - offset,
            0
        );
        if (count > 0)
            offset += static_cast<std::size_t>(count);
        else if (count < 0 && errno == EINTR)
            continue;
        else if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
        {
            if (!waitFd(fd, POLLIN, deadline))
                return false;
        }
        else
        {
            if (!count)
                errno = 0;
            return false;
        }
    }
    return true;
}
std::array<std::uint64_t, 20> scalars(const ProducerResult& r
) noexcept
{
    return {
        r.generated,
        r.enqueued,
        r.written,
        r.replies,
        r.sentBytes,
        r.receivedBytes,
        r.sendCalls,
        r.receiveCalls,
        r.sendWouldBlock,
        r.receiveWouldBlock,
        r.sendInterrupted,
        r.receiveInterrupted,
        r.lateWakeups,
        r.maximumWakeLag,
        r.unresolvedAtClose,
        r.unsentAtEnd,
        r.finalWriteCrossings,
        r.controlExtraBytes,
        r.sendZero,
        r.receiveEof};
}
void setScalars(
    ProducerResult& r, const std::array<std::uint64_t, 20>& x
) noexcept
{
    r.generated = x[0];
    r.enqueued = x[1];
    r.written = x[2];
    r.replies = x[3];
    r.sentBytes = x[4];
    r.receivedBytes = x[5];
    r.sendCalls = x[6];
    r.receiveCalls = x[7];
    r.sendWouldBlock = x[8];
    r.receiveWouldBlock = x[9];
    r.sendInterrupted = x[10];
    r.receiveInterrupted = x[11];
    r.lateWakeups = x[12];
    r.maximumWakeLag = x[13];
    r.unresolvedAtClose = x[14];
    r.unsentAtEnd = x[15];
    r.finalWriteCrossings = x[16];
    r.controlExtraBytes = x[17];
    r.sendZero = x[18];
    r.receiveEof = x[19];
}
} // namespace

std::array<std::byte, takeoverBytes> encodeTakeover(const Takeover& t
) noexcept
{
    std::array<std::byte, takeoverBytes> bytes{};
    header(bytes, 1);
    put(bytes, 8, 8, t.pid);
    put(bytes, 16, 8, t.birthTicks);
    put(bytes, 24, 4, t.uid);
    put(bytes, 28, 4, t.socketType);
    put(bytes, 32, 8, t.monotonicNanos);
    std::copy(t.bootId.begin(), t.bootId.end(), bytes.begin() + 40);
    endpointPut(bytes, 56, t.endpoint);
    put(bytes, 68, 4, t.clockId);
    put(bytes, 72, 8, t.parentPid);
    put(bytes, 80, 4, t.parentUid);
    return bytes;
}
std::expected<Takeover, ProducerFailure> decodeTakeover(Bytes bytes
) noexcept
{
    if (!headerValid(bytes, takeoverBytes, 1) ||
        !zeros(bytes.subspan(84)))
        return std::unexpected(ProducerFailure::Control);
    Takeover t;
    t.pid = get(bytes, 8, 8);
    t.birthTicks = get(bytes, 16, 8);
    t.uid = get(bytes, 24, 4);
    t.socketType = get(bytes, 28, 4);
    const auto mono = get(bytes, 32, 8);
    if (mono > INT64_MAX)
        return std::unexpected(ProducerFailure::Clock);
    t.monotonicNanos = mono;
    std::copy_n(bytes.begin() + 40, 16, t.bootId.begin());
    t.endpoint = endpointGet(bytes, 56);
    t.clockId = get(bytes, 68, 4);
    t.parentPid = get(bytes, 72, 8);
    t.parentUid = get(bytes, 80, 4);
    if (!t.pid || !t.birthTicks || !t.parentPid ||
        t.uid != t.parentUid || t.socketType != SOCK_STREAM ||
        t.clockId != CLOCK_MONOTONIC || !nonzero(t.bootId) ||
        !endpointValid(t.endpoint))
        return std::unexpected(ProducerFailure::Identity);
    return t;
}
std::array<std::byte, goBytes> encodeGo(const Go& g) noexcept
{
    std::array<std::byte, goBytes> bytes{};
    header(bytes, 2);
    std::copy(g.nonce.begin(), g.nonce.end(), bytes.begin() + 8);
    std::copy(
        g.sourcePin.begin(),
        g.sourcePin.end(),
        bytes.begin() + 24
    );
    std::copy(g.bootId.begin(), g.bootId.end(), bytes.begin() + 56);
    put(bytes, 72, 8, g.controllerPid);
    put(bytes, 80, 8, g.controllerBirth);
    put(bytes, 88, 8, g.lobbyPid);
    put(bytes, 96, 8, g.lobbyBirth);
    put(bytes, 104, 8, g.producerPid);
    put(bytes, 112, 8, g.producerBirth);
    put(bytes, 120, 8, g.startNanos);
    put(bytes, 128, 8, g.endNanos);
    endpointPut(bytes, 136, g.endpoint);
    put(bytes, 148, 8, g.reply.room);
    put(bytes, 156, 8, g.reply.incarnation);
    for (std::size_t i = 0; i != 2; ++i)
    {
        put(bytes, 164 + i * 24, 8, g.reply.members[i].player);
        put(bytes, 172 + i * 24, 8, g.reply.members[i].session);
        put(bytes, 180 + i * 24, 8, g.reply.members[i].epoch);
    }
    put(bytes,
        212,
        4,
        static_cast<std::uint32_t>(g.reply.positionLimit));
    return bytes;
}
std::expected<Go, ProducerFailure> decodeGo(Bytes bytes) noexcept
{
    if (!headerValid(bytes, goBytes, 2) || !zeros(bytes.subspan(216)))
        return std::unexpected(ProducerFailure::Control);
    Go g;
    std::copy_n(bytes.begin() + 8, 16, g.nonce.begin());
    std::copy_n(bytes.begin() + 24, 32, g.sourcePin.begin());
    std::copy_n(bytes.begin() + 56, 16, g.bootId.begin());
    g.controllerPid = get(bytes, 72, 8);
    g.controllerBirth = get(bytes, 80, 8);
    g.lobbyPid = get(bytes, 88, 8);
    g.lobbyBirth = get(bytes, 96, 8);
    g.producerPid = get(bytes, 104, 8);
    g.producerBirth = get(bytes, 112, 8);
    const auto start = get(bytes, 120, 8), end = get(bytes, 128, 8);
    if (start > INT64_MAX || end > INT64_MAX)
        return std::unexpected(ProducerFailure::Go);
    g.startNanos = start;
    g.endNanos = end;
    g.endpoint = endpointGet(bytes, 136);
    g.reply.room = get(bytes, 148, 8);
    g.reply.incarnation = get(bytes, 156, 8);
    for (std::size_t i = 0; i != 2; ++i)
        g.reply.members[i] = {
            get(bytes, 164 + i * 24, 8),
            get(bytes, 172 + i * 24, 8),
            get(bytes, 180 + i * 24, 8)};
    const auto limit = get(bytes, 212, 4);
    if (limit > INT32_MAX)
        return std::unexpected(ProducerFailure::Go);
    g.reply.positionLimit = limit;
    if (!goValid(g))
        return std::unexpected(ProducerFailure::Go);
    return g;
}
std::array<std::byte, resultBytes>
encodeResult(const ProducerResult& r) noexcept
{
    std::array<std::byte, resultBytes> bytes{};
    header(bytes, 3);
    std::copy(
        r.binding.nonce.begin(),
        r.binding.nonce.end(),
        bytes.begin() + 8
    );
    std::copy(
        r.binding.sourcePin.begin(),
        r.binding.sourcePin.end(),
        bytes.begin() + 24
    );
    std::copy(
        r.binding.bootId.begin(),
        r.binding.bootId.end(),
        bytes.begin() + 56
    );
    put(bytes, 72, 8, r.binding.producerPid);
    put(bytes, 80, 8, r.binding.producerBirth);
    put(bytes, 88, 8, r.binding.startNanos);
    put(bytes, 96, 8, r.binding.endNanos);
    put(bytes, 104, 4, static_cast<std::uint32_t>(r.failure));
    put(bytes, 108, 4, static_cast<std::uint32_t>(r.systemError));
    put(bytes, 112, 4, r.flags);
    put(bytes, 116, 4, r.wireError);
    put(bytes, 120, 4, r.peakOutstanding);
    const auto counters = scalars(r);
    for (std::size_t i = 0; i < counters.size(); ++i)
        put(bytes, 128 + i * 8, 8, counters[i]);
    for (std::size_t i = 0; i < r.inputResults.size(); ++i)
        put(bytes, 288 + i * 8, 8, r.inputResults[i]);
    for (std::size_t i = 0; i < r.publicErrors.size(); ++i)
        put(bytes, 352 + i * 8, 8, r.publicErrors[i]);
    for (std::size_t i = 0; i < r.samples.size(); ++i)
    {
        const auto& s = r.samples[i];
        const auto o = 512 + i * 32;
        put(bytes, o, 4, s.sequence);
        put(bytes, o + 8, 8, s.due);
        put(bytes, o + 16, 8, s.before);
        put(bytes, o + 24, 8, s.after);
    }
    return bytes;
}
std::expected<ProducerResult, ProducerFailure>
decodeResult(Bytes bytes) noexcept
{
    if (!headerValid(bytes, resultBytes, 3) ||
        !zeros(bytes.subspan(124, 4)) ||
        !zeros(bytes.subspan(424, 88)) || !zeros(bytes.subspan(4608)))
        return std::unexpected(ProducerFailure::Control);
    ProducerResult r;
    std::copy_n(bytes.begin() + 8, 16, r.binding.nonce.begin());
    std::copy_n(bytes.begin() + 24, 32, r.binding.sourcePin.begin());
    std::copy_n(bytes.begin() + 56, 16, r.binding.bootId.begin());
    r.binding.producerPid = get(bytes, 72, 8);
    r.binding.producerBirth = get(bytes, 80, 8);
    const auto start = get(bytes, 88, 8), end = get(bytes, 96, 8);
    if (start > INT64_MAX || end > INT64_MAX)
        return std::unexpected(ProducerFailure::Control);
    r.binding.startNanos = start;
    r.binding.endNanos = end;
    const auto failure = get(bytes, 104, 4);
    if (failure > static_cast<unsigned>(ProducerFailure::Internal))
        return std::unexpected(ProducerFailure::Control);
    r.failure = static_cast<ProducerFailure>(failure);
    const auto error = get(bytes, 108, 4);
    if (error > INT32_MAX)
        return std::unexpected(ProducerFailure::Control);
    r.systemError = error;
    r.flags = get(bytes, 112, 4);
    r.wireError = get(bytes, 116, 4);
    r.peakOutstanding = get(bytes, 120, 4);
    if (r.flags > 31 || r.wireError > 8 ||
        r.peakOutstanding > pendingLimit)
        return std::unexpected(ProducerFailure::Control);
    std::array<std::uint64_t, 20> counters{};
    for (std::size_t i = 0; i < counters.size(); ++i)
        counters[i] = get(bytes, 128 + i * 8, 8);
    setScalars(r, counters);
    std::uint64_t classified = 0;
    for (std::size_t i = 0; i < r.inputResults.size(); ++i)
    {
        r.inputResults[i] = get(bytes, 288 + i * 8, 8);
        if (r.inputResults[i] > totalInputs)
            return std::unexpected(ProducerFailure::Control);
        classified += r.inputResults[i];
    }
    for (std::size_t i = 0; i < r.publicErrors.size(); ++i)
    {
        r.publicErrors[i] = get(bytes, 352 + i * 8, 8);
        if (r.publicErrors[i] > totalInputs)
            return std::unexpected(ProducerFailure::Control);
        classified += r.publicErrors[i];
    }
    if (r.generated > totalInputs || r.enqueued > r.generated ||
        r.written > r.enqueued || r.replies > r.written ||
        classified != r.replies || r.inputResults[0] ||
        r.unresolvedAtClose > r.peakOutstanding ||
        r.peakOutstanding > r.enqueued ||
        r.enqueued != r.replies + r.unresolvedAtClose)
        return std::unexpected(ProducerFailure::Control);
    const auto schedule = OriginalSchedule::at(r.binding.startNanos);
    if ((r.flags & 2) &&
        (!schedule || schedule->end() != r.binding.endNanos ||
         !nonzero(r.binding.nonce) || !nonzero(r.binding.sourcePin) ||
         !nonzero(r.binding.bootId) || !r.binding.producerPid ||
         !r.binding.producerBirth))
        return std::unexpected(ProducerFailure::Control);
    const bool complete = r.failure == ProducerFailure::None &&
                          (r.flags & 15) == 15 &&
                          r.generated == totalInputs &&
                          r.enqueued == totalInputs &&
                          r.written == totalInputs &&
                          r.replies == totalInputs &&
                          !r.unresolvedAtClose;
    if (static_cast<bool>(r.flags & 16) != complete ||
        (!(r.flags & 16) && r.failure == ProducerFailure::None))
        return std::unexpected(ProducerFailure::Control);
    for (std::size_t i = 0; i < r.samples.size(); ++i)
    {
        const auto o = 512 + i * 32;
        auto& s = r.samples[i];
        s.sequence = get(bytes, o, 4);
        if (get(bytes, o + 4, 4))
            return std::unexpected(ProducerFailure::Control);
        const auto due = get(bytes, o + 8, 8),
                   before = get(bytes, o + 16, 8),
                   after = get(bytes, o + 24, 8);
        if (due > INT64_MAX || before > INT64_MAX ||
            after > INT64_MAX)
            return std::unexpected(ProducerFailure::Control);
        s.due = due;
        s.before = before;
        s.after = after;
        const auto expected = i < 64 ? i + 1 : totalInputs - 127 + i;
        if (!s.sequence)
        {
            if (due || before || after || expected <= r.written)
                return std::unexpected(ProducerFailure::Control);
        }
        else if(!(r.flags&2)||!schedule||s.sequence!=expected||s.sequence>r.written||s.due!=*schedule->due(s.sequence)||s.before>s.after||s.before<s.due)
            return std::unexpected(ProducerFailure::Control);
    }
    return r;
}

bool OutstandingQueue::push(ScheduledInput input) noexcept
{
    auto live = m_outstanding.load(std::memory_order_acquire);
    do
    {
        if (live >= pendingLimit)
            return false;
    } while (!m_outstanding.compare_exchange_weak(
        live,
        live + 1,
        std::memory_order_acq_rel,
        std::memory_order_acquire
    ));
    auto peak = m_peak.load(std::memory_order_relaxed);
    while (peak < live + 1 && !m_peak.compare_exchange_weak(
                                  peak,
                                  live + 1,
                                  std::memory_order_relaxed
                              ))
    {
    }
    const auto head = m_head.load(std::memory_order_relaxed);
    m_items[head % pendingLimit] = input;
    m_head.store(head + 1, std::memory_order_release);
    return true;
}
bool OutstandingQueue::pop(ScheduledInput& input) noexcept
{
    const auto tail = m_tail.load(std::memory_order_relaxed);
    if (tail == m_head.load(std::memory_order_acquire))
        return false;
    input = m_items[tail % pendingLimit];
    m_tail.store(tail + 1, std::memory_order_release);
    return true;
}
bool OutstandingQueue::complete() noexcept
{
    auto live = m_outstanding.load(std::memory_order_acquire);
    do
    {
        if (!live)
            return false;
    } while (!m_outstanding.compare_exchange_weak(
        live,
        live - 1,
        std::memory_order_acq_rel,
        std::memory_order_acquire
    ));
    return true;
}
std::uint32_t OutstandingQueue::outstanding() const noexcept
{
    return m_outstanding.load(std::memory_order_acquire);
}
std::uint32_t OutstandingQueue::peak() const noexcept
{
    return m_peak.load(std::memory_order_relaxed);
}
void OutstandingQueue::resetAfterClose() noexcept
{
    m_tail.store(m_head.load());
    m_outstanding.store(0);
}

WriteAttempt writeSome(int fd, Bytes bytes) noexcept
{
    WriteAttempt result;
    result.before = monotonic();
    const auto
        count = ::send(fd, bytes.data(), bytes.size(), MSG_NOSIGNAL);
    const auto error = count < 0 ? errno : 0;
    result.after = monotonic();
    if (count >= 0)
        result.bytes = static_cast<std::size_t>(count);
    else
        result.error = error;
    return result;
}

namespace
{
struct BatchFrame
{
    ScheduledInput input;
    PendingRequests::Handle handle;
    std::size_t end{0};
};
class Runtime final
{
public:
    Runtime(int tcp, int control) noexcept
        : m_tcp(tcp)
        , m_control(control == tcp ? -1 : control)
    {
    }
    ~Runtime()
    {
        m_stop.store(true, std::memory_order_release);
        m_tcp.close();
        if (m_pacer.joinable())
            m_pacer.join();
    }
    ProducerResult run() noexcept
    {
        const auto entered = monotonic();
        if (entered < 0 || entered > INT64_MAX - guardNanos)
        {
            fail(ProducerFailure::Clock);
            return finish();
        }
        m_guard = entered + guardNanos;
        if (m_tcp.value < 3 || m_control.value < 3)
        {
            fail(ProducerFailure::Descriptors);
            return finish();
        }
        if (!nonblocking(m_control.value))
        {
            fail(ProducerFailure::Descriptors, errno);
            return finish();
        }
        m_takeover.pid = ::getpid();
        m_takeover.birthTicks = processBirth(m_takeover.pid);
        m_takeover.uid = ::geteuid();
        if (!m_takeover.birthTicks ||
            !socketIdentity(m_tcp.value, m_control.value, m_takeover))
        {
            fail(ProducerFailure::Identity, errno);
            return finish();
        }
        if (!clockIdentity(m_takeover))
        {
            fail(ProducerFailure::Clock);
            return finish();
        }
        m_result.binding.producerPid = m_takeover.pid;
        m_result.binding.producerBirth = m_takeover.birthTicks;
        m_result.binding.bootId = m_takeover.bootId;
        if (!controlWrite(
                m_control.value,
                encodeTakeover(m_takeover),
                m_guard
            ))
        {
            fail(ProducerFailure::Control, errno);
            return finish();
        }
        m_result.flags |= 1;
        std::array<std::byte, goBytes> bytes{};
        if (!controlRead(m_control.value, bytes, m_guard))
        {
            fail(ProducerFailure::Control, errno);
            return finish();
        }
        const auto go = decodeGo(bytes);
        if (!go)
        {
            fail(go.error());
            return finish();
        }
        m_result.binding = *go;
        const auto& binding = m_result.binding;
        if (binding.producerPid != m_takeover.pid ||
            binding.producerBirth != m_takeover.birthTicks ||
            binding.controllerPid != m_takeover.parentPid ||
            binding.endpoint != m_takeover.endpoint ||
            binding.bootId != m_takeover.bootId ||
            processBirth(binding.controllerPid) !=
                binding.controllerBirth ||
            processBirth(binding.lobbyPid) != binding.lobbyBirth)
        {
            fail(ProducerFailure::Identity);
            return finish();
        }
        const auto now = monotonic();
        if (now < 0)
        {
            fail(ProducerFailure::Clock);
            return finish();
        }
        if (binding.startNanos <= now)
        {
            fail(ProducerFailure::LateGo);
            return finish();
        }
        if (binding.startNanos - now > warmNanos ||
            binding.endNanos > m_guard - tailNanos)
        {
            fail(ProducerFailure::Go);
            return finish();
        }
        m_result.flags |= 2;
        m_reader.emplace(m_receive, binding.reply);
        try
        {
            m_pacer = std::thread([this] { pace(); });
        }
        catch (...)
        {
            fail(ProducerFailure::Thread);
            return finish();
        }
        io();
        return finish();
    }

private:
    void fail(ProducerFailure failure, int error = 0) noexcept
    {
        auto expected = ProducerFailure::None;
        if (m_failure.compare_exchange_strong(
                expected,
                failure,
                std::memory_order_acq_rel
            ))
            m_error.store(error, std::memory_order_release);
        m_stop.store(true, std::memory_order_release);
    }
    void pace() noexcept
    {
        try
        {
            const auto schedule = OriginalSchedule::at(
                m_result.binding.startNanos
            );
            // The last offer is only 10 us before the window ends.
            // Wake early for the final 5 ms, then wait for each
            // original due.
            const auto spinFrom = schedule->end() - 5'000'000;
            for (std::uint32_t sequence = 1; sequence <= totalInputs;
                 ++sequence)
            {
                const auto due = *schedule->due(sequence);
                const auto sleepUntil = std::min(due, spinFrom);
                auto now = monotonic();
                if (now >= 0 && now < sleepUntil)
                {
                    std::this_thread::sleep_until(
                        std::chrono::steady_clock::time_point(
                            std::chrono::nanoseconds(sleepUntil)
                        )
                    );
                    now = monotonic();
                }
                while (now >= 0 && now < due &&
                       !m_stop.load(std::memory_order_acquire))
                    now = monotonic();
                if (m_stop.load(std::memory_order_acquire))
                    break;
                if (now < 0)
                {
                    fail(ProducerFailure::Clock);
                    break;
                }
                if (now >= schedule->end())
                {
                    fail(ProducerFailure::GenerationWindow);
                    break;
                }
                ++m_generated;
                if (now > due)
                {
                    ++m_lateWakeups;
                    m_maximumWakeLag = std::max(
                        m_maximumWakeLag,
                        static_cast<std::uint64_t>(now - due)
                    );
                }
                if (!m_queue.push({sequence, due}))
                {
                    fail(ProducerFailure::Capacity);
                    break;
                }
                ++m_enqueued;
            }
        }
        catch (...)
        {
            fail(ProducerFailure::Internal);
        }
        m_pacerDone.store(true, std::memory_order_release);
    }
    bool fill() noexcept
    {
        if (m_batchOffset != m_batchSize)
            return true;
        m_batchOffset = m_batchSize = m_batchCount =
            m_batchCompleted = 0;
        while (m_batchCount < batchFrames)
        {
            ScheduledInput input;
            if (!m_queue.pop(input))
                break;
            const auto handle = m_pending.reserve(input.sequence);
            if (!handle)
            {
                m_result.wireError = static_cast<unsigned>(
                                         handle.error()
                                     ) +
                                     1;
                fail(ProducerFailure::Correlation);
                return false;
            }
            const auto frame = encodeInput(
                m_result.binding.reply.incarnation,
                m_result.binding.reply.members[0].epoch,
                input.sequence
            );
            if (!frame || frame->size > m_batch.size() - m_batchSize)
            {
                fail(ProducerFailure::Wire);
                return false;
            }
            std::copy_n(
                frame->bytes.begin(),
                frame->size,
                m_batch.begin() + m_batchSize
            );
            m_batchSize += frame->size;
            m_frames[m_batchCount++] = {input, *handle, m_batchSize};
        }
        return true;
    }
    void send() noexcept
    {
        if (m_batchOffset == m_batchSize)
            return;
        if (monotonic() >= m_result.binding.endNanos)
        {
            m_result.unsentAtEnd = m_queue.outstanding() -
                                   m_pending.size() + m_batchCount -
                                   m_batchCompleted;
            fail(ProducerFailure::UnsentAtEnd);
            return;
        }
        const auto attempt = writeSome(
            m_tcp.value,
            std::span(m_batch)
                .subspan(m_batchOffset, m_batchSize - m_batchOffset)
        );
        ++m_result.sendCalls;
        if (attempt.before < 0 || attempt.after < attempt.before)
        {
            fail(ProducerFailure::Clock);
            return;
        }
        if (attempt.error)
        {
            if (attempt.error == EAGAIN ||
                attempt.error == EWOULDBLOCK)
                ++m_result.sendWouldBlock;
            else if (attempt.error == EINTR)
                ++m_result.sendInterrupted;
            else
                fail(ProducerFailure::Send, attempt.error);
            return;
        }
        if (!attempt.bytes)
        {
            ++m_result.sendZero;
            fail(ProducerFailure::Send);
            return;
        }
        m_batchOffset += attempt.bytes;
        m_result.sentBytes += attempt.bytes;
        while (m_batchCompleted < m_batchCount &&
               m_frames[m_batchCompleted].end <= m_batchOffset)
        {
            const auto& frame = m_frames[m_batchCompleted++];
            if (!m_pending.markWritten(frame.handle))
            {
                fail(ProducerFailure::Correlation);
                return;
            }
            ++m_result.written;
            // A return afterT1 is uncertainty, not proof of an AH
            // outside-window.
            if (attempt.after >= m_result.binding.endNanos)
                ++m_result.finalWriteCrossings;
            const auto sequence = frame.input.sequence;
            if (sequence <= 64 || sequence > totalInputs - 64)
            {
                const auto index = sequence <= 64
                                       ? sequence - 1
                                       : 64 + sequence -
                                             (totalInputs - 63);
                m_result.samples[index] = {
                    sequence,
                    frame.input.due,
                    attempt.before,
                    attempt.after};
            }
        }
    }
    void receive() noexcept
    {
        // Finite work per turn preserves control/guard and send
        // progress.
        for (unsigned turn = 0; turn != 64; ++turn)
        {
            const auto count = ::recv(
                m_tcp.value,
                m_readChunk.data(),
                m_readChunk.size(),
                0
            );
            ++m_result.receiveCalls;
            if (count < 0)
            {
                if (errno == EAGAIN || errno == EWOULDBLOCK)
                    ++m_result.receiveWouldBlock;
                else if (errno == EINTR)
                    ++m_result.receiveInterrupted;
                else
                    fail(ProducerFailure::Receive, errno);
                return;
            }
            if (!count)
            {
                ++m_result.receiveEof;
                fail(ProducerFailure::PeerClosed);
                return;
            }
            m_result.receivedBytes += static_cast<std::size_t>(count);
            Bytes bytes(
                m_readChunk.data(),
                static_cast<std::size_t>(count)
            );
            while (!bytes.empty())
            {
                const auto read = m_reader->feed(bytes);
                if (read.error)
                {
                    m_result.wireError = static_cast<unsigned>(
                                             *read.error
                                         ) +
                                         1;
                    fail(ProducerFailure::Wire);
                    return;
                }
                if (!read.consumed)
                {
                    fail(ProducerFailure::Internal);
                    return;
                }
                bytes = bytes.subspan(read.consumed);
                if (!read.reply)
                    continue;
                const auto& reply = *read.reply;
                if (!m_pending.complete(reply.sequence) ||
                    !m_queue.complete())
                {
                    fail(ProducerFailure::Correlation);
                    return;
                }
                ++m_result.replies;
                if (reply.publicError)
                {
                    const auto found = std::find(
                        publicCodes.begin(),
                        publicCodes.end(),
                        reply.publicError
                    );
                    if (found == publicCodes.end())
                    {
                        fail(ProducerFailure::Wire);
                        return;
                    }
                    ++m_result.publicErrors[static_cast<std::size_t>(
                        found - publicCodes.begin()
                    )];
                }
                else
                    ++m_result.inputResults[reply.inputResult];
            }
        }
    }
    void io() noexcept
    {
        while (!m_stop.load(std::memory_order_acquire))
        {
            const auto now = monotonic();
            if (now < 0)
            {
                fail(ProducerFailure::Clock);
                break;
            }
            if (now >= m_guard)
            {
                fail(ProducerFailure::Guard);
                break;
            }
            if (now >= m_result.binding.endNanos + tailNanos)
            {
                fail(ProducerFailure::TailTimeout);
                break;
            }
            if (!fill())
                break;
            if (now >= m_result.binding.endNanos &&
                m_batchOffset != m_batchSize)
            {
                send();
                break;
            }
            if (m_pacerDone.load(std::memory_order_acquire) &&
                !m_queue.outstanding() &&
                now >= m_result.binding.endNanos)
            {
                receive();
                if (m_reader->pendingBytes())
                    fail(ProducerFailure::Wire);
                break;
            }
            pollfd descriptors[2]{
                {m_tcp.value,
                 static_cast<short>(
                     POLLIN |
                     (m_batchOffset < m_batchSize ? POLLOUT : 0)
                 ),
                 0},
                {m_control.value, POLLIN, 0}};
            // During offers, do not inject a1ms wake delay into a10us
            // schedule. This external IO owner deliberately spins;
            // its CPU is reported.
            const auto ready = ::poll(
                descriptors,
                2,
                now < m_result.binding.endNanos ? 0 : 1
            );
            if (ready < 0)
            {
                if (errno == EINTR)
                    continue;
                fail(ProducerFailure::Receive, errno);
                break;
            }
            if (descriptors[1].revents)
            {
                std::array<std::byte, 1> extra{};
                const auto n = ::recv(
                    m_control.value,
                    extra.data(),
                    extra.size(),
                    MSG_DONTWAIT
                );
                if (n > 0)
                    m_result.controlExtraBytes += static_cast<
                        std::size_t>(n);
                if (n >= 0 ||
                    (errno != EAGAIN && errno != EWOULDBLOCK &&
                     errno != EINTR) ||
                    (descriptors[1].revents &
                     (POLLHUP | POLLERR | POLLNVAL)))
                {
                    fail(ProducerFailure::Control);
                    break;
                }
            }
            if (descriptors[0].revents & POLLOUT)
                send();
            if (m_stop.load(std::memory_order_acquire))
                break;
            if (descriptors[0].revents & (POLLIN | POLLHUP))
                receive();
            if (descriptors[0].revents & (POLLERR | POLLNVAL))
            {
                fail(ProducerFailure::Receive);
                break;
            }
        }
    }
    ProducerResult finish() noexcept
    {
        m_stop.store(true, std::memory_order_release);
        const bool owned = m_tcp.value >= 0;
        const auto closed = m_tcp.close();
        const auto closeError = errno;
        if (owned && (closed == 0 || closeError == EINTR))
            m_result.flags |= 8;
        else if (owned)
            fail(ProducerFailure::Descriptors, closeError);
        if (m_pacer.joinable())
            m_pacer.join();
        m_result.flags |= 4;
        m_result.generated = m_generated;
        m_result.enqueued = m_enqueued;
        m_result.lateWakeups = m_lateWakeups;
        m_result.maximumWakeLag = m_maximumWakeLag;
        m_result.peakOutstanding = m_queue.peak();
        m_result.unresolvedAtClose = m_queue.outstanding();
        const auto reserved = m_pending.retireAfterClose();
        if (reserved > m_result.unresolvedAtClose)
            fail(ProducerFailure::Internal);
        m_queue.resetAfterClose();
        m_result.failure = m_failure.load(std::memory_order_acquire);
        m_result.systemError = m_error.load(std::memory_order_acquire
        );
        if (m_result.failure == ProducerFailure::None &&
            m_result.generated == totalInputs &&
            m_result.enqueued == totalInputs &&
            m_result.written == totalInputs &&
            m_result.replies == totalInputs &&
            !m_result.unresolvedAtClose)
            m_result.flags |= 16;
        else if (m_result.failure == ProducerFailure::None)
            m_result.failure = ProducerFailure::Internal;
        if (m_control.value >= 3 && m_guard > 0)
        {
            const auto frame = encodeResult(m_result);
            if (!controlWrite(m_control.value, frame, m_guard) &&
                m_result.failure == ProducerFailure::None)
            {
                m_result.failure = ProducerFailure::Control;
                m_result.flags &= ~16u;
            }
        }
        m_control.close();
        return m_result;
    }
    Fd m_tcp, m_control;
    Takeover m_takeover;
    ProducerResult m_result;
    OutstandingQueue m_queue;
    PendingRequests m_pending;
    static_assert(
        sizeof(OutstandingQueue) + sizeof(PendingRequests) <=
        7 * 1024 * 1024
    );
    std::array<std::byte, receiveBytes> m_receive{};
    std::optional<ReplyReader> m_reader;
    std::array<std::byte, 16384> m_readChunk{};
    std::array<std::byte, batchBytes> m_batch{};
    std::array<BatchFrame, batchFrames> m_frames{};
    std::size_t m_batchOffset{0}, m_batchSize{0}, m_batchCount{0},
        m_batchCompleted{0};
    std::atomic<bool> m_stop{false}, m_pacerDone{false};
    std::atomic<ProducerFailure> m_failure{ProducerFailure::None};
    std::atomic<int> m_error{0};
    std::thread m_pacer;
    std::int64_t m_guard{0};
    /// Written only by pacer and read by owner after join.
    std::uint64_t m_generated{0}, m_enqueued{0}, m_lateWakeups{0},
        m_maximumWakeLag{0};
};
static_assert(sizeof(Runtime) <= 12 * 1024 * 1024);
} // namespace
ProducerResult runProducer(int tcp, int control) noexcept
{
    if (tcp < 3 || control < 3 || tcp == control)
    {
        if (tcp >= 3)
            ::close(tcp);
        if (control >= 3 && control != tcp)
            ::close(control);
        ProducerResult result;
        result.failure = ProducerFailure::Descriptors;
        result.flags = 4;
        return result;
    }
    try
    {
        return std::make_unique<Runtime>(tcp, control)->run();
    }
    catch (...)
    {
        // Only the one initial allocation can throw; Runtime
        // constructors and run are nonthrowing. Thus ownership was
        // never transferred here.
        if (tcp >= 0)
            ::close(tcp);
        if (control >= 0 && control != tcp)
            ::close(control);
        ProducerResult result;
        result.failure = ProducerFailure::Allocation;
        result.flags = 4;
        return result;
    }
}
} // namespace service::test::public_hot
