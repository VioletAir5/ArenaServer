/** @file
 * @brief Keeps HOT wire fields explicit and streams the original
 * final arrays once.
 */
#include "HotOfferOperations.h"

#include <algorithm>
#include <chrono>
#include <cstring>
#include <limits>

#include "ObservationArtifactFile.h"
namespace service::lobby::app
{
namespace
{
using Bytes = std::span<const std::byte>;
using MutableBytes = std::span<std::byte>;
constexpr std::uint64_t measureNanos = 60'000'000'000;
constexpr std::size_t headerBytes = 1024, footerBytes = 32;
static_assert(
    hotOfferArtifactBytes ==
    headerBytes + 750'000 + 2 * 6000 * 4 + 128 * 24 + footerBytes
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
get(Bytes bytes, std::size_t offset, std::size_t width = 8) noexcept
{
    std::uint64_t value = 0;
    for (std::size_t i = 0; i < width; ++i)
        value = (value << 8) |
                std::to_integer<unsigned>(bytes[offset + i]);
    return value;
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
void magic(MutableBytes bytes, std::string_view text) noexcept
{
    std::memcpy(bytes.data(), text.data(), text.size());
}
bool nonzero(Bytes bytes) noexcept
{
    return std::ranges::any_of(
        bytes,
        [](std::byte value) { return value != std::byte{}; }
    );
}
bool validBinding(const NormalAckBinding& value) noexcept
{
    return nonzero(value.nonce) && nonzero(value.sourcePin) &&
           value.pid && value.birthTicks;
}
void header(
    MutableBytes bytes,
    const NormalAckBinding& binding,
    std::string_view text,
    unsigned opcode
) noexcept
{
    magic(bytes, text);
    put(bytes, 8, 1, 2);
    put(bytes, 10, opcode, 1);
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
    put(bytes, 80, 6'000'000, 4);
    put(bytes, 84, 100'000, 4);
    put(bytes, 88, 10'000);
}
std::int64_t nanos(std::chrono::steady_clock::time_point value
) noexcept
{
    return value.time_since_epoch().count();
}
bool validStatus(const HotOfferStatus& value) noexcept
{
    const auto start = nanos(value.start), end = nanos(value.end);
    if (!value.begun)
        return start == 0 && end == 0 && !value.finalized;
    return value.enabled && start > 0 && end >= start &&
           static_cast<std::uint64_t>(end - start) == measureNanos;
}
void statusFields(
    MutableBytes bytes, const HotOfferStatus& value
) noexcept
{
    const unsigned flags = unsigned(value.enabled) |
                           unsigned(value.begun) << 1 |
                           unsigned(value.stopRequested) << 2 |
                           unsigned(value.finalized) << 3 |
                           unsigned(value.authorityWalClosed) << 4 |
                           unsigned(value.auditResolved) << 5 |
                           unsigned(value.conservation) << 6 |
                           unsigned(value.originalHotGate) << 7;
    put(bytes, 96, flags, 4);
    put(bytes, 104, static_cast<std::uint64_t>(nanos(value.start)));
    put(bytes, 112, static_cast<std::uint64_t>(nanos(value.end)));
    const auto& c = value.counts;
    std::size_t offset = 120;
    for (const auto word :
         {c.offered,
          c.uniqueOffered,
          c.apiAccepted,
          c.apiRejected,
          c.confirmedInWindow,
          c.boundaryUnknown,
          c.outsideWindow,
          c.binBoundaryUnknown,
          c.walAdmitted,
          c.ingressRejected,
          c.completionRejected,
          c.outcomeUnknown,
          c.unknown,
          c.unknownReceipts,
          c.applied,
          c.gap,
          c.duplicate,
          c.stale,
          c.conflict,
          c.notMember,
          c.invalid,
          c.domainReject,
          c.workerOverload,
          c.malformedReceipt,
          c.callbacksPending,
          c.peakPending,
          c.auditOverflow,
          c.unresolved,
          c.generatorMissed,
          c.maxOfferLatenessNanos,
          static_cast<std::uint64_t>(c.lastOfferedMono)})
    {
        put(bytes, offset, word);
        offset += 8;
    }
    for (const auto word : c.apiErrors)
    {
        put(bytes, offset, word);
        offset += 8;
    }
    for (const auto word : c.completionErrors)
    {
        put(bytes, offset, word);
        offset += 8;
    }
    for (const auto word : c.preAhFailures)
    {
        put(bytes, offset, word);
        offset += 8;
    }
    for (const auto word :
         {value.observerErrors,
          value.physicalCaptures,
          value.peakPhysicalCaptures,
          value.liveSlots,
          value.awaitingReceipts,
          value.peakSlots,
          value.peakAwaitingReceipts,
          value.pollTurns,
          value.receiptLookups,
          value.unchangedSkips,
          value.recordChanges,
          value.exceptionalApiCalls,
          value.bracketSampleCount,
          value.bracketSampleSeen[0],
          value.bracketSampleSeen[1]})
    {
        put(bytes, offset, word);
        offset += 8;
    }
}
bool transportDrained(const arena::internal_rpc::Server::Stats& value
) noexcept
{
    return value.stopped && !value.peers && !value.active &&
           !value.pendingHandlers && !value.physicalPeers &&
           !value.physicalJobs;
}
bool serviceDrained(const LobbyService::Stats& s) noexcept
{
    const auto& a = s.authority;
    const auto& j = a.journal;
    return s.stopped && !s.active && !s.authInflight &&
           !s.storageInflight && !s.roomInflight &&
           !s.coordinatorPending && a.stopped && !a.writeInFlight &&
           !a.pending && !a.roomPending && j.closed &&
           j.writerStopped && !j.pending && !j.pendingBytes &&
           !j.deliveryFailures && !j.reclaimPending &&
           !j.reclaimBytes &&
           (!s.archiveEnabled ||
            (s.archiver.stopped && !s.archiver.pending &&
             !s.archiver.pendingBytes && s.archive.closed &&
             s.archive.writerStopped && !s.archive.pending &&
             !s.archive.pendingBytes && !s.archive.deliveryFailures));
}
bool validReport(const HotOfferReport& report) noexcept
{
    const auto& value = report.status;
    const auto& id = report.identity;
    return validStatus(value) && value.enabled && value.begun &&
           value.finalized && value.authorityWalClosed &&
           !value.physicalCaptures && id.room.room &&
           id.room.incarnation && id.player &&
           id.externalConnection && id.sessionEpoch &&
           id.membershipEpoch && id.gatewayLength &&
           id.gatewayLength <= id.gateway.size() &&
           report.uniqueness.data() && report.offersPer10ms.data() &&
           report.apiAcceptedPer10ms.data() &&
           report.bracketSamples.data();
}
} // namespace
std::expected<void, NormalAckCodecError> decodeHotOfferStatusRequest(
    Bytes bytes, const NormalAckBinding& binding
) noexcept
{
    if (bytes.size() != hotOfferRequestBytes)
        return std::unexpected(NormalAckCodecError::Size);
    if (std::memcmp(bytes.data(), "HOTOCTL1", 8) ||
        get(bytes, 8, 2) != 1 || get(bytes, 10, 1) != 1 ||
        std::ranges::any_of(
            bytes.subspan(11, 5),
            [](std::byte value) { return value != std::byte{}; }
        ) ||
        get(bytes, 80, 4) != 6'000'000 ||
        get(bytes, 84, 4) != 100'000 || get(bytes, 88) != 10'000)
        return std::unexpected(NormalAckCodecError::Header);
    if (!validBinding(binding) ||
        !std::equal(
            binding.nonce.begin(),
            binding.nonce.end(),
            bytes.begin() + 16
        ) ||
        !std::equal(
            binding.sourcePin.begin(),
            binding.sourcePin.end(),
            bytes.begin() + 32
        ) ||
        get(bytes, 64) != binding.pid ||
        get(bytes, 72) != binding.birthTicks)
        return std::unexpected(NormalAckCodecError::Binding);
    return {};
}
std::expected<
    std::array<std::byte, hotOfferStatusBytes>,
    NormalAckCodecError>
encodeHotOfferStatus(
    const HotOfferStatus& value, const NormalAckBinding& binding
) noexcept
{
    if (!validBinding(binding))
        return std::unexpected(NormalAckCodecError::Binding);
    if (!validStatus(value))
        return std::unexpected(NormalAckCodecError::Status);
    std::array<std::byte, hotOfferStatusBytes> bytes{};
    header(bytes, binding, "HOTOSTA1", 1);
    statusFields(bytes, value);
    return bytes;
}
std::expected<NormalAckArtifactReceipt, NormalAckArtifactError>
writeHotOfferArtifact(
    std::string_view directory,
    const NormalAckBinding& binding,
    const arena::internal_rpc::Server::Stats& business,
    const arena::internal_rpc::Server::Stats& operations,
    const LobbyService::Stats& service,
    const std::shared_ptr<const HotOfferReport>& report
) noexcept
{
    if (!transportDrained(business) ||
        !transportDrained(operations) || !serviceDrained(service))
        return std::unexpected(NormalAckArtifactError::NotDrained);
    if (!validBinding(binding))
        return std::unexpected(NormalAckArtifactError::Binding);
    if (!report || !validReport(*report))
        return std::unexpected(NormalAckArtifactError::Report);
    detail::ObservationArtifactFile stream;
    const auto opened = stream.open(
        directory,
        binding.nonce,
        detail::ObservationArtifactKind::HotOffer
    );
    if (!opened)
        return std::unexpected(opened.error());
    std::array<std::byte, headerBytes> bytes{};
    header(bytes, binding, "HOTOART1", 0);
    statusFields(bytes, report->status);
    const auto& id = report->identity;
    put(bytes, 640, id.room.room);
    put(bytes, 648, id.room.incarnation);
    put(bytes, 656, id.player);
    put(bytes, 664, id.externalConnection);
    put(bytes, 672, id.sessionEpoch);
    put(bytes, 680, id.membershipEpoch);
    put(bytes, 688, id.gatewayLength, 2);
    std::memcpy(
        bytes.data() + 696,
        id.gateway.data(),
        id.gatewayLength
    );
    put(bytes, 824, 750'000, 4);
    put(bytes, 828, 6000, 4);
    put(bytes, 832, 128, 4);
    put(bytes, 836, 24, 4);
    put(bytes, 840, headerBytes, 4);
    put(bytes, 844, footerBytes, 4);
    put(bytes, 848, hotOfferArtifactBytes);
    put(bytes, 856, measureNanos);
    put(bytes, 864, 30'000'000'000);
    put(bytes, 872, 2048, 4);
    put(bytes, 880, 48, 4);
    put(bytes, 884, 15, 4);
    put(bytes, 888, 1024);
    put(bytes, 896, 751024);
    put(bytes, 904, 775024);
    put(bytes, 912, 799024);
    put(bytes, 920, 802096);
    if (!stream.append(bytes) ||
        !stream.append(std::as_bytes(report->uniqueness)))
        return std::unexpected(NormalAckArtifactError::Write);
    for (const auto count : report->offersPer10ms)
        if (!stream.word32(count))
            return std::unexpected(NormalAckArtifactError::Write);
    for (const auto count : report->apiAcceptedPer10ms)
        if (!stream.word32(count))
            return std::unexpected(NormalAckArtifactError::Write);
    for (const auto& sample : report->bracketSamples)
        if (!stream.word(
                static_cast<std::uint64_t>(sample.originalDueNanos)
            ) ||
            !stream.word(static_cast<std::uint64_t>(sample.beforeNanos
            )) ||
            !stream.word(static_cast<std::uint64_t>(sample.afterNanos)
            ))
            return std::unexpected(NormalAckArtifactError::Write);
    std::array<std::byte, footerBytes> footer{};
    magic(footer, "HOTOEND1");
    put(footer, 8, hotOfferArtifactBytes);
    put(footer, 16, stream.checksum(), 4);
    if (!stream.append(footer, false))
        return std::unexpected(NormalAckArtifactError::Write);
    return stream.publish(hotOfferArtifactBytes);
}
} // namespace service::lobby::app
