/** @file
 * @brief Implements allocation-free fixed control codecs and private
 * publication.
 */
#include "NormalAckOperations.h"

#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <bit>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <limits>

namespace service::lobby::app
{
namespace
{
using Bytes = std::span<const std::byte>;
using MutableBytes = std::span<std::byte>;
constexpr std::uint64_t periodNanos = 50'000'000;
constexpr std::uint64_t warmNanos = 10'000'000'000;
constexpr std::uint64_t measureNanos = 60'000'000'000;
constexpr std::uint64_t tailNanos = 30'000'000'000;
constexpr std::size_t artifactHeaderBytes = 512;
constexpr std::size_t rowBytes = 64;
constexpr std::size_t footerBytes = 32;
static_assert(NormalAckManifest::roomCount == 1000);
static_assert(NormalAckManifest::ordinalsPerRoom == 1200);
static_assert(NormalAckManifest::expected == 1'200'000);
static_assert(
    normalAckManifestBytes == normalAckHeaderBytes + 1001 * 16
);
static_assert(
    normalAckArtifactBytes ==
    artifactHeaderBytes + 1000 * rowBytes +
        NormalAckManifest::bitmapWords * 8 +
        (AckLatencyHistogram::bucketCount + 8) * 8 + footerBytes
);
static_assert(
    std::chrono::steady_clock::period::num == 1 &&
    std::chrono::steady_clock::period::den == 1'000'000'000
);
static_assert(
    std::numeric_limits<std::chrono::steady_clock::rep>::is_signed &&
    sizeof(std::chrono::steady_clock::rep) <= sizeof(std::int64_t)
);

std::uint64_t
read(Bytes bytes, std::size_t offset, std::size_t width) noexcept
{
    std::uint64_t result = 0;
    for (std::size_t i = 0; i < width; ++i)
        result = (result << 8) |
                 std::to_integer<unsigned>(bytes[offset + i]);
    return result;
}
void put(
    MutableBytes bytes,
    std::size_t offset,
    std::uint64_t value,
    std::size_t width = 8
) noexcept
{
    while (width)
    {
        --width;
        bytes[offset + width] = std::byte(value & 255);
        value >>= 8;
    }
}
void magic(MutableBytes bytes, std::string_view value) noexcept
{
    std::memcpy(bytes.data(), value.data(), value.size());
}
bool nonzero(Bytes bytes) noexcept
{
    return std::ranges::any_of(
        bytes,
        [](std::byte b) { return b != std::byte{}; }
    );
}
bool validBinding(const NormalAckBinding& binding) noexcept
{
    return nonzero(binding.nonce) && nonzero(binding.sourcePin) &&
           binding.pid && binding.birthTicks;
}
bool validCommand(NormalAckCommand command) noexcept
{
    return command == NormalAckCommand::Arm ||
           command == NormalAckCommand::Status ||
           command == NormalAckCommand::Stop;
}
bool validIdentity(RoomIdentity identity) noexcept
{
    return identity.room && identity.incarnation;
}
void header(
    MutableBytes bytes,
    const NormalAckBinding& binding,
    std::uint8_t command
) noexcept
{
    magic(bytes, "NACKCTL1");
    put(bytes, 8, 1, 2);
    put(bytes, 10, command, 1);
    std::copy(
        binding.nonce.begin(),
        binding.nonce.end(),
        bytes.begin() + 16
    );
    std::copy(
        binding.sourcePin.begin(),
        binding.sourcePin.end(),
        bytes.begin() + 32
    );
    put(bytes, 64, binding.pid);
    put(bytes, 72, binding.birthTicks);
    put(bytes, 80, 1000, 4);
    put(bytes, 84, 1200, 4);
    put(bytes, 88, periodNanos);
}
std::int64_t nanos(std::chrono::steady_clock::time_point time
) noexcept
{
    return time.time_since_epoch().count();
}
bool validStatus(const NormalAckStatus& status) noexcept
{
    return status.expectedCount == NormalAckManifest::expected &&
           status.seen <= status.expectedCount &&
           status.missing == status.expectedCount - status.seen &&
           status.warmRooms <= NormalAckManifest::roomCount;
}
void statusFields(
    MutableBytes bytes,
    const NormalAckStatus& status,
    bool durable,
    bool finalPercentile
) noexcept
{
    const unsigned flags = unsigned(status.enabled) |
                           unsigned(status.begun) << 1 |
                           unsigned(status.armed) << 2 |
                           unsigned(status.stopRequested) << 3 |
                           unsigned(status.finalized) << 4 |
                           unsigned(status.cohortComplete) << 5 |
                           unsigned(durable) << 6;
    put(bytes, 96, flags, 4);
    put(bytes, 104, status.expectedCount);
    put(bytes, 112, status.seen);
    put(bytes, 120, status.missing);
    put(bytes, 128, status.warmRooms);
    put(bytes, 136, status.collectorErrors);
    put(bytes, 144, status.lifecycleErrors);
    put(bytes, 152, status.observerFailures);
    put(bytes,
        160,
        static_cast<std::uint64_t>(nanos(status.warmStart)));
    put(bytes, 168, static_cast<std::uint64_t>(nanos(status.start)));
    put(bytes, 176, static_cast<std::uint64_t>(nanos(status.end)));
    put(bytes,
        184,
        static_cast<std::uint64_t>(nanos(status.tailDeadline)));
    if (finalPercentile && status.p99UpperNanos)
    {
        put(bytes, 192, 1, 1);
        put(bytes, 200, *status.p99UpperNanos);
    }
}
// Inbound transport and Authority/Journal physical tails are explicit
// here. Service collaborator counts are logical; they do not prove
// every outbound socket tail or another process has stopped.
bool drained(
    const arena::internal_rpc::Server::Stats& rpc,
    const LobbyService::Stats& service
) noexcept
{
    const auto& authority = service.authority;
    const auto& journal = authority.journal;
    return rpc.stopped && !rpc.peers && !rpc.active &&
           !rpc.pendingHandlers && !rpc.physicalPeers &&
           !rpc.physicalJobs && service.stopped && !service.active &&
           !service.authInflight && !service.storageInflight &&
           !service.roomInflight && !service.coordinatorPending &&
           authority.stopped && !authority.writeInFlight &&
           !authority.pending && !authority.roomPending &&
           journal.closed && journal.writerStopped &&
           !journal.pending && !journal.pendingBytes &&
           !journal.deliveryFailures && !journal.reclaimPending &&
           !journal.reclaimBytes &&
           (!service.archiveEnabled ||
            (service.archiver.stopped && !service.archiver.pending &&
             !service.archiver.pendingBytes &&
             service.archive.closed &&
             service.archive.writerStopped &&
             !service.archive.pending &&
             !service.archive.pendingBytes &&
             !service.archive.deliveryFailures));
}
// Integer ceil preserves the original schedule rather than retiming a
// row.
std::uint64_t before(std::int64_t first, std::int64_t time) noexcept
{
    if (time <= first)
        return 0;
    const auto difference = static_cast<std::uint64_t>(time - first);
    return difference / periodNanos + (difference % periodNanos != 0);
}
bool validReport(const NormalAckReport& report) noexcept
{
    const auto& status = report.status;
    if (!validStatus(status) || !status.enabled || !status.begun ||
        !status.finalized || !report.durableDrained ||
        !validIdentity(report.hot))
        return false;
    RoomIdentity previous{};
    for (const auto& row : report.rows)
    {
        if (!validIdentity(row.identity) ||
            row.identity <= previous || row.identity == report.hot)
            return false;
        previous = row.identity;
    }
    // Incomplete final reports remain useful diagnostics, without a
    // percentile.
    if (!status.p99UpperNanos)
        return true;
    if (!status.armed || !status.cohortComplete || status.missing ||
        status.seen != NormalAckManifest::expected ||
        status.warmRooms != 1000 || status.collectorErrors ||
        status.lifecycleErrors || status.observerFailures ||
        report.histogram.sampleCount != NormalAckManifest::expected ||
        report.histogram.p99UpperBoundNanos() != status.p99UpperNanos)
        return false;
    const auto warm = nanos(status.warmStart),
               start = nanos(status.start), end = nanos(status.end),
               tail = nanos(status.tailDeadline);
    if (warm < 0 || start < warm || end < start || tail < end ||
        static_cast<std::uint64_t>(start - warm) != warmNanos ||
        static_cast<std::uint64_t>(end - start) != measureNanos ||
        static_cast<std::uint64_t>(tail - end) != tailNanos)
        return false;
    for (std::size_t i = 0; i < report.rows.size(); ++i)
    {
        const auto& row = report.rows[i];
        const auto first = nanos(row.firstDue);
        if (first < 0 || first > start || !row.warm ||
            row.offset != i * 1200 ||
            row.low != before(first, start) + 1 ||
            row.high != before(first, end) || row.high < row.low ||
            row.high - row.low != 1199 || row.lastOrdinal < row.high)
            return false;
    }
    return std::ranges::all_of(
        report.bitmap,
        [](std::uint64_t word)
        { return word == std::numeric_limits<std::uint64_t>::max(); }
    );
}

class Fd final
{
public:
    explicit Fd(int fd = -1) noexcept
        : value(fd)
    {
    }
    ~Fd()
    {
        if (value >= 0)
            ::close(value);
    }
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    bool close() noexcept
    {
        const int fd = value;
        value = -1; // Linux close errors must never retry a possibly
                    // reused FD.
        return fd < 0 || ::close(fd) == 0;
    }
    int value;
};
std::expected<int, NormalAckArtifactError>
privateDirectory(std::string_view path) noexcept
{
    if (path.empty() || path.size() > 4096 || path.front() != '/' ||
        path.back() == '/')
        return std::unexpected(NormalAckArtifactError::Path);
    for (unsigned char c : path)
        if (c < 32 || c == 127)
            return std::unexpected(NormalAckArtifactError::Path);
    Fd current(::open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC));
    if (current.value < 0)
        return std::unexpected(NormalAckArtifactError::Open);
    for (std::size_t begin = 1; begin < path.size();)
    {
        auto end = path.find('/', begin);
        if (end == std::string_view::npos)
            end = path.size();
        const auto component = path.substr(begin, end - begin);
        if (component.empty() || component == "." ||
            component == ".." || component.size() > 255)
            return std::unexpected(NormalAckArtifactError::Path);
        std::array<char, 256> name{};
        std::copy(component.begin(), component.end(), name.begin());
        Fd next(::openat(
            current.value,
            name.data(),
            O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC
        ));
        if (next.value < 0)
            return std::unexpected(NormalAckArtifactError::Path);
        if (!current.close())
            return std::unexpected(NormalAckArtifactError::Close);
        current.value = next.value;
        next.value = -1;
        begin = end + 1;
    }
    struct stat info
    {
    };
    if (::fstat(current.value, &info) || !S_ISDIR(info.st_mode) ||
        info.st_uid != ::geteuid() || (info.st_mode & 07777) != 0700)
        return std::unexpected(NormalAckArtifactError::Path);
    const int result = current.value;
    current.value = -1;
    return result;
}
std::uint32_t crcByte(std::uint32_t crc, std::byte value) noexcept
{
    crc ^= std::to_integer<std::uint32_t>(value);
    for (unsigned bit = 0; bit < 8; ++bit)
        crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    return crc;
}
class Stream final
{
public:
    explicit Stream(int descriptor) noexcept
        : fd(descriptor)
    {
    }
    bool append(Bytes input, bool checksum = true) noexcept
    {
        for (auto byte : input)
        {
            if (checksum)
                crc = crcByte(crc, byte);
            buffer[used++] = byte;
            ++total;
            if (used == buffer.size() && !flush())
                return false;
        }
        return true;
    }
    bool word(std::uint64_t value) noexcept
    {
        std::array<std::byte, 8> encoded{};
        put(encoded, 0, value);
        return append(encoded);
    }
    bool flush() noexcept
    {
        std::size_t sent = 0;
        while (sent < used)
        {
            const auto count = ::write(
                fd,
                buffer.data() + sent,
                used - sent
            );
            if (count > 0)
                sent += static_cast<std::size_t>(count);
            else if (count < 0 && errno == EINTR && interrupts)
                --interrupts;
            else
                return false;
        }
        used = 0;
        return true;
    }
    bool sync() noexcept
    {
        while (::fsync(fd))
        {
            if (errno != EINTR || !interrupts)
                return false;
            --interrupts;
        }
        return true;
    }
    int fd;
    std::array<std::byte, normalAckWriterBufferBytes> buffer{};
    std::size_t used{0}, total{0}, interrupts{1024};
    std::uint32_t crc{0xffffffffU};
};
} // namespace

