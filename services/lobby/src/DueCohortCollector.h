/** @file
 * @brief Tracks exact original-due membership of final durable ACKs.
 */
#pragma once
#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>
#include <type_traits>

#include "lobby/AckLatencyHistogram.h"
#include "lobby/LobbyAuthority.h"

namespace service::lobby::detail
{
/** @brief Tracks one fixed normal-room due cohort on the Authority
 * owner.
 *
 * Setup/arm/final inspection and observe() must be serialized on the
 * same owner, or inspected only after its complete physical drain.
 * This value owns no Authority, lock, thread or allocation. The
 * caller's bitmap and histogram, and this collector, outlive every
 * observer callback. Never replace/restart the bound Authority during
 * this benchmark.
 *
 * The production instantiation is <1000,1200>: 60s at 20Hz. Smaller
 * instantiations exist only for arithmetic unit tests.
 */
template <
    std::size_t RoomCount = 1000,
    std::size_t OrdinalsPerRoom = 1200>
class DueCohortCollector
{
public:
    using Authority = service::lobby::LobbyAuthority;
    using Clock = Authority::Clock;
    using Time = Clock::time_point;
    using Identity = service::lobby::RoomIdentity;
    using Observation = Authority::AutoAckObservation;
    using Histogram = service::lobby::AckLatencyHistogram;
    static_assert(RoomCount > 0 && OrdinalsPerRoom > 0);
    static_assert(
        RoomCount <=
        std::numeric_limits<std::size_t>::max() / OrdinalsPerRoom
    );
    static constexpr std::uint64_t periodNanos = 50'000'000;
    static constexpr std::size_t expected = RoomCount *
                                            OrdinalsPerRoom;
    static_assert(
        expected <= std::numeric_limits<std::size_t>::max() - 63
    );
    static constexpr std::size_t bitmapWords = (expected + 63) / 64;
    static_assert(
        OrdinalsPerRoom <=
        std::numeric_limits<std::int64_t>::max() / periodNanos
    );
    static_assert(std::is_same_v<
                  Clock::duration,
                  std::chrono::nanoseconds>);
    static_assert(std::is_same_v<Clock::duration::rep, std::int64_t>);

    /** @brief Exports one immutable schedule row after owner drain.
     */
    struct RowSnapshot
    {
        /// Exact durable room lifetime.
        Identity identity{};
        /// Original production schedule origin, never retimed.
        Time firstDue{};
        /// Last observed original ordinal and fixed selected
        /// interval.
        std::uint64_t lastOrdinal{0}, low{0}, high{0};
        /// Fixed bitmap offset of this normal room.
        std::size_t offset{0};
        /// At least one real ACK established this schedule
        /// generation.
        bool warm{false};
    };

    enum Error : std::uint64_t
    {
        Configuration = 1,
        Instance = 2,
        UnknownRoom = 4,
        Generation = 8,
        DueFormula = 16,
        InvalidLag = 32,
        DuplicateOrReordered = 64,
        CapacityOrArithmetic = 128,
        Warmup = 256,
        Arm = 512,
        HistogramInvalid = 1024
    };

    /** @brief Seals the exact expected identities and external
     * storage.
     * @param[in] instance Exact live Authority address, never
     * replaced.
     * @param[in] rooms All normal identities; no room may be removed
     * later.
     * @param[in] bitmap Caller-owned words, exactly bitmapWords long.
     * @param[in] histogram Exclusive caller-owned zero histogram.
     * @param[in] warmupStart Original real contract warmup start;
     * never reset.
     * @param[in] excludedHot Optional sole hot identity, excluded
     * explicitly.
     */
    DueCohortCollector(
        const Authority* instance,
        std::array<Identity, RoomCount> rooms,
        std::span<std::uint64_t> bitmap,
        Histogram& histogram,
        Time warmupStart,
        std::optional<Identity> excludedHot = std::nullopt
    ) noexcept
        : instance_(instance)
        , bits_(bitmap)
        , histogram_(histogram)
        , warmupStart_(warmupStart)
        , hot_(excludedHot)
    {
        if (!instance_ || bits_.size() != bitmapWords ||
            !emptyHistogram())
            fail(Configuration);
        std::sort(rooms.begin(), rooms.end());
        for (std::size_t i = 0; i < RoomCount; ++i)
        {
            rows_[i].identity = rooms[i];
            if (!rooms[i].room || !rooms[i].incarnation ||
                (i && rooms[i] == rooms[i - 1]) ||
                (hot_ && rooms[i] == *hot_))
                fail(Configuration);
        }
        if (hot_ && (!hot_->room || !hot_->incarnation))
            fail(Configuration);
        std::fill(bits_.begin(), bits_.end(), 0);
    }
    DueCohortCollector(const DueCohortCollector&) = delete;
    DueCohortCollector& operator=(const DueCohortCollector&) = delete;

