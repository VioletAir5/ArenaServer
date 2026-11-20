/** @file
 * @brief Owns one fixed original-due NORMAL ACK observation lifetime.
 */
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>

#include "DueCohortCollector.h"

namespace service::lobby::detail
{
/** @brief Keeps all cohort storage inline, without an executor or
 * allocation.
 *
 * The caller serializes every method with the Authority owner. Its
 * real onAutoAck callback supplies observations; synthetic events do
 * not prove durable I/O. The instance and this nonmovable value must
 * outlive callbacks and every exported view. finalize() trusts only
 * the caller's actual physical drain proof, never a logical
 * cancellation or a complete bitmap alone.
 */
template <
    std::size_t RoomCount = 1000,
    std::size_t OrdinalsPerRoom = 1200>
class FixedNormalAckObserver final
{
public:
    using Cohort = DueCohortCollector<RoomCount, OrdinalsPerRoom>;
    using Authority = typename Cohort::Authority;
    using Identity = typename Cohort::Identity;
    using Time = typename Cohort::Time;
    using Observation = typename Cohort::Observation;
    using Histogram = typename Cohort::Histogram;
    static constexpr auto expected = Cohort::expected;
    static constexpr auto bitmapWords = Cohort::bitmapWords;
    static constexpr std::uint64_t warmNanos = 10'000'000'000ULL;
    static constexpr std::uint64_t tailNanos = 30'000'000'000ULL;

    enum Error : std::uint64_t
    {
        RepeatedBegin = 1,
        InvalidSequence = 2,
        WindowOverflow = 4,
        TailExceeded = 8,
        CallbackAfterDrain = 16,
        ChangedFinalization = 32,
        WarmupExpired = 64
    };
    /** @brief Returns only bounded scalar progress, not a live
     * percentile. */
    struct Status
    {
        bool begun{false}, armed{false}, stopRequested{false},
            finalized{false};
        bool cohortComplete{false};
        std::size_t expectedCount{expected}, seen{0},
            missing{expected}, warmRooms{0};
        std::uint64_t collectorErrors{0}, lifecycleErrors{0},
            observerFailures{0};
        Time warmStart{}, start{}, end{}, tailDeadline{};
        /// Present only after complete, valid, physically drained
        /// finalization.
        std::optional<std::uint64_t> p99UpperNanos;
    };
    /** @brief Borrows fixed final storage; never retains an Authority
     * snapshot. */
    struct ExportView
    {
        Status status;
        std::span<const std::uint64_t, bitmapWords> bitmap;
        std::span<const typename Cohort::RowSnapshot> rows;
        const Histogram* histogram;
    };

    FixedNormalAckObserver() = default;
    FixedNormalAckObserver(const FixedNormalAckObserver&) = delete;
    FixedNormalAckObserver&
    operator=(const FixedNormalAckObserver&) = delete;
    FixedNormalAckObserver(FixedNormalAckObserver&&) = delete;
    FixedNormalAckObserver&
    operator=(FixedNormalAckObserver&&) = delete;