std::expected<NormalAckCommand, NormalAckCodecError>
decodeNormalAckHeader(
    Bytes payload, const NormalAckBinding& expected
) noexcept
{
    if (payload.size() < normalAckHeaderBytes ||
        payload.size() > 32 * 1024)
        return std::unexpected(NormalAckCodecError::Size);
    const auto command = static_cast<NormalAckCommand>(
        read(payload, 10, 1)
    );
    if (!validCommand(command) ||
        std::memcmp(payload.data(), "NACKCTL1", 8) ||
        read(payload, 8, 2) != 1 || read(payload, 11, 1) ||
        read(payload, 12, 4) || read(payload, 80, 4) != 1000 ||
        read(payload, 84, 4) != 1200 ||
        read(payload, 88, 8) != periodNanos)
        return std::unexpected(NormalAckCodecError::Header);
    if (payload.size() != (command == NormalAckCommand::Arm
                               ? normalAckManifestBytes
                               : normalAckHeaderBytes))
        return std::unexpected(NormalAckCodecError::Size);
    if (!validBinding(expected) ||
        !std::equal(
            expected.nonce.begin(),
            expected.nonce.end(),
            payload.begin() + 16
        ) ||
        !std::equal(
            expected.sourcePin.begin(),
            expected.sourcePin.end(),
            payload.begin() + 32
        ) ||
        read(payload, 64, 8) != expected.pid ||
        read(payload, 72, 8) != expected.birthTicks)
        return std::unexpected(NormalAckCodecError::Binding);
    return command;
}
std::expected<NormalAckManifest, NormalAckCodecError>
decodeNormalAckManifest(
    Bytes payload, const NormalAckBinding& expected
) noexcept
{
    auto command = decodeNormalAckHeader(payload, expected);
    if (!command)
        return std::unexpected(command.error());
    if (*command != NormalAckCommand::Arm)
        return std::unexpected(NormalAckCodecError::Header);
    NormalAckManifest result;
    RoomIdentity previous{};
    for (std::size_t index = 0; index < result.normal.size(); ++index)
    {
        auto& identity = result.normal[index];
        identity = {
            read(payload, 96 + index * 16, 8),
            read(payload, 104 + index * 16, 8)};
        if (!validIdentity(identity) || identity <= previous)
            return std::unexpected(NormalAckCodecError::Identity);
        previous = identity;
    }
    result.hot = {read(payload, 16096, 8), read(payload, 16104, 8)};
    if (!validIdentity(result.hot) ||
        std::ranges::binary_search(result.normal, result.hot))
        return std::unexpected(NormalAckCodecError::Identity);
    return result;
}
std::expected<
    std::array<std::byte, normalAckStatusBytes>,
    NormalAckCodecError>