    /** @brief Counts positive ordinals whose due is strictly before
     * time. No signed subtraction or ceil-add may overflow.
     */
    static std::optional<std::uint64_t>
    before(Time first, Time time) noexcept
    {
        if (time <= first)
            return 0;
        const auto delta = distance(time, first);
        if (!delta)
            return std::nullopt;
        const auto q = *delta / periodNanos;
        return q + (*delta % periodNanos != 0);
    }

    /** @brief Arms once, before real T0 and before the original 10s
     * limit. T1-T0 must equal OrdinalsPerRoom*50ms. No business clock
     * changes. Preparation must finish before T0; a late warmup
     * cannot move T0.
     */
    bool arm(Time start, Time end) noexcept
    {
        const auto now = Clock::now();
        const auto elapsed = distance(start, warmupStart_);
        const auto length = distance(end, start);
        if (armed_ || errors_ || warmRooms_ != RoomCount ||
            now < warmupStart_ || now >= start || !elapsed ||
            *elapsed > 10'000'000'000ULL || !length ||
            *length != OrdinalsPerRoom * periodNanos ||
            !emptyHistogram())
        {
            fail(Arm);
            return false;
        }
        for (std::size_t i = 0; i < RoomCount; ++i)
        {
            auto& row = rows_[i];
            const auto lower = before(row.firstDue, start);
            const auto upper = before(row.firstDue, end);
            if (!lower || !upper || row.firstDue > start ||
                *lower == std::numeric_limits<std::uint64_t>::max() ||
                *upper < *lower || *upper - *lower != OrdinalsPerRoom)
            {
                fail(CapacityOrArithmetic);
                return false;
            }
            row.low = *lower + 1;
            row.high = *upper;
            row.offset = i * OrdinalsPerRoom;
            if (row.lastOrdinal >= row.low)
            {
                fail(Arm);
                return false;
            }
        }
        if (Clock::now() >= start)
        {
            fail(Arm);
            return false;
        }
        start_ = start;
        end_ = end;
        armed_ = true;
        return true;
    }

    /** @brief Accepts one borrowed actual canonical ACK without
     * allocating. Lookup uses at most ceil(log2(RoomCount))+1
     * comparisons. Everything else is fixed arithmetic, one bitmap
     * update and one histogram update. ACK time after T1 remains
     * eligible when its original due is in range.
     */
    void observe(
        const Authority* source, const Observation& event
    ) noexcept
    {
        if (source != instance_)
        {
            fail(Instance);
            return;
        }
        if (hot_ && event.room == *hot_)
            return;
        auto* row = find(event.room);
        if (!row)
        {
            fail(UnknownRoom);
            return;
        }
        const auto dueDelta = distance(event.due, event.firstDue);
        if (!event.ordinal || !dueDelta ||
            event.ordinal - 1 >
                std::numeric_limits<std::uint64_t>::max() /
                    periodNanos ||
            (event.ordinal - 1) * periodNanos != *dueDelta)
        {
            fail(DueFormula);
            return;
        }
        const auto lag = distance(event.acknowledged, event.due);
        if (!lag)
        {
            fail(InvalidLag);
            return;
        }
        if (row->warm && row->firstDue != event.firstDue)
        {
            fail(Generation);
            return;
        }
        if (row->warm && event.ordinal <= row->lastOrdinal)
        {
            fail(DuplicateOrReordered);
            return;
        }
        if (!row->warm)
        {
            if (armed_)
            {
                fail(Warmup);
                return;
            }
            row->warm = true;
            row->firstDue = event.firstDue;
            ++warmRooms_;
        }
        row->lastOrdinal = event.ordinal;
        if (!armed_ || event.due < start_ || event.due >= end_)
            return;
        if (event.ordinal < row->low || event.ordinal > row->high)
        {
            fail(CapacityOrArithmetic);
            return;
        }
        const auto index = row->offset + event.ordinal - row->low;
        if (index >= expected || index / 64 >= bits_.size())
        {
            fail(CapacityOrArithmetic);
            return;
        }
        const auto mask = std::uint64_t{1} << (index % 64);
        if (bits_[index / 64] & mask)
        {
            fail(DuplicateOrReordered);
            return;
        }
        bits_[index / 64] |= mask;
        ++seen_;
        histogram_.recordLagNanos(*lag);
        if (histogram_.overflow || histogram_.saturationMask ||
            histogram_.missingDue || histogram_.invalidLag)
            fail(HistogramInvalid);
    }