    /** @brief Binds once without changing any production clock or
     * schedule.
     * @param[in] instance Exact live Authority address, used only as
     * identity.
     * @param[in] normal Fixed unique NORMAL identities, never reduced
     * later.
     * @param[in] hot Sole explicitly excluded HOT lifetime.
     */
    bool begin(
        const Authority* instance,
        std::array<Identity, RoomCount> normal,
        Identity hot
    ) noexcept
    {
        if (begun_)
        {
            fail(RepeatedBegin);
            return false;
        }
        begun_ = true;
        if (stopRequested_)
        {
            fail(InvalidSequence);
            return false;
        }
        warmStart_ = Cohort::Clock::now();
        const auto start = shifted(warmStart_, warmNanos);
        const auto end = start ? shifted(
                                     *start,
                                     OrdinalsPerRoom *
                                         Cohort::periodNanos
                                 )
                               : std::nullopt;
        const auto tail = end ? shifted(*end, tailNanos)
                              : std::nullopt;
        if (!start || !end || !tail)
        {
            fail(WindowOverflow);
            return false;
        }
        start_ = *start;
        end_ = *end;
        tailDeadline_ = *tail;
        hot_ = hot;
        cohort_.emplace(
            instance,
            normal,
            std::span<std::uint64_t>(bits_),
            histogram_,
            warmStart_,
            hot
        );
        return !cohort_->errors();
    }
    /** @brief Arms exactly once using only the original frozen
     * window. */
    bool arm() noexcept
    {
        if (!cohort_ || armAttempted_ || finalized_ ||
            stopRequested_ || errors_)
        {
            fail(InvalidSequence);
            return false;
        }
        armAttempted_ = true;
        armed_ = cohort_->arm(start_, end_);
        return armed_;
    }
    /** @brief Records an actual final canonical ACK directly, without
     * allocation.
     * @param[in] source Exact original Authority identity.
     * @param[in] event Borrowed production event; no reference
     * escapes.
     */
    void observe(
        const Authority* source, const Observation& event
    ) noexcept
    {
        if (!begun_)
            return;
        if (finalized_)
        {
            fail(CallbackAfterDrain);
            return;
        }
        if (!cohort_)
        {
            fail(InvalidSequence);
            return;
        }
        if (event.room != hot_ && event.due >= start_ &&
            event.due < end_ && event.acknowledged > tailDeadline_)
            fail(TailExceeded);
        cohort_->observe(source, event);
    }
    /** @brief Checks original deadlines from an owner timer, never
     * retiming them. */
    void checkDeadlines() noexcept
    {
        if (!cohort_ || finalized_)
            return;
        const auto now = Cohort::Clock::now();
        if (!armed_ && now >= start_)
            fail(WarmupExpired);
        if (!cohort_->complete() && now >= tailDeadline_)
            fail(TailExceeded);
    }
    /** @brief Closes new arming while retaining all pending selected
     * ACKs. */
    void requestStop() noexcept
    {
        stopRequested_ = true;
    }
    /** @brief Freezes success or failure only after the caller's real
     * drain proof.
     * @param[in] observerFailures Final Authority observation-failure
     * count.
     * @param[in] authorityStoppedAndDrained Actual owner/WAL/callback
     * closure.
     * @return True means frozen, not that any acceptance gate passed.
     */
    bool finalize(
        std::uint64_t observerFailures,
        bool authorityStoppedAndDrained
    ) noexcept
    {
        if (!begun_ || !authorityStoppedAndDrained)
            return false;
        if (finalized_)
        {
            if (observerFailures_ != observerFailures)
            {
                fail(ChangedFinalization);
                return false;
            }
            return true;
        }
        stopRequested_ = true;
        observerFailures_ = observerFailures;
        finalized_ = true;
        if (cohort_ && !errors_)
            p99_ = cohort_->p99UpperBoundNanos(
                observerFailures,
                true
            );
        return true;
    }
    /** @brief Samples owner-local progress without scanning or
     * allocation. */
    Status status() const noexcept
    {
        Status value;
        value.begun = begun_;
        value.armed = armed_;
        value.stopRequested = stopRequested_;
        value.finalized = finalized_;
        value.lifecycleErrors = errors_;
        value.observerFailures = observerFailures_;
        value.warmStart = warmStart_;
        value.start = start_;
        value.end = end_;
        value.tailDeadline = tailDeadline_;
        if (cohort_)
        {
            value.cohortComplete = cohort_->complete();
            value.seen = cohort_->seen();
            value.missing = cohort_->missing();
            value.warmRooms = cohort_->warmRooms();
            value.collectorErrors = cohort_->errors();
        }
        if (finalized_ && !errors_)
            value.p99UpperNanos = p99_;
        return value;
    }
    /** @brief Borrows final bitmap, original schedule rows and
     * histogram. */
    std::optional<ExportView> exportFinal() const noexcept
    {
        if (!finalized_)
            return std::nullopt;
        return ExportView{
            status(),
            bits_,
            cohort_ ? cohort_->rows()
                    : std::span<const typename Cohort::RowSnapshot>{},
            &histogram_};
    }

private:
    static std::optional<Time>
    shifted(Time base, std::uint64_t nanos) noexcept
    {
        const auto maximum = std::numeric_limits<std::int64_t>::max();
        if (nanos > static_cast<std::uint64_t>(maximum) ||
            base.time_since_epoch().count() >
                maximum - static_cast<std::int64_t>(nanos))
            return std::nullopt;
        return Time{typename Cohort::Clock::duration{
            base.time_since_epoch().count() +
            static_cast<std::int64_t>(nanos)}};
    }
    void fail(Error error) noexcept
    {
        errors_ |= error;
        p99_.reset();
    }
    /// Storage precedes its borrowing collector and survives its
    /// destruction.
    std::array<std::uint64_t, bitmapWords> bits_{};
    Histogram histogram_{};
    std::optional<Cohort> cohort_;
    Identity hot_{};
    Time warmStart_{}, start_{}, end_{}, tailDeadline_{};
    std::uint64_t errors_{0}, observerFailures_{0};
    std::optional<std::uint64_t> p99_;
    bool begun_{false}, armed_{false}, armAttempted_{false};
    bool stopRequested_{false}, finalized_{false};
};
using NormalAckObserver = FixedNormalAckObserver<1000, 1200>;
static_assert(NormalAckObserver::expected == 1'200'000);
static_assert(
    NormalAckObserver::bitmapWords * sizeof(std::uint64_t) == 150'000
);
static_assert(sizeof(NormalAckObserver) <= 512 * 1024);
// Reserved ceiling for later manifest/control/HOT wiring, not a claim
// that those additional buffers or their heap accounting already
// exist.
inline constexpr std::size_t completeObserverHeapBudget = 2 * 1024 *
                                                          1024;
static_assert(sizeof(NormalAckObserver) < completeObserverHeapBudget);
} // namespace service::lobby::detail
