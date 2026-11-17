/** @file
 * @brief Audits the original six-million-offer HOT run in fixed
 * storage.
 */
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>
#include <string_view>

#include "lobby/LobbyAuthority.h"

namespace service::lobby::detail
{
/** @brief Keeps actual AH-call evidence on one serialized owner.
 *
 * Source: immutable managed-hot-entry.cpp SHA83206851:
 * storage181-237, member0/identity935-981, schedule1012-1025,
 * callback/bracket1052-1194, receipt835-919, final HOT
 * gates1710-1723. NORMAL final durable ACK P99 remains separate; this
 * value cannot produce a percentile or public pass.
 *
 * Reserve with prepare(), then construct the guarded callback and
 * deadline before bracketing the real AH invocation. Construction
 * failure abandons that token without an offer; finishOffer() follows
 * only a real API call. Pre-AH failures never call finishOffer().
 * Audit errors never authorize suppression/retry of business
 * admission. All methods and real callbacks share one owner. This
 * nonmovable value outlives callbacks and borrowed exports. No
 * executor, clock access, heap, locks or I/O is owned.
 */
class HotOfferAudit final
{
public:
    using ApiError = LobbyAuthority::Error;
    static constexpr std::uint64_t offers = 6'000'000, rate = 100'000;
    static constexpr std::int64_t periodNanos = 10'000;
    static constexpr std::int64_t windowNanos = 60'000'000'000;
    static constexpr std::int64_t binNanos = 10'000'000;
    static constexpr std::size_t bins = 6000, slots = 2048;
    static constexpr std::size_t bitmapBytes = 750'000;

    /** @brief Freezes the actual authenticated tuple, not its digest.
     */
    struct Identity
    {
        RoomIdentity room{};
        std::uint64_t player{0}, externalConnection{0},
            sessionEpoch{0}, membershipEpoch{0};
        std::array<char, 128> gateway{};
        std::uint16_t gatewayLength{0};
        std::uint8_t member{0};

