/** @file
 * @brief Encodes private HOT scalar progress and a separate borrowed
 * final artifact.
 */
#pragma once
#include <array>
#include <cstddef>
#include <expected>
#include <memory>
#include <span>
#include <string_view>

#include "NormalAckOperations.h"
#include "lobby/HotOfferControl.h"
namespace service::lobby::app
{
inline constexpr std::size_t hotOfferRequestBytes = 96;
inline constexpr std::size_t hotOfferStatusBytes = 640;
inline constexpr std::size_t hotOfferArtifactBytes = 802'128;
/** @brief Checks one exact HOT status request; no ARM or clock is
 * accepted. */
std::expected<void, NormalAckCodecError>
decodeHotOfferStatusRequest(std::span<const std::byte>, const NormalAckBinding&) noexcept;
/** @brief Encodes every scalar classification with no percentile or
 * public verdict. */
std::expected<
    std::array<std::byte, hotOfferStatusBytes>,
    NormalAckCodecError>
encodeHotOfferStatus(const HotOfferStatus&, const NormalAckBinding&) noexcept;
/** @brief Streams the separate HOT artifact after actual inbound and
 * Authority/WAL drain.
 *
 * The immutable alias owns its bitmap, bins and boundary samples.
 * This writer borrows those spans and uses the same fixed8KiB
 * concrete publisher as NORMAL. Incomplete final diagnostics are
 * allowed, including unresolved receipts; a successful file
 * publication does not mean the original HOT gate passed.
 * Auth/Storage inflight counts are logical, not proof of all outbound
 * socket tails. No aggregate observer heap/RSS/leak claim follows
 * from this post-drain stack buffer.
 */
std::expected<NormalAckArtifactReceipt, NormalAckArtifactError> writeHotOfferArtifact(std::string_view directory, const NormalAckBinding&, const arena::internal_rpc::Server::Stats& business, const arena::internal_rpc::Server::Stats& operations, const LobbyService::Stats&, const std::shared_ptr<const HotOfferReport>&) noexcept;
} // namespace service::lobby::app