    std::uint64_t errors() const noexcept
    {
        return errors_;
    }
    std::size_t warmRooms() const noexcept
    {
        return warmRooms_;
    }
    std::size_t seen() const noexcept
    {
        return seen_;
    }
    std::size_t missing() const noexcept
    {
        return expected - seen_;
    }
    bool complete() const noexcept
    {
        return armed_ && !errors_ && seen_ == expected;
    }

    /** @brief Produces only a conservative P99 bound after physical
     * drain. The caller supplies final production observation-failure
     * count and verifies Authority stopped/callbacks drained;
     * aggregate Stats may be old inside a callback. No partial
     * histogram may produce a percentile.
     */
    std::optional<std::uint64_t> p99UpperBoundNanos(
        std::uint64_t observerFailures,
        bool authorityStoppedAndDrained
    ) const noexcept
    {
        if (!authorityStoppedAndDrained || observerFailures ||
            !complete() || histogram_.sampleCount != expected ||
            histogram_.totalAckCount != expected)
            return std::nullopt;
        for (std::size_t word = 0; word < bits_.size(); ++word)
        {
            const auto remaining = expected - word * 64;
            const auto valid = remaining >= 64
                                   ? ~std::uint64_t{0}
                                   : (std::uint64_t{1} << remaining) -
                                         1;
            if (bits_[word] != valid)
                return std::nullopt;
        }
        return histogram_.p99UpperBoundNanos();
    }

    /** @brief Borrows rows while the owner is serialized or drained.
     */
    std::span<const RowSnapshot> rows() const noexcept
    {
        return rows_;
    }

private:
    using Row = RowSnapshot;
    static std::optional<std::uint64_t>
    distance(Time later, Time earlier) noexcept
    {
        if (later < earlier)
            return std::nullopt;
        const auto delta = static_cast<std::uint64_t>(
                               later.time_since_epoch().count()
                           ) -
                           static_cast<std::uint64_t>(
                               earlier.time_since_epoch().count()
                           );
        if (delta > static_cast<std::uint64_t>(
                        std::numeric_limits<std::int64_t>::max()
                    ))
            return std::nullopt;
        return delta;
    }
    Row* find(Identity id) noexcept
    {
        auto found = std::lower_bound(
            rows_.begin(),
            rows_.end(),
            id,
            [](const Row& row, Identity value)
            { return row.identity < value; }
        );
        return found != rows_.end() && found->identity == id
                   ? &*found
                   : nullptr;
    }
    bool emptyHistogram() const noexcept
    {
        return !histogram_.totalAckCount && !histogram_.sampleCount &&
               !histogram_.over10ms && !histogram_.overflow &&
               !histogram_.totalLagNanos && !histogram_.missingDue &&
               !histogram_.invalidLag && !histogram_.saturationMask &&
               std::all_of(
                   histogram_.buckets.begin(),
                   histogram_.buckets.end(),
                   [](auto value) { return value == 0; }
               );
    }
    void fail(Error error) noexcept
    {
        errors_ |= error;
    }

    const Authority* instance_;
    std::array<Row, RoomCount> rows_{};
    std::span<std::uint64_t> bits_;
    Histogram& histogram_;
    Time warmupStart_, start_{}, end_{};
    std::optional<Identity> hot_;
    std::size_t warmRooms_{0}, seen_{0};
    std::uint64_t errors_{0};
    bool armed_{false};
};
using NormalDueCohort = DueCohortCollector<1000, 1200>;
} // namespace service::lobby::detail