        static std::optional<Identity> make(
            RoomIdentity room,
            std::uint64_t player,
            std::uint64_t externalConnection,
            std::uint64_t sessionEpoch,
            std::uint64_t membershipEpoch,
            std::string_view gateway
        ) noexcept
        {
            if (gateway.empty() || gateway.size() > 128)
                return std::nullopt;
            Identity result;
            result.room = room;
            result.player = player;
            result.externalConnection = externalConnection;
            result.sessionEpoch = sessionEpoch;
            result.membershipEpoch = membershipEpoch;
            result.gatewayLength = static_cast<std::uint16_t>(
                gateway.size()
            );
            for (std::size_t i = 0; i < gateway.size(); ++i)
                result.gateway[i] = gateway[i];
            return result.valid() ? std::optional<Identity>(result)
                                  : std::nullopt;
        }
        bool valid() const noexcept
        {
            return room.room && room.incarnation && player &&
                   externalConnection && sessionEpoch &&
                   membershipEpoch && gatewayLength &&
                   gatewayLength <= gateway.size() && !member;
        }
        bool operator==(const Identity& other) const noexcept
        {
            return valid() && other.valid() && room == other.room &&
                   player == other.player &&
                   externalConnection == other.externalConnection &&
                   sessionEpoch == other.sessionEpoch &&
                   membershipEpoch == other.membershipEpoch &&
                   gatewayLength == other.gatewayLength &&
                   member == other.member &&
                   std::string_view(gateway.data(), gatewayLength) ==
                       std::string_view(
                           other.gateway.data(),
                           other.gatewayLength
                       );
        }
    };
    /** @brief Prevents a physical tail from mutating a reused slot.
     */
    struct Token
    {
        std::uint64_t generation{0}, sequence{0};
        std::size_t index{slots};
    };
    enum class Completion
    {
        WalAdmitted,
        IngressRejected,
        Failed
    };
    /** @brief Receives only values from the genuine ingress WAL
     * callback. */
    struct IngressResult
    {
        Completion completion{Completion::Failed};
        ApiError error{ApiError::InvalidState};
        RoomIdentity room{};
        std::uint64_t operationSequence{0};
    };
    enum class Receipt
    {
        Pending,
        Missing,
        Applied,
        Gap,
        Duplicate,
        Stale,
        Conflict,
        NotMember,
        Invalid,
        DomainReject,
        WorkerOverload,
        Malformed
    };
    enum class PreAhFailure : std::size_t
    {
        Policy,
        Auth,
        Readiness,
        Pending,
        Rpc,
        Transport,
        Producer,
        Count
    };
    enum Error : std::uint64_t
    {
        Lifecycle = 1,
        InvalidIdentity = 2,
        InvalidInput = 4,
        DuplicateOffer = 8,
        CounterOverflow = 16,
        TokenMismatch = 32,
        CallbackProtocol = 64,
        InvalidBracket = 128,
        UnprovenDrain = 256,
        CapacityLost = 512,
        RepeatedClose = 1024,
        InvalidError = 2048,
        PreAhLost = 4096,
        PreparationException = 8192
    };
    struct Counts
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
            auditOverflow{0}, unresolved{0}, generatorMissed{offers},
            maxOfferLatenessNanos{0};
        std::int64_t lastOfferedMono{0};
        std::array<std::uint64_t, 5> apiErrors{}, completionErrors{};
        std::array<
            std::uint64_t,
            static_cast<std::size_t>(PreAhFailure::Count)>
            preAhFailures{};
    };
    struct Awaiting
    {
        Token token;
        RoomIdentity room;
        std::uint64_t operationSequence;
    };
    struct ExportView
    {
        const Identity* identity;
        const Counts* counts;
        std::span<const std::uint8_t, bitmapBytes> uniqueness;
        std::span<const std::uint32_t, bins> offersPer10ms,
            apiAcceptedPer10ms;
        std::int64_t startNanos, endNanos;
        std::uint64_t errors;
        bool physicalDrainProven, conservation, originalHotGate;
    };

    /** @brief Reports actual compiler sizeof values, not a
     * whole-service budget. */
    struct Storage
    {
        std::size_t identity, counts, uniqueness, oneSlot, allSlots,
            awaitingIndices, offerBins, acceptedBins, total;
    };
    static constexpr Storage storage() noexcept;

    HotOfferAudit() = default;
    HotOfferAudit(const HotOfferAudit&) = delete;
    HotOfferAudit& operator=(const HotOfferAudit&) = delete;
    HotOfferAudit(HotOfferAudit&&) = delete;
    HotOfferAudit& operator=(HotOfferAudit&&) = delete;

