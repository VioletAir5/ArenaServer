/** @file
 * @brief Defines bounded values for one private HOT offer
 * observation.
 */
#pragma once
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <span>

#include "lobby/RoomDirectory.h"

namespace service::lobby
{
/** @brief Copies the frozen member0 identity without retaining a
 * snapshot. */
struct HotOfferIdentity
{
    RoomIdentity room{};
    std::uint64_t player{0}, externalConnection{0}, sessionEpoch{0},
        membershipEpoch{0};
    std::array<char, 128> gateway{};
    std::uint16_t gatewayLength{0};
};
/** @brief Keeps original helper classifications separate from earlier
 * loss. */
struct HotOfferCounts
{
    std::uint64_t offered{0}, uniqueOffered{0}, apiAccepted{0},
        apiRejected{0};
    std::uint64_t confirmedInWindow{0}, boundaryUnknown{0},
        outsideWindow{0}, binBoundaryUnknown{0};
    std::uint64_t walAdmitted{0}, ingressRejected{0},
        completionRejected{0}, outcomeUnknown{0}, unknown{0},
        unknownReceipts{0};
    std::uint64_t applied{0}, gap{0}, duplicate{0}, stale{0},
        conflict{0}, notMember{0}, invalid{0}, domainReject{0},
        workerOverload{0}, malformedReceipt{0};
    std::uint64_t callbacksPending{0}, peakPending{0},
        auditOverflow{0}, unresolved{0}, generatorMissed{6'000'000},
        maxOfferLatenessNanos{0};
    std::int64_t lastOfferedMono{0};
    std::array<std::uint64_t, 5> apiErrors{}, completionErrors{};
    std::array<std::uint64_t, 7> preAhFailures{};
};
/** @brief Reports scalar progress, never a live percentile or
 * deployment pass. */
struct HotOfferStatus
{
    bool enabled{false}, begun{false}, stopRequested{false},
        finalized{false};
    bool authorityWalClosed{false}, auditResolved{false},
        conservation{false}, originalHotGate{false};
    HotOfferCounts counts;
    std::chrono::steady_clock::time_point start{}, end{};
    /// Selected completion functor payload copies, not allocator
    /// blocks or all AH Jobs.
    std::uint64_t observerErrors{0}, physicalCaptures{0},
        peakPhysicalCaptures{0};
    std::uint64_t liveSlots{0}, awaitingReceipts{0}, peakSlots{0},
        peakAwaitingReceipts{0};
    std::uint64_t pollTurns{0}, receiptLookups{0}, unchangedSkips{0},
        recordChanges{0};
    std::uint64_t exceptionalApiCalls{0}, bracketSampleCount{0};
    std::array<std::uint64_t, 2> bracketSampleSeen{};
};
/** @brief Samples actual AH brackets for fixed original boundary
 * ordinals. Index0..63 meansseq1..64;index64..127
 * meansseq5999937..6000000.
 */
struct HotOfferBracket
{
    std::int64_t originalDueNanos{0}, beforeNanos{0}, afterNanos{0};
};
static_assert(sizeof(HotOfferBracket) == 24);
/** @brief Borrows final arrays owned by the aliasing shared report
 * handle. No array is copied. Authority/Journal closure and selected
 * callback capture destruction do not prove whole Auth/Storage or
 * six-process physical drain.
 */
struct HotOfferReport
{
    HotOfferStatus status;
    HotOfferIdentity identity;
    std::span<const std::uint8_t, 750'000> uniqueness;
    std::span<const std::uint32_t, 6000> offersPer10ms,
        apiAcceptedPer10ms;
    std::span<const HotOfferBracket, 128> bracketSamples;
};
} // namespace service::lobby
