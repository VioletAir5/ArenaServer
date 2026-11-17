/** @file
 * @brief Encodes the private fixed NORMAL ACK control and final
 * artifact formats.
 */
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <memory>
#include <span>
#include <string_view>

#include "lobby/LobbyService.h"
#include "lobby/NormalAckControl.h"
#include "rpc/Server.h"

namespace service::lobby::app
{
/** @brief Identifies one process lifetime and source-bound
 * observation run. */
struct NormalAckBinding
{
    /// Nonzero private run nonce, independent of the operations
    /// credential.
    std::array<std::byte, 16> nonce{};
    /// Exact source pin supplied by the external driver.
    std::array<std::byte, 32> sourcePin{};
    /// Process ID and Linux process birth ticks, never a reusable PID
    /// alone.
    std::uint64_t pid{0}, birthTicks{0};
    bool operator==(const NormalAckBinding&) const = default;
};

enum class NormalAckCommand : std::uint8_t
{
    Arm = 1,
    Status = 2,
    Stop = 3
};

enum class NormalAckCodecError
{
    Size,
    Header,
    Binding,
    Identity,
    Status
};

enum class NormalAckArtifactError
{
    NotDrained,
    Report,
    Binding,
    Path,
    Open,
    Write,
    Sync,
    Close,
    Publish
};

inline constexpr std::size_t normalAckHeaderBytes = 96;
inline constexpr std::size_t normalAckManifestBytes = 16'112;
inline constexpr std::size_t normalAckStatusBytes = 208;
inline constexpr std::size_t normalAckArtifactBytes = 215'536;
inline constexpr std::size_t normalAckWriterBufferBytes = 8192;

/** @brief Validates exact length, binding and the fixed original
 * cohort limits.
 * @param[in] payload Opaque operations payload; no parsing allocation
 * occurs.
 * @param[in] expected Exact run and process binding owned by the
 * application.
 */
std::expected<NormalAckCommand, NormalAckCodecError>
decodeNormalAckHeader(
    std::span<const std::byte> payload,
    const NormalAckBinding& expected
) noexcept;

/** @brief Decodes the complete sorted NORMAL cohort and distinct HOT
 * identity.
 * @param[in] payload Exactly one fixed ARM message, including its
 * header.
 * @param[in] expected Exact application binding; authentication is
 * external.
 */
std::expected<NormalAckManifest, NormalAckCodecError>
decodeNormalAckManifest(
    std::span<const std::byte> payload,
    const NormalAckBinding& expected
) noexcept;

/** @brief Encodes scalar progress; a live reply always has an absent
 * P99.
 * @param[in] status Owner-published scalar progress, without retained
 * rows.
 * @param[in] binding Exact run and process binding.
 * @param[in] command Operation whose response is being encoded.
 */
std::expected<
    std::array<std::byte, normalAckStatusBytes>,
    NormalAckCodecError>
encodeNormalAckStatus(
    const NormalAckStatus& status,
    const NormalAckBinding& binding,
    NormalAckCommand command
) noexcept;

/** @brief Names a successfully synced, no-replace private artifact.
 */
struct NormalAckArtifactReceipt
{
    /// Basename only; the caller retains the separately validated
    /// directory.
    std::array<char, 64> filename{};
    /// Exact encoded byte count and CRC32 of all bytes before the
    /// footer.
    std::uint64_t bytes{0};
    std::uint32_t crc32{0};
};

/** @brief Streams the final alias after inbound RPC and Authority/WAL
 * drain.
 *
 * Service collaborator counts below are logical; this API does not
 * prove all outbound physical tails or six-service shutdown. This
 * synchronous post-drain function borrows the immutable report; it
 * never copies its bitmap or rows. It uses one fixed 8KiB buffer and
 * no parsing or output heap. The directory must be absolute, owned by
 * the effective user, mode 0700, and contain no symlink path
 * components. Files are created 0600 with O_EXCL and published with
 * RENAME_NOREPLACE. A failure may leave a private partial file, or a
 * final file after a directory-sync error; only a successful receipt
 * certifies this writer's publication sequence.
 * @param[in] directory Existing private output directory.
 * @param[in] binding Run/process/source binding embedded in the
 * artifact.
 * @param[in] rpc Actual final transport stats, including physical
 * tails.
 * @param[in] service Actual final Service, Authority and Journal
 * stats.
 * @param[in] report Aliasing owner reference returned by
 * finalNormalAckReport().
 */
std::expected<NormalAckArtifactReceipt, NormalAckArtifactError>
writeNormalAckArtifact(
    std::string_view directory,
    const NormalAckBinding& binding,
    const arena::internal_rpc::Server::Stats& rpc,
    const LobbyService::Stats& service,
    const std::shared_ptr<const NormalAckReport>& report
) noexcept;
} // namespace service::lobby::app
