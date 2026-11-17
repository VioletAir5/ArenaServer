/** @file
 * @brief Publishes private observation artifacts with one bounded
 * concrete writer.
 */
#pragma once
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <span>
#include <string_view>

#include "NormalAckOperations.h"
namespace service::lobby::app::detail
{
class ArtifactFd final
{
public:
    explicit ArtifactFd(int fd = -1) noexcept
        : value(fd)
    {
    }
    ~ArtifactFd()
    {
        if (value >= 0)
            ::close(value);
    }
    ArtifactFd(const ArtifactFd&) = delete;
    ArtifactFd& operator=(const ArtifactFd&) = delete;
    bool close() noexcept
    {
        const int fd = value;
        value = -1; // Linux close errors must never retry a possibly
                    // reused FD.
        return fd < 0 || ::close(fd) == 0;
    }
    int value;
};
inline std::expected<int, NormalAckArtifactError>
artifactDirectory(std::string_view path) noexcept
{
    if (path.empty() || path.size() > 4096 || path.front() != '/' ||
        path.back() == '/')
        return std::unexpected(NormalAckArtifactError::Path);
    for (unsigned char c : path)
        if (c < 32 || c == 127)
            return std::unexpected(NormalAckArtifactError::Path);
    ArtifactFd current(::open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    );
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
        ArtifactFd next(::openat(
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
inline std::uint32_t
artifactCrcByte(std::uint32_t crc, std::byte value) noexcept
{
    crc ^= std::to_integer<std::uint32_t>(value);
    for (unsigned bit = 0; bit < 8; ++bit)
        crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    return crc;
}
class ArtifactStream final
{
public:
    explicit ArtifactStream(int descriptor) noexcept
        : fd(descriptor)
    {
    }
    bool append(
        std::span<const std::byte> input, bool checksum = true
    ) noexcept
    {
        for (auto byte : input)
        {
            if (checksum)
                crc = artifactCrcByte(crc, byte);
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
        for (std::size_t i = 0; i < encoded.size(); ++i)
            encoded[i] = std::byte((value >> ((7 - i) * 8)) & 255);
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

enum class ObservationArtifactKind
{
    NormalAck,
    HotOffer
};
/** @brief Owns one no-replace publication and its single fixed 8KiB
 * buffer. */
class ObservationArtifactFile final
{
public:
    std::expected<void, NormalAckArtifactError> open(
        std::string_view directory,
        const std::array<std::byte, 16>& nonce,
        ObservationArtifactKind kind
    ) noexcept
    {
        if (attempted_)
            return std::unexpected(NormalAckArtifactError::Open);
        attempted_ = true;
        auto opened = artifactDirectory(directory);
        if (!opened)
            return std::unexpected(opened.error());
        directory_.value = *opened;
        const std::string_view
            prefix = kind == ObservationArtifactKind::NormalAck
                         ? "normal-ack-"
                         : "hot-offer-";
        constexpr std::string_view hex = "0123456789abcdef",
                                   suffix = ".bin",
                                   partialSuffix = ".partial";
        std::copy(
            prefix.begin(),
            prefix.end(),
            receipt_.filename.begin()
        );
        for (std::size_t i = 0; i < nonce.size(); ++i)
        {
            const auto value = std::to_integer<unsigned>(nonce[i]);
            receipt_
                .filename[prefix.size() + i * 2] = hex[value >> 4];
            receipt_.filename[prefix.size() + i * 2 + 1] = hex
                [value & 15];
        }
        const auto stem = prefix.size() + nonce.size() * 2;
        std::copy(
            suffix.begin(),
            suffix.end(),
            receipt_.filename.begin() + stem
        );
        partial_ = receipt_.filename;
        std::copy(
            partialSuffix.begin(),
            partialSuffix.end(),
            partial_.begin() + stem + suffix.size()
        );
        file_.value = ::openat(
            directory_.value,
            partial_.data(),
            O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC,
            0600
        );
        if (file_.value < 0)
            return std::unexpected(NormalAckArtifactError::Open);
        struct stat info
        {
        };
        if (::fstat(file_.value, &info) || !S_ISREG(info.st_mode) ||
            info.st_uid != ::geteuid() ||
            (info.st_mode & 07777) != 0600 || info.st_nlink != 1)
            return std::unexpected(NormalAckArtifactError::Open);
        stream_.fd = file_.value;
        return {};
    }
    bool append(
        std::span<const std::byte> bytes, bool checksum = true
    ) noexcept
    {
        return stream_.append(bytes, checksum);
    }
    bool word(std::uint64_t value) noexcept
    {
        return stream_.word(value);
    }
    bool word32(std::uint32_t value) noexcept
    {
        std::array<std::byte, 4> encoded{};
        for (std::size_t i = 0; i < encoded.size(); ++i)
            encoded[i] = std::byte((value >> ((3 - i) * 8)) & 255);
        return append(encoded);
    }
    std::uint32_t checksum() const noexcept
    {
        return stream_.crc ^ 0xffffffffU;
    }
    std::expected<NormalAckArtifactReceipt, NormalAckArtifactError>
    publish(std::size_t expectedBytes) noexcept
    {
        if (!stream_.flush() || stream_.total != expectedBytes)
            return std::unexpected(NormalAckArtifactError::Write);
        if (!stream_.sync())
            return std::unexpected(NormalAckArtifactError::Sync);
        if (!file_.close())
            return std::unexpected(NormalAckArtifactError::Close);
        if (::renameat2(
                directory_.value,
                partial_.data(),
                directory_.value,
                receipt_.filename.data(),
                RENAME_NOREPLACE
            ))
            return std::unexpected(NormalAckArtifactError::Publish);
        stream_.fd = directory_.value;
        if (!stream_.sync())
            return std::unexpected(NormalAckArtifactError::Sync);
        if (!directory_.close())
            return std::unexpected(NormalAckArtifactError::Close);
        receipt_.bytes = stream_.total;
        receipt_.crc32 = checksum();
        return receipt_;
    }

private:
    ArtifactFd directory_, file_;
    ArtifactStream stream_{-1};
    NormalAckArtifactReceipt receipt_;
    std::array<char, 64> partial_{};
    bool attempted_{false};
};
static_assert(sizeof(ObservationArtifactFile) <= 9 * 1024);
} // namespace service::lobby::app::detail
