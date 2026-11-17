#include "../../services/lobby/src/HotOfferAudit.h"

#include <array>
#include <cstdint>
#include <limits>
#include <string>
#include <type_traits>

#include <gtest/gtest.h>

namespace
{
using Audit = service::lobby::detail::HotOfferAudit;
using Identity = Audit::Identity;
using ApiError = Audit::ApiError;
using Receipt = Audit::Receipt;
using Room = service::lobby::RoomIdentity;
constexpr std::int64_t start = 1'000'000'000;
constexpr Room room{71, 8};
Identity identity()
{
    return *Identity::make(
        room,
        101,
        201,
        301,
        401,
        "0123456789abcdef0123456789abcdef"
    );
}
Audit::Token prepare(Audit& audit, std::uint64_t sequence)
{
    return audit
        .prepare(identity(), sequence, sequence % 2 ? 1 : -1, 0);
}
std::int64_t due(std::uint64_t sequence)
{
    return start + static_cast<std::int64_t>(sequence - 1) * 10'000;
}
void rejected(
    Audit& audit,
    std::uint64_t sequence,
    ApiError error = ApiError::Capacity
)
{
    const auto token = prepare(audit, sequence);
    audit.finishOffer(token, due(sequence), due(sequence), error);
}
void wal(
    Audit& audit, Audit::Token token, std::uint64_t operation = 913
)
{
    audit.completeIngress(
        token,
        {Audit::Completion::WalAdmitted,
         ApiError::InvalidState,
         room,
         operation}
    );
}
void receipt(
    Audit& audit,
    Audit::Token token,
    Receipt result = Receipt::Applied,
    std::uint64_t operation = 913
)
{
    audit.observeReceipt(token, room, operation, result);
}
void applied(Audit& audit, std::uint64_t sequence)
{
    const auto token = prepare(audit, sequence);
    audit.finishOffer(token, due(sequence), due(sequence));
    wal(audit, token);
    receipt(audit, token);
}
template <class T>
concept HasP99 = requires(const T& value)
{
    value.p99UpperNanos;
};
} // namespace