encodeNormalAckStatus(
    const NormalAckStatus& status,
    const NormalAckBinding& binding,
    NormalAckCommand command
) noexcept
{
    if (!validBinding(binding))
        return std::unexpected(NormalAckCodecError::Binding);
    if (!validStatus(status) || !validCommand(command))
        return std::unexpected(NormalAckCodecError::Status);
    std::array<std::byte, normalAckStatusBytes> result{};
    header(result, binding, static_cast<std::uint8_t>(command));
    statusFields(result, status, false, false);
    return result;
}

std::expected<NormalAckArtifactReceipt, NormalAckArtifactError>
writeNormalAckArtifact(
    std::string_view directory,
    const NormalAckBinding& binding,
    const arena::internal_rpc::Server::Stats& rpc,
    const LobbyService::Stats& service,
    const std::shared_ptr<const NormalAckReport>& report
) noexcept
{
    if (!drained(rpc, service))
        return std::unexpected(NormalAckArtifactError::NotDrained);
    if (!validBinding(binding))
        return std::unexpected(NormalAckArtifactError::Binding);
    if (!report || !validReport(*report))
        return std::unexpected(NormalAckArtifactError::Report);
    auto directoryFd = privateDirectory(directory);
    if (!directoryFd)
        return std::unexpected(directoryFd.error());
    Fd dir(*directoryFd);
    NormalAckArtifactReceipt receipt;
    constexpr std::string_view prefix = "normal-ack-",
                               suffix = ".bin",
                               hex = "0123456789abcdef";
    std::copy(prefix.begin(), prefix.end(), receipt.filename.begin());
    for (std::size_t index = 0; index < binding.nonce.size(); ++index)
    {
        const auto value = std::to_integer<unsigned>(
            binding.nonce[index]
        );
        receipt.filename[prefix.size() + index * 2] = hex[value >> 4];
        receipt.filename[prefix.size() + index * 2 + 1] = hex
            [value & 15];
    }
    const auto stem = prefix.size() + binding.nonce.size() * 2;
    std::copy(
        suffix.begin(),
        suffix.end(),
        receipt.filename.begin() + stem
    );
    auto partial = receipt.filename;
    constexpr std::string_view partialSuffix = ".partial";
    std::copy(
        partialSuffix.begin(),
        partialSuffix.end(),
        partial.begin() + stem + suffix.size()
    );
    Fd file(::openat(
        dir.value,
        partial.data(),
        O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC,
        0600
    ));
    if (file.value < 0)
        return std::unexpected(NormalAckArtifactError::Open);
    struct stat info
    {
    };
    if (::fstat(file.value, &info) || !S_ISREG(info.st_mode) ||
        info.st_uid != ::geteuid() ||
        (info.st_mode & 07777) != 0600 || info.st_nlink != 1)
        return std::unexpected(NormalAckArtifactError::Open);
    Stream stream(file.value);
    const auto& value = *report;
    std::array<std::byte, artifactHeaderBytes> encoded{};
    header(encoded, binding, 0);
    magic(encoded, "NACKRPT1");
    statusFields(encoded, value.status, value.durableDrained, true);
    put(encoded, 208, value.hot.room);
    put(encoded, 216, value.hot.incarnation);
    put(encoded, 224, 1000, 4);
    put(encoded, 228, rowBytes, 4);
    put(encoded, 232, NormalAckManifest::bitmapWords, 4);
    put(encoded, 236, AckLatencyHistogram::bucketCount, 4);
    put(encoded, 240, normalAckArtifactBytes);
    put(encoded, 248, warmNanos);
    put(encoded, 256, measureNanos);
    put(encoded, 264, tailNanos);
    if (!stream.append(encoded))
        return std::unexpected(NormalAckArtifactError::Write);
    for (const auto& row : value.rows)
    {
        std::array<std::byte, rowBytes> bytes{};
        put(bytes, 0, row.identity.room);
        put(bytes, 8, row.identity.incarnation);
        put(bytes, 16, static_cast<std::uint64_t>(nanos(row.firstDue))
        );
        put(bytes, 24, row.lastOrdinal);
        put(bytes, 32, row.low);
        put(bytes, 40, row.high);
        put(bytes, 48, row.offset);
        put(bytes, 56, row.warm, 1);
        if (!stream.append(bytes))
            return std::unexpected(NormalAckArtifactError::Write);
    }
    for (auto word : value.bitmap)
        if (!stream.word(word))
            return std::unexpected(NormalAckArtifactError::Write);
    for (auto count : value.histogram.buckets)
        if (!stream.word(count))
            return std::unexpected(NormalAckArtifactError::Write);
    const auto& histogram = value.histogram;
    for (auto count :
         {histogram.totalAckCount,
          histogram.sampleCount,
          histogram.over10ms,
          histogram.overflow,
          histogram.totalLagNanos,
          histogram.missingDue,
          histogram.invalidLag,
          histogram.saturationMask})
        if (!stream.word(count))
            return std::unexpected(NormalAckArtifactError::Write);
    receipt.crc32 = stream.crc ^ 0xffffffffU;
    std::array<std::byte, footerBytes> footer{};
    magic(footer, "NACKEND1");
    put(footer, 8, normalAckArtifactBytes);
    put(footer, 16, receipt.crc32, 4);
    if (!stream.append(footer, false) || !stream.flush() ||
        stream.total != normalAckArtifactBytes)
        return std::unexpected(NormalAckArtifactError::Write);
    if (!stream.sync())
        return std::unexpected(NormalAckArtifactError::Sync);
    if (!file.close())
        return std::unexpected(NormalAckArtifactError::Close);
    if (::renameat2(
            dir.value,
            partial.data(),
            dir.value,
            receipt.filename.data(),
            RENAME_NOREPLACE
        ))
        return std::unexpected(NormalAckArtifactError::Publish);
    stream.fd = dir.value;
    if (!stream.sync())
        return std::unexpected(NormalAckArtifactError::Sync);
    if (!dir.close())
        return std::unexpected(NormalAckArtifactError::Close);
    receipt.bytes = stream.total;
    return receipt;
}
} // namespace service::lobby::app