    /** @brief Freezes original T0 once without consulting or changing
     * a clock. */
    bool
    begin(const Identity& identity, std::int64_t startNanos) noexcept
    {
        if (begun_ || stopped_ || closed_)
        {
            fail(Lifecycle);
            return false;
        }
        begun_ = true;
        if (!identity.valid())
            fail(InvalidIdentity);
        if (startNanos < 0 ||
            startNanos > std::numeric_limits<std::int64_t>::max() -
                             windowNanos)
            fail(InvalidBracket);
        if (errors_)
            return false;
        identity_ = identity;
        start_ = startNanos;
        end_ = start_ + windowNanos;
        return true;
    }
    /** @brief Reserves only audit correlation, never an actual AH
     * offer. A full array yields an untracked token and sticky
     * failure. Business admission still proceeds; untracked tails can
     * never prove a valid run.
     */
    Token prepare(
        const Identity& identity,
        std::uint64_t sequence,
        std::int32_t dx,
        std::int32_t dy
    ) noexcept
    {
        Token token{0, sequence, slots};
        if (!open())
            return token;
        if (!(identity == identity_))
            fail(InvalidIdentity);
        if (!sequence || sequence > offers ||
            dx != (sequence % 2 ? 1 : -1) || dy)
            fail(InvalidInput);
        add(counts_.callbacksPending);
        if (counts_.callbacksPending > counts_.peakPending)
            counts_.peakPending = counts_.callbacksPending;
        for (std::size_t checked = 0; checked < slots; ++checked)
        {
            const auto index = cursor_;
            cursor_ = (cursor_ + 1) % slots;
            auto& slot = slots_[index];
            if (slot.live)
                continue;
            if (slot.generation ==
                std::numeric_limits<std::uint64_t>::max())
            {
                fail(CounterOverflow);
                continue;
            }
            ++slot.generation;
            slot.sequence = sequence;
            slot.operationSequence = 0;
            slot.live = true;
            slot.apiKnown = slot.callbackDone = slot.awaiting = false;
            ++liveSlots_;
            return {slot.generation, sequence, index};
        }
        add(counts_.auditOverflow);
        fail(CapacityLost);
        return token;
    }
    /** @brief Releases callback preparation when no actual call
     * occurred. */
    void abandonBeforeCall(Token token) noexcept
    {
        if (!active())
            return;
        auto* slot = find(token);
        if (!slot || slot->apiKnown || slot->callbackDone)
        {
            fail(CallbackProtocol);
            return;
        }
        subtract(counts_.callbacksPending);
        release(*slot);
    }
    /** @brief Records a real invocation, bracket and synchronous API
     * result. nullopt means accepted. A physical callback may arrive
     * before return.
     */
    void finishOffer(
        Token token,
        std::int64_t before,
        std::int64_t after,
        std::optional<ApiError> rejection = {}
    ) noexcept
    {
        if (!active())
            return;
        add(counts_.offered);
        unique(token.sequence);
        const auto bin = bracket(token.sequence, before, after);
        if (rejection)
        {
            add(counts_.apiRejected);
            error(counts_.apiErrors, *rejection);
        }
        else
        {
            add(counts_.apiAccepted);
            if (bin < bins)
                add(acceptedBins_[bin]);
        }
        auto* slot = find(token);
        if (!slot)
            return;
        if (slot->apiKnown)
        {
            fail(CallbackProtocol);
            return;
        }
        slot->apiKnown = true;
        if (rejection)
        {
            if (slot->callbackDone)
                fail(CallbackProtocol);
            else
                subtract(counts_.callbacksPending);
            if (slot->awaiting)
                removeAwaiting(*slot);
            release(*slot);
        }
        else if (slot->callbackDone && !slot->awaiting)
            release(*slot);
    }
    /** @brief Binds the canonical cursor only at actual ingress WAL
     * ACK. */
    void
    completeIngress(Token token, const IngressResult& result) noexcept
    {
        if (!active())
            return;
        auto* slot = find(token);
        if (!slot || slot->callbackDone)
        {
            fail(CallbackProtocol);
            return;
        }
        slot->callbackDone = true;
        subtract(counts_.callbacksPending);
        switch (result.completion)
        {
        case Completion::WalAdmitted:
            add(counts_.walAdmitted);
            if (result.room != identity_.room ||
                !result.operationSequence)
            {
                add(counts_.unknown);
                add(counts_.unknownReceipts);
                break;
            }
            slot->operationSequence = result.operationSequence;
            slot->awaiting = true;
            slot->awaitPosition = awaitingCount_;
            awaiting_[awaitingCount_++] = token.index;
            counts_.unresolved = awaitingCount_;
            return;
        case Completion::IngressRejected:
            add(counts_.ingressRejected);
            break;
        case Completion::Failed:
            error(counts_.completionErrors, result.error);
            if (result.error == ApiError::OutcomeUnknown)
            {
                add(counts_.outcomeUnknown);
                add(counts_.unknown);
            }
            else
                add(counts_.completionRejected);
            break;
        default:
            fail(InvalidError);
            add(counts_.unknown);
            break;
        }
        if (slot->apiKnown)
            release(*slot);
    }
    /** @brief Classifies genuine receipt values without parsing or
     * I/O. */
    void observeReceipt(
        Token token,
        RoomIdentity room,
        std::uint64_t operationSequence,
        Receipt result
    ) noexcept
    {
        if (!active())
            return;
        auto* slot = find(token);
        if (!slot || !slot->awaiting || room != identity_.room ||
            operationSequence != slot->operationSequence)
        {
            fail(CallbackProtocol);
            return;
        }
        switch (result)
        {
        case Receipt::Pending:
            return;
        case Receipt::Missing:
            add(counts_.unknown);
            add(counts_.unknownReceipts);
            break;
        case Receipt::Applied:
            add(counts_.applied);
            break;
        case Receipt::Gap:
            add(counts_.gap);
            break;
        case Receipt::Duplicate:
            add(counts_.duplicate);
            break;
        case Receipt::Stale:
            add(counts_.stale);
            break;
        case Receipt::Conflict:
            add(counts_.conflict);
            break;
        case Receipt::NotMember:
            add(counts_.notMember);
            break;
        case Receipt::Invalid:
            add(counts_.invalid);
            break;
        case Receipt::DomainReject:
            add(counts_.domainReject);
            break;
        case Receipt::WorkerOverload:
            add(counts_.workerOverload);
            break;
        case Receipt::Malformed:
            add(counts_.malformedReceipt);
            break;
        default:
            fail(InvalidError);
            add(counts_.malformedReceipt);
            break;
        }
        removeAwaiting(*slot);
        if (slot->apiKnown)
            release(*slot);
    }
    std::optional<Awaiting> awaiting(std::size_t position
    ) const noexcept
    {
        if (position >= awaitingCount_)
            return std::nullopt;
        const auto index = awaiting_[position];
        const auto& slot = slots_[index];
        return Awaiting{
            {slot.generation, slot.sequence, index},
            identity_.room,
            slot.operationSequence};
    }
    /** @brief Separates earlier public loss from actual AH offers. */
    void preAhFailure(PreAhFailure category) noexcept
    {
        if (!active())
            return;
        const auto index = static_cast<std::size_t>(category);
        if (index >= counts_.preAhFailures.size())
            fail(InvalidError);
        else
            add(counts_.preAhFailures[index]);
        fail(PreAhLost);
    }
    void exception() noexcept
    {
        fail(PreparationException);
        add(counts_.unknown);
    }
    void stop() noexcept
    {
        stopped_ = true;
    }
    void producerDone() noexcept
    {
        if (!active() || producerDone_)
        {
            fail(Lifecycle);
            return;
        }
        producerDone_ = true;
        counts_.generatorMissed = counts_.offered <= offers
                                      ? offers - counts_.offered
                                      : 0;
    }
    /** @brief Closes once after join and externally proven physical
     * drain. An early/false close stays invalid; logical cancellation
     * is no proof.
     */
    bool finalize(bool physicalDrainProven) noexcept
    {
        if (closed_)
        {
            fail(RepeatedClose);
            return false;
        }
        stopped_ = closed_ = true;
        physicalDrainProven_ = physicalDrainProven &&
                               !counts_.callbacksPending &&
                               !liveSlots_ && !awaitingCount_;
        if (!begun_ || !producerDone_)
            fail(Lifecycle);
        if (!physicalDrainProven_)
            fail(UnprovenDrain);
        return !errors_;
    }
    const Counts& counts() const noexcept
    {
        return counts_;
    }
    std::uint64_t errors() const noexcept
    {
        return errors_;
    }
    std::size_t liveSlots() const noexcept
    {
        return liveSlots_;
    }
    std::size_t awaitingCount() const noexcept
    {
        return awaitingCount_;
    }
    /** @brief Verifies exact bracket, callback and terminal
     * conservation. */
    bool conservation() const noexcept
    {
        std::uint64_t offerBins = 0, acceptedBins = 0;
        for (std::size_t i = 0; i < bins; ++i)
        {
            offerBins += offerBins_[i];
            acceptedBins += acceptedBins_[i];
            if (acceptedBins_[i] > offerBins_[i])
                return false;
        }
        const auto terminals = counts_.applied + counts_.gap +
                               counts_.duplicate + counts_.stale +
                               counts_.conflict + counts_.notMember +
                               counts_.invalid +
                               counts_.domainReject +
                               counts_.workerOverload +
                               counts_.malformedReceipt;
        std::uint64_t apiErrors = 0, completionErrors = 0;
        for (std::size_t i = 0; i < 5; ++i)
        {
            apiErrors += counts_.apiErrors[i];
            completionErrors += counts_.completionErrors[i];
        }
        return !(errors_ & CounterOverflow) &&
               counts_.offered ==
                   counts_.apiAccepted + counts_.apiRejected &&
               counts_.apiRejected == apiErrors &&
               counts_.apiAccepted == counts_.walAdmitted +
                                          counts_.ingressRejected +
                                          counts_.completionRejected +
                                          counts_.outcomeUnknown &&
               completionErrors == counts_.completionRejected +
                                       counts_.outcomeUnknown &&
               counts_.walAdmitted == terminals +
                                          counts_.unknownReceipts +
                                          counts_.unresolved &&
               counts_.offered == counts_.confirmedInWindow +
                                      counts_.boundaryUnknown +
                                      counts_.outsideWindow &&
               counts_.confirmedInWindow ==
                   offerBins + counts_.binBoundaryUnknown &&
               acceptedBins <= counts_.apiAccepted;
    }
    bool originalHotGate() const noexcept
    {
        return closed_ && physicalDrainProven_ && !errors_ &&
               producerDone_ && counts_.offered == offers &&
               counts_.uniqueOffered == offers &&
               !counts_.generatorMissed &&
               counts_.confirmedInWindow == offers &&
               !counts_.boundaryUnknown && !counts_.outsideWindow &&
               !counts_.callbacksPending && counts_.walAdmitted &&
               counts_.applied && !counts_.unknown &&
               !counts_.unresolved && !counts_.auditOverflow &&
               !counts_.gap && !counts_.duplicate && !counts_.stale &&
               !counts_.conflict && !counts_.notMember &&
               !counts_.invalid && !counts_.domainReject &&
               !counts_.workerOverload && !counts_.malformedReceipt &&
               !liveSlots_ && conservation();
    }
    std::optional<ExportView> exportFinal() const noexcept
    {
        if (!closed_)
            return std::nullopt;
        return ExportView{
            &identity_,
            &counts_,
            bitmap_,
            offerBins_,
            acceptedBins_,
            start_,
            end_,
            errors_,
            physicalDrainProven_,
            conservation(),
            originalHotGate()};
    }

private:
    struct Slot
    {
        std::uint64_t generation{0}, sequence{0},
            operationSequence{0};
        std::size_t awaitPosition{0};
        bool live{false}, apiKnown{false}, callbackDone{false},
            awaiting{false};
    };
    bool open() noexcept
    {
        if (!active())
            return false;
        if (stopped_ || producerDone_)
        {
            fail(Lifecycle);
            return false;
        }
        return true;
    }
    bool active() noexcept
    {
        if (!begun_ || closed_)
        {
            fail(Lifecycle);
            return false;
        }
        return true;
    }
    void fail(Error error) noexcept
    {
        errors_ |= error;
    }
    template <class Integer> void add(Integer& value) noexcept
    {
        if (value == std::numeric_limits<Integer>::max())
            fail(CounterOverflow);
        else
            ++value;
    }
    void subtract(std::uint64_t& value) noexcept
    {
        if (!value)
            fail(CallbackProtocol);
        else
            --value;
    }
    void error(
        std::array<std::uint64_t, 5>& errors, ApiError value
    ) noexcept
    {
        const auto index = static_cast<std::size_t>(value);
        if (index >= errors.size())
            fail(InvalidError);
        else
            add(errors[index]);
    }
    Slot* find(Token token) noexcept
    {
        if (token.index >= slots)
        {
            fail(TokenMismatch);
            add(counts_.unknown);
            return nullptr;
        }
        auto& slot = slots_[token.index];
        if (!slot.live || slot.generation != token.generation ||
            slot.sequence != token.sequence)
        {
            fail(TokenMismatch);
            add(counts_.unknown);
            return nullptr;
        }
        return &slot;
    }
    void release(Slot& slot) noexcept
    {
        slot.live = false;
        --liveSlots_;
    }
    void removeAwaiting(Slot& slot) noexcept
    {
        const auto moved = awaiting_[--awaitingCount_];
        awaiting_[slot.awaitPosition] = moved;
        slots_[moved].awaitPosition = slot.awaitPosition;
        slot.awaiting = false;
        counts_.unresolved = awaitingCount_;
    }
    void unique(std::uint64_t sequence) noexcept
    {
        if (!sequence || sequence > offers)
        {
            fail(InvalidInput);
            return;
        }
        const auto bit = sequence - 1;
        auto& byte = bitmap_[bit / 8];
        const auto mask = static_cast<std::uint8_t>(1u << (bit % 8));
        if (byte & mask)
            fail(DuplicateOffer);
        else
        {
            byte |= mask;
            add(counts_.uniqueOffered);
        }
    }
    std::size_t bracket(
        std::uint64_t sequence,
        std::int64_t before,
        std::int64_t after
    ) noexcept
    {
        if (before < 0 || after < before)
        {
            fail(InvalidBracket);
            add(counts_.outsideWindow);
            return bins;
        }
        std::size_t bin = bins;
        if (before >= start_ && after < end_)
        {
            add(counts_.confirmedInWindow);
            const auto lower = (before - start_) / binNanos;
            const auto upper = (after - start_) / binNanos;
            if (lower == upper)
            {
                bin = static_cast<std::size_t>(lower);
                add(offerBins_[bin]);
            }
            else
                add(counts_.binBoundaryUnknown);
        }
        else if (before < end_ && after >= end_)
            add(counts_.boundaryUnknown);
        else
            add(counts_.outsideWindow);
        if (sequence && sequence <= offers)
        {
            const auto due = start_ +
                             static_cast<std::int64_t>(sequence - 1) *
                                 periodNanos;
            if (before < due)
                fail(InvalidBracket);
            else if (const auto late = static_cast<std::uint64_t>(
                         before - due
                     );
                     late > counts_.maxOfferLatenessNanos)
                counts_.maxOfferLatenessNanos = late;
        }
        counts_.lastOfferedMono = before;
        return bin;
    }