TEST(HotOfferAudit, ProductionDimensionsAndInlineOwnershipAreFixed)
{
    static_assert(Audit::offers == 6'000'000);
    static_assert(Audit::rate == 100'000);
    static_assert(Audit::periodNanos == 10'000);
    static_assert(Audit::bins == 6000);
    static_assert(Audit::slots == 2048);
    static_assert(Audit::bitmapBytes == 750'000);
    static_assert(sizeof(Audit) < 1024 * 1024);
    static_assert(!std::is_copy_constructible_v<Audit>);
    static_assert(!std::is_move_constructible_v<Audit>);
    constexpr auto bytes = Audit::storage();
    static_assert(bytes.uniqueness == 750'000);
    static_assert(
        bytes.offerBins == 24'000 && bytes.acceptedBins == 24'000
    );
    static_assert(bytes.allSlots == 2048 * bytes.oneSlot);
    static_assert(
        bytes.awaitingIndices == 2048 * sizeof(std::size_t)
    );
    static_assert(bytes.total == sizeof(Audit));
    static_assert(
        bytes.total >= bytes.identity + bytes.counts +
                           bytes.uniqueness + bytes.allSlots +
                           bytes.awaitingIndices + bytes.offerBins +
                           bytes.acceptedBins
    );
    Audit audit;
    EXPECT_EQ(audit.counts().offered, 0u);
    EXPECT_EQ(audit.counts().generatorMissed, 6'000'000u);
    EXPECT_FALSE(audit.exportFinal());
}
TEST(HotOfferAudit, ExactAuthenticatedMemberZeroTupleIsRequired)
{
    const auto original = identity();
    std::array<Identity, 8> changed;
    changed.fill(original);
    ++changed[0].room.room;
    ++changed[1].room.incarnation;
    ++changed[2].player;
    ++changed[3].externalConnection;
    ++changed[4].sessionEpoch;
    ++changed[5].membershipEpoch;
    changed[6].gateway[31] = 'x';
    changed[7].member = 1;
    for (const auto& wrong : changed)
    {
        Audit audit;
        ASSERT_TRUE(audit.begin(original, start));
        const auto token = audit.prepare(wrong, 1, 1, 0);
        EXPECT_NE(audit.errors() & Audit::InvalidIdentity, 0u);
        // Audit failure does not prevent recording a real business
        // call.
        audit.finishOffer(token, start, start, ApiError::Capacity);
        EXPECT_EQ(audit.counts().offered, 1u);
        EXPECT_EQ(audit.counts().apiRejected, 1u);
    }
}
TEST(HotOfferAudit, GatewayIdentityIsCopiedAndBoundedWithoutDigest)
{
    std::string gateway(128, 'g');
    auto frozen = Identity::make(room, 1, 2, 3, 4, gateway);
    ASSERT_TRUE(frozen);
    gateway[0] = 'x';
    EXPECT_EQ(frozen->gateway[0], 'g');
    EXPECT_EQ(frozen->gatewayLength, 128u);
    EXPECT_FALSE(
        Identity::make(room, 1, 2, 3, 4, std::string(129, 'g'))
    );
    EXPECT_FALSE(Identity::make(room, 1, 2, 3, 4, ""));
    EXPECT_FALSE(Identity::make({0, 8}, 1, 2, 3, 4, "gateway"));
    EXPECT_FALSE(Identity::make(room, 0, 2, 3, 4, "gateway"));
}
TEST(HotOfferAudit, BeginCannotReplaceIdentityOrRetimeOriginalWindow)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    EXPECT_FALSE(audit.begin(identity(), start + 1));
    audit.producerDone();
    EXPECT_FALSE(audit.finalize(true));
    const auto view = audit.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_EQ(view->startNanos, start);
    EXPECT_EQ(view->endNanos, start + 60'000'000'000);
    EXPECT_NE(view->errors & Audit::Lifecycle, 0u);
}
TEST(HotOfferAudit, WindowOverflowAndNegativeTimeFailWithoutRetime)
{
    const std::array<std::int64_t, 2> invalid{
        -1,
        std::numeric_limits<std::int64_t>::max() - 60'000'000'000 +
            1};
    for (const auto value : invalid)
    {
        Audit audit;
        EXPECT_FALSE(audit.begin(identity(), value));
        EXPECT_FALSE(audit.begin(identity(), start));
        EXPECT_NE(audit.errors() & Audit::InvalidBracket, 0u);
    }
    Audit edge;
    EXPECT_TRUE(edge.begin(
        identity(),
        std::numeric_limits<std::int64_t>::max() - 60'000'000'000
    ));
}
TEST(HotOfferAudit, PreAhLossAndAbandonedPreparationNeverBecomeOffers)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    audit.preAhFailure(Audit::PreAhFailure::Rpc);
    const auto token = prepare(audit, 1);
    EXPECT_EQ(audit.counts().callbacksPending, 1u);
    audit.abandonBeforeCall(token);
    audit.exception();
    audit.producerDone();
    EXPECT_FALSE(audit.finalize(true));
    EXPECT_EQ(audit.counts().offered, 0u);
    EXPECT_EQ(audit.counts().uniqueOffered, 0u);
    EXPECT_EQ(audit.counts().callbacksPending, 0u);
    EXPECT_EQ(audit.liveSlots(), 0u);
    EXPECT_EQ(audit.counts().preAhFailures[4], 1u);
    EXPECT_EQ(audit.counts().unknown, 1u);
    EXPECT_NE(audit.errors() & Audit::PreparationException, 0u);
}
TEST(HotOfferAudit, SequenceRangeAndOriginalParityAreChecked)
{
    const std::array<std::array<std::int64_t, 3>, 5> bad{
        {{0, -1, 0},
         {6'000'001, 1, 0},
         {1, -1, 0},
         {2, 1, 0},
         {1, 1, 1}}};
    for (const auto& input : bad)
    {
        Audit audit;
        ASSERT_TRUE(audit.begin(identity(), start));
        auto token = audit.prepare(
            identity(),
            input[0],
            input[1],
            input[2]
        );
        audit.finishOffer(token, start, start, ApiError::Capacity);
        EXPECT_NE(audit.errors() & Audit::InvalidInput, 0u);
        EXPECT_EQ(audit.counts().offered, 1u);
    }
}
TEST(
    HotOfferAudit,
    OutOfOrderUniqueActualCallsAreNotMistakenForDuplicates
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    rejected(audit, 6'000'000);
    rejected(audit, 1);
    rejected(audit, 8);
    rejected(audit, 9);
    EXPECT_EQ(audit.counts().uniqueOffered, 4u);
    EXPECT_EQ(audit.errors(), 0u);
    EXPECT_TRUE(audit.conservation());
    audit.producerDone();
    ASSERT_TRUE(audit.finalize(true));
    const auto view = audit.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_EQ(view->uniqueness.front(), 0x81u);
    EXPECT_EQ(view->uniqueness[1], 0x01u);
    EXPECT_EQ(view->uniqueness.back(), 0x80u);
    EXPECT_FALSE(view->originalHotGate);
}
TEST(
    HotOfferAudit, DuplicateActualSequenceCannotReplaceAMissingOrdinal
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    rejected(audit, 1);
    rejected(audit, 1);
    EXPECT_EQ(audit.counts().offered, 2u);
    EXPECT_EQ(audit.counts().uniqueOffered, 1u);
    EXPECT_NE(audit.errors() & Audit::DuplicateOffer, 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    BracketClassifiesExclusiveEndAndCrossBinCallsExactly
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    auto call = [&](std::uint64_t seq,
                    std::int64_t before,
                    std::int64_t after)
    {
        audit.finishOffer(
            prepare(audit, seq),
            before,
            after,
            ApiError::Capacity
        );
    };
    call(1, start, start);
    call(2, start + 9'999'999, start + 10'000'000);
    call(3, start + 59'999'999'999, start + 59'999'999'999);
    call(4, start + 59'999'999'999, start + 60'000'000'000);
    call(5, start + 60'000'000'000, start + 60'000'000'000);
    EXPECT_EQ(audit.counts().confirmedInWindow, 3u);
    EXPECT_EQ(audit.counts().binBoundaryUnknown, 1u);
    EXPECT_EQ(audit.counts().boundaryUnknown, 1u);
    EXPECT_EQ(audit.counts().outsideWindow, 1u);
    EXPECT_TRUE(audit.conservation());
    audit.producerDone();
    ASSERT_TRUE(audit.finalize(true));
    const auto view = audit.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_EQ(view->offersPer10ms[0], 1u);
    EXPECT_EQ(view->offersPer10ms[1], 0u);
    EXPECT_EQ(view->offersPer10ms[5999], 1u);
}
TEST(
    HotOfferAudit,
    EarlyDueAndReversedBracketAreStickyIntegrityFailures
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    audit.finishOffer(
        prepare(audit, 2),
        start,
        start,
        ApiError::Capacity
    );
    audit.finishOffer(
        prepare(audit, 3),
        start + 30'000,
        start + 29'999,
        ApiError::Capacity
    );
    EXPECT_NE(audit.errors() & Audit::InvalidBracket, 0u);
    EXPECT_EQ(audit.counts().offered, 2u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    LatenessUsesOriginalOrdinalRatherThanPreviousActualCall
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    audit.finishOffer(
        prepare(audit, 3),
        start + 70'000,
        start + 70'000,
        ApiError::Capacity
    );
    audit.finishOffer(
        prepare(audit, 1),
        start + 80'000,
        start + 80'000,
        ApiError::Capacity
    );
    EXPECT_EQ(audit.counts().maxOfferLatenessNanos, 80'000u);
    EXPECT_EQ(audit.counts().lastOfferedMono, start + 80'000);
}
TEST(
    HotOfferAudit,
    SynchronousErrorsUseAllFiveActualAuthorityEnumBuckets
)
{
    const std::array errors{
        ApiError::Cancelled,
        ApiError::Capacity,
        ApiError::Unavailable,
        ApiError::OutcomeUnknown,
        ApiError::InvalidState};
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    for (std::size_t i = 0; i < errors.size(); ++i)
        rejected(audit, i + 1, errors[i]);
    EXPECT_EQ(audit.counts().apiRejected, 5u);
    for (const auto value : audit.counts().apiErrors)
        EXPECT_EQ(value, 1u);
    EXPECT_EQ(audit.counts().unknown, 0u);
    EXPECT_EQ(audit.counts().callbacksPending, 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    CallbackCanPrecedeApiReturnAndReceiptStillPinsTheSlot
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    wal(audit, token, 9001);
    EXPECT_EQ(audit.counts().offered, 0u);
    EXPECT_EQ(audit.counts().walAdmitted, 1u);
    EXPECT_EQ(audit.counts().callbacksPending, 0u);
    EXPECT_EQ(audit.liveSlots(), 1u);
    audit.finishOffer(token, start, start);
    EXPECT_EQ(audit.liveSlots(), 1u);
    auto pending = audit.awaiting(0);
    ASSERT_TRUE(pending);
    EXPECT_EQ(pending->operationSequence, 9001u);
    EXPECT_NE(pending->operationSequence, token.sequence);
    receipt(audit, token, Receipt::Pending, 9001);
    EXPECT_EQ(audit.awaitingCount(), 1u);
    receipt(audit, token, Receipt::Applied, 9001);
    EXPECT_EQ(audit.liveSlots(), 0u);
    EXPECT_EQ(audit.awaitingCount(), 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    ReceiptCanFinishBeforeApiReturnWithoutPrematureSlotReuse
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    wal(audit, token);
    receipt(audit, token);
    EXPECT_EQ(audit.liveSlots(), 1u);
    EXPECT_EQ(audit.counts().applied, 1u);
    audit.finishOffer(token, start, start);
    EXPECT_EQ(audit.liveSlots(), 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit, AsyncErrorsSeparateOutcomeUnknownFromKnownRejection
)
{
    const std::array errors{
        ApiError::Cancelled,
        ApiError::Capacity,
        ApiError::Unavailable,
        ApiError::OutcomeUnknown,
        ApiError::InvalidState};
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    for (std::size_t i = 0; i < errors.size(); ++i)
    {
        auto token = prepare(audit, i + 1);
        audit.finishOffer(token, due(i + 1), due(i + 1));
        audit.completeIngress(
            token,
            {Audit::Completion::Failed, errors[i], {}, 0}
        );
    }
    EXPECT_EQ(audit.counts().completionRejected, 4u);
    EXPECT_EQ(audit.counts().outcomeUnknown, 1u);
    EXPECT_EQ(audit.counts().unknown, 1u);
    for (const auto count : audit.counts().completionErrors)
        EXPECT_EQ(count, 1u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    IngressRejectionIsNotWalAdmissionOrTerminalDomainRejection
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    audit.finishOffer(token, start, start);
    audit.completeIngress(
        token,
        {Audit::Completion::IngressRejected}
    );
    EXPECT_EQ(audit.counts().ingressRejected, 1u);
    EXPECT_EQ(audit.counts().walAdmitted, 0u);
    EXPECT_EQ(audit.counts().domainReject, 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(HotOfferAudit, AllOriginalReceiptCategoriesConserveWalAdmissions)
{
    const std::array results{
        Receipt::Applied,
        Receipt::Gap,
        Receipt::Duplicate,
        Receipt::Stale,
        Receipt::Conflict,
        Receipt::NotMember,
        Receipt::Invalid,
        Receipt::DomainReject,
        Receipt::WorkerOverload,
        Receipt::Malformed,
        Receipt::Missing};
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    for (std::size_t i = 0; i < results.size(); ++i)
    {
        auto token = prepare(audit, i + 1);
        audit.finishOffer(token, due(i + 1), due(i + 1));
        wal(audit, token);
        receipt(audit, token, results[i]);
    }
    const auto& c = audit.counts();
    EXPECT_EQ(c.applied, 1u);
    EXPECT_EQ(c.gap, 1u);
    EXPECT_EQ(c.duplicate, 1u);
    EXPECT_EQ(c.stale, 1u);
    EXPECT_EQ(c.conflict, 1u);
    EXPECT_EQ(c.notMember, 1u);
    EXPECT_EQ(c.invalid, 1u);
    EXPECT_EQ(c.domainReject, 1u);
    EXPECT_EQ(c.workerOverload, 1u);
    EXPECT_EQ(c.malformedReceipt, 1u);
    EXPECT_EQ(c.unknownReceipts, 1u);
    EXPECT_EQ(c.unknown, 1u);
    EXPECT_EQ(c.walAdmitted, 11u);
    EXPECT_EQ(c.unresolved, 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(HotOfferAudit, InvalidWalRoomOrCursorCannotCreateAwaitingReceipt)
{
    const std::array<Audit::IngressResult, 2> invalid{
        {{Audit::Completion::WalAdmitted,
          ApiError::InvalidState,
          {71, 9},
          913},
         {Audit::Completion::WalAdmitted,
          ApiError::InvalidState,
          room,
          0}}};
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    for (std::size_t i = 0; i < invalid.size(); ++i)
    {
        auto token = prepare(audit, i + 1);
        audit.finishOffer(token, due(i + 1), due(i + 1));
        audit.completeIngress(token, invalid[i]);
    }
    EXPECT_EQ(audit.counts().walAdmitted, 2u);
    EXPECT_EQ(audit.counts().unknownReceipts, 2u);
    EXPECT_EQ(audit.awaitingCount(), 0u);
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    ReceiptWrongRoomOrCursorCannotReleaseAnotherLiveOffer
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    audit.finishOffer(token, start, start);
    wal(audit, token, 8000);
    audit.observeReceipt(token, {71, 9}, 8000, Receipt::Applied);
    audit.observeReceipt(token, room, 1, Receipt::Applied);
    EXPECT_EQ(audit.counts().applied, 0u);
    EXPECT_EQ(audit.awaitingCount(), 1u);
    receipt(audit, token, Receipt::Applied, 8000);
    EXPECT_EQ(audit.counts().applied, 1u);
    EXPECT_NE(audit.errors() & Audit::CallbackProtocol, 0u);
}
TEST(
    HotOfferAudit, AwaitingSwapRemovalPreservesOtherCanonicalSelectors
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    std::array<Audit::Token, 3> tokens;
    for (std::size_t i = 0; i < tokens.size(); ++i)
    {
        tokens[i] = prepare(audit, i + 1);
        audit.finishOffer(tokens[i], due(i + 1), due(i + 1));
        wal(audit, tokens[i], 9000 + i);
    }
    receipt(audit, tokens[1], Receipt::Applied, 9001);
    const auto moved = audit.awaiting(1);
    ASSERT_TRUE(moved);
    EXPECT_EQ(moved->token.sequence, 3u);
    EXPECT_EQ(moved->operationSequence, 9002u);
    receipt(audit, tokens[2], Receipt::Applied, 9002);
    receipt(audit, tokens[0], Receipt::Applied, 9000);
    EXPECT_FALSE(audit.awaiting(0));
    EXPECT_TRUE(audit.conservation());
}
TEST(
    HotOfferAudit,
    StaleGenerationAndDuplicateCallbackCannotConsumeNewTail
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto old = prepare(audit, 1);
    audit.finishOffer(old, start, start, ApiError::Capacity);
    for (std::uint64_t sequence = 2; sequence <= 2048; ++sequence)
        rejected(audit, sequence);
    const auto current = prepare(audit, 2049);
    ASSERT_EQ(current.index, old.index);
    ASSERT_GT(current.generation, old.generation);
    audit.finishOffer(current, due(2049), due(2049));
    wal(audit, old);
    EXPECT_EQ(audit.counts().callbacksPending, 1u);
    EXPECT_EQ(audit.counts().walAdmitted, 0u);
    wal(audit, current);
    wal(audit, current);
    EXPECT_EQ(audit.counts().callbacksPending, 0u);
    EXPECT_EQ(audit.counts().walAdmitted, 1u);
    EXPECT_EQ(audit.awaitingCount(), 1u);
    receipt(audit, current);
    EXPECT_EQ(audit.counts().applied, 1u);
    EXPECT_NE(audit.errors() & Audit::TokenMismatch, 0u);
    EXPECT_NE(audit.errors() & Audit::CallbackProtocol, 0u);
}
TEST(
    HotOfferAudit,
    Original2048SlotsHaveNoHiddenQueueOrEarlyLogicalReuse
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    for (std::uint64_t sequence = 1; sequence <= 2048; ++sequence)
    {
        const auto token = prepare(audit, sequence);
        ASSERT_LT(token.index, 2048u);
        audit.finishOffer(token, due(sequence), due(sequence));
    }
    const auto overflow = prepare(audit, 2049);
    EXPECT_EQ(overflow.index, 2048u);
    EXPECT_EQ(audit.liveSlots(), 2048u);
    EXPECT_EQ(audit.counts().auditOverflow, 1u);
    EXPECT_EQ(audit.counts().peakPending, 2049u);
    audit.finishOffer(
        overflow,
        due(2049),
        due(2049),
        ApiError::Capacity
    );
    EXPECT_EQ(audit.counts().offered, 2049u);
    EXPECT_NE(audit.errors() & Audit::CapacityLost, 0u);
    audit.producerDone();
    EXPECT_FALSE(audit.finalize(true));
    EXPECT_FALSE(audit.originalHotGate());
    ASSERT_TRUE(audit.exportFinal());
    EXPECT_FALSE(audit.exportFinal()->physicalDrainProven);
}
TEST(
    HotOfferAudit, StopRetainsSelectedPhysicalCallbackAndReceiptTails
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    audit.stop();
    audit.finishOffer(token, start, start);
    audit.producerDone();
    EXPECT_EQ(audit.counts().callbacksPending, 1u);
    EXPECT_FALSE(audit.conservation());
    wal(audit, token);
    EXPECT_EQ(audit.liveSlots(), 1u);
    receipt(audit, token);
    EXPECT_TRUE(audit.conservation());
    EXPECT_TRUE(audit.finalize(true));
    EXPECT_FALSE(audit.originalHotGate());
}
TEST(
    HotOfferAudit, FalseOrEarlyPhysicalCloseCannotBeUpgradedOrReopened
)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    const auto token = prepare(audit, 1);
    audit.finishOffer(token, start, start);
    audit.producerDone();
    EXPECT_FALSE(audit.finalize(false));
    EXPECT_FALSE(audit.finalize(true));
    wal(audit, token);
    EXPECT_EQ(audit.counts().callbacksPending, 1u);
    EXPECT_EQ(audit.counts().walAdmitted, 0u);
    EXPECT_FALSE(audit.begin(identity(), start));
    EXPECT_NE(audit.errors() & Audit::UnprovenDrain, 0u);
    EXPECT_NE(audit.errors() & Audit::RepeatedClose, 0u);
}
TEST(HotOfferAudit, InvalidEnumNeverIndexesPastFixedErrorStorage)
{
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    rejected(audit, 1, static_cast<ApiError>(99));
    auto token = prepare(audit, 2);
    audit.finishOffer(token, due(2), due(2));
    audit.completeIngress(
        token,
        {Audit::Completion::Failed, static_cast<ApiError>(99)}
    );
    EXPECT_NE(audit.errors() & Audit::InvalidError, 0u);
    EXPECT_FALSE(audit.conservation());
}
TEST(
    HotOfferAudit,
    FullOriginalBitmapAndGateAllowKnownRejectionsWithoutInventedP99
)
{
    static_assert(!HasP99<Audit::ExportView>);
    static_assert(!HasP99<Audit::Counts>);
    Audit audit;
    ASSERT_TRUE(audit.begin(identity(), start));
    // Arithmetic/component evidence only: these value events do not
    // claim real AH calls, WAL durability, six processes, offer rate
    // or NORMAL SLO.
    applied(audit, 1);
    for (std::uint64_t sequence = 2; sequence <= 6'000'000;
         ++sequence)
    {
        if (sequence == 2 || sequence == 3)
        {
            const auto token = prepare(audit, sequence);
            audit.finishOffer(token, due(sequence), due(sequence));
            if (sequence == 2)
                audit.completeIngress(
                    token,
                    {Audit::Completion::Failed, ApiError::Cancelled}
                );
            else
                audit.completeIngress(
                    token,
                    {Audit::Completion::IngressRejected}
                );
        }
        else if (sequence == 1000)
            audit.finishOffer(
                prepare(audit, sequence),
                start + 9'999'999,
                start + 10'000'000,
                ApiError::Capacity
            );
        else
            rejected(audit, sequence);
    }
    audit.producerDone();
    ASSERT_TRUE(audit.finalize(true));
    ASSERT_TRUE(audit.originalHotGate());
    const auto view = audit.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_TRUE(view->conservation);
    EXPECT_EQ(view->counts->offered, 6'000'000u);
    EXPECT_EQ(view->counts->uniqueOffered, 6'000'000u);
    EXPECT_EQ(view->counts->apiAccepted, 3u);
    EXPECT_EQ(view->counts->apiRejected, 5'999'997u);
    EXPECT_EQ(view->counts->ingressRejected, 1u);
    EXPECT_EQ(view->counts->completionRejected, 1u);
    EXPECT_EQ(view->counts->binBoundaryUnknown, 1u);
    EXPECT_EQ(view->counts->generatorMissed, 0u);
    EXPECT_EQ(view->counts->applied, 1u);
    for (const auto byte : view->uniqueness)
        if (byte != 0xff)
            FAIL() << "A scheduled AH offer identity is missing";
    EXPECT_EQ(view->offersPer10ms.front(), 999u);
    for (std::size_t bin = 1; bin < 6000; ++bin)
        EXPECT_EQ(view->offersPer10ms[bin], 1000u);
    EXPECT_EQ(view->apiAcceptedPer10ms.front(), 3u);
    EXPECT_EQ(view->apiAcceptedPer10ms.back(), 0u);
}