    Identity identity_{};
    Counts counts_{};
    std::array<std::uint8_t, bitmapBytes> bitmap_{};
    std::array<Slot, slots> slots_{};
    std::array<std::size_t, slots> awaiting_{};
    std::array<std::uint32_t, bins> offerBins_{}, acceptedBins_{};
    std::size_t cursor_{0}, liveSlots_{0}, awaitingCount_{0};
    std::int64_t start_{0}, end_{0};
    std::uint64_t errors_{0};
    bool begun_{false}, stopped_{false}, closed_{false},
        producerDone_{false}, physicalDrainProven_{false};
};
inline constexpr HotOfferAudit::Storage
HotOfferAudit::storage() noexcept
{
    return {
        sizeof(Identity),
        sizeof(Counts),
        sizeof(bitmap_),
        sizeof(Slot),
        sizeof(slots_),
        sizeof(awaiting_),
        sizeof(offerBins_),
        sizeof(acceptedBins_),
        sizeof(HotOfferAudit)};
}
static_assert(
    HotOfferAudit::bitmapBytes * 8 == HotOfferAudit::offers
);
static_assert(
    sizeof(std::array<std::uint8_t, HotOfferAudit::bitmapBytes>) ==
    750'000
);
// This bound covers this value only, not combined
// NORMAL/app/framework storage.
static_assert(sizeof(HotOfferAudit) < 1024 * 1024);
} // namespace service::lobby::detail
