/** @file
 * @brief Counts caller-owned ACK latency samples in fixed disjoint
 * buckets.
 */
#pragma once

#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>

namespace service::lobby
{
/** @brief Retains a bounded latency distribution without recording
 * allocations.
 *
 * The caller owns and serializes all mutations. This value has no
 * internal lock, observer thread, clock or storage. recordLagNanos()
 * is constant work; percentile calculation scans the buckets only
 * when explicitly requested. A complete distribution of recorded ACKs
 * does not prove a due cohort was fully acknowledged: the caller must
 * independently track every expected ordinal and retain late ACKs
 * before accepting a benchmark percentile.
 */
struct AckLatencyHistogram
{
    /// Number of right-closed 100us buckets through 10ms.
    static constexpr std::size_t linearBuckets = 100;
    /// Number of right-closed doubling buckets above 10ms.
    static constexpr std::size_t tailBuckets = 16;
    /// Number of finite disjoint buckets.
    static constexpr std::size_t bucketCount = linearBuckets +
                                               tailBuckets;
    /// Linear bucket width in nanoseconds.
    static constexpr std::uint64_t stepNanos = 100'000;
    /// Exact success threshold in nanoseconds, including equality.
    static constexpr std::uint64_t tenMillisNanos = 10'000'000;
    /// Largest finite upper bound: 655.36s.
    static constexpr std::uint64_t finiteMaxNanos = tenMillisNanos
                                                    << tailBuckets;

    /// [0,100us], then (previous upper, upper]; tail upper bounds
    /// double.
    std::array<std::uint64_t, bucketCount> buckets{};
    /// All classified ACKs, including missing-due and invalid-lag
    /// failures.
    std::uint64_t totalAckCount{0};
    /// Valid timed ACKs, including the separate overflow bucket.
    std::uint64_t sampleCount{0};
    /// Exact valid lag >10ms; includes overflow without flooring to
    /// microseconds.
    std::uint64_t over10ms{0};
    /// Valid lag >655.36s; still included in sampleCount and
    /// over10ms.
    std::uint64_t overflow{0};
    /// Saturating sum of valid sample latencies in nanoseconds, not
    /// ACK count.
    std::uint64_t totalLagNanos{0};
    /// ACKs classified as lacking original-due provenance; never fast
    /// samples.
    std::uint64_t missingDue{0};
    /// ACKs with ack<due or an unrepresentable duration; never fast
    /// samples.
    std::uint64_t invalidLag{0};
    /// Sticky saturation flags; any flag invalidates percentile/delta
    /// arithmetic.
    std::uint64_t saturationMask{0};

    /** @brief Identifies the counter whose saturating arithmetic
     * overflowed. */
    enum Saturation : std::uint64_t
    {
        Bucket = 1,
        Samples = 2,
        OverTenMillis = 4,
        Overflow = 8,
        TotalLag = 16,
        MissingDue = 32,
        InvalidLag = 64,
        TotalAcks = 128
    };

    /** @brief Returns a right-closed finite bucket without
     * overflowing ceil-add.
     * @param[in] lagNanos Valid nonnegative duration in exact
     * nanoseconds.
     * @return No index when the duration belongs to the overflow
     * bucket.
     */
    static constexpr std::optional<std::size_t>
    bucketIndex(std::uint64_t lagNanos) noexcept
    {
        if (lagNanos > finiteMaxNanos)
            return std::nullopt;
        if (lagNanos <= tenMillisNanos)
            return lagNanos ? (lagNanos - 1) / stepNanos : 0;
        return linearBuckets +
               std::bit_width((lagNanos - 1) / tenMillisNanos) - 1;
    }

    /** @brief Returns the conservative nanosecond upper bound of a
     * finite bin.
     * @param[in] index Finite bucket index.
     * @return No bound when index is outside the finite bucket array.
     */
    static constexpr std::optional<std::uint64_t>
    upperBoundNanos(std::size_t index) noexcept
    {
        if (index >= bucketCount)
            return std::nullopt;
        if (index < linearBuckets)
            return (index + 1) * stepNanos;
        return tenMillisNanos << (index - linearBuckets + 1);
    }

    /** @brief Records one timed ACK, including it in every
     * valid-sample total.
     * @param[in] lagNanos Exact nonnegative original-due to ACK
     * duration.
     */
    void recordLagNanos(std::uint64_t lagNanos) noexcept
    {
        add(totalAckCount, 1, TotalAcks);
        add(sampleCount, 1, Samples);
        add(totalLagNanos, lagNanos, TotalLag);
        if (lagNanos > tenMillisNanos)
            add(over10ms, 1, OverTenMillis);
        if (const auto index = bucketIndex(lagNanos))
            add(buckets[*index], 1, Bucket);
        else
            add(overflow, 1, Overflow);
    }

    /** @brief Counts missing due as failure without fabricating a 0ns
     * sample. */
    void recordMissingDue() noexcept
    {
        add(totalAckCount, 1, TotalAcks);
        add(missingDue, 1, MissingDue);
    }

    /** @brief Counts invalid time as failure without fabricating a
     * fast sample. */
    void recordInvalidLag() noexcept
    {
        add(totalAckCount, 1, TotalAcks);
        add(invalidLag, 1, InvalidLag);
    }

    /** @brief Returns a conservative P99 bin bound for recorded timed
     * ACKs.
     *
     * Uses exact rank ceil(0.99*N). Missing, invalid, overflow,
     * saturation, empty data or inconsistent totals have no valid
     * bound. This method does not establish complete due-cohort
     * membership; the caller must prove it. Do not call it on every
     * owner ACK or label its result an exact percentile.
     */
    std::optional<std::uint64_t> p99UpperBoundNanos() const noexcept
    {
        if (!sampleCount || missingDue || invalidLag || overflow ||
            saturationMask || totalAckCount != sampleCount)
            return std::nullopt;
        const auto rank = sampleCount - sampleCount / 100;
        std::uint64_t cumulative = 0, tail = 0;
        std::optional<std::uint64_t> bound;
        for (std::size_t index = 0; index < bucketCount; ++index)
        {
            if (buckets[index] >
                std::numeric_limits<std::uint64_t>::max() -
                    cumulative)
                return std::nullopt;
            cumulative += buckets[index];
            if (index >= linearBuckets)
                tail += buckets[index];
            if (!bound && cumulative >= rank)
                bound = upperBoundNanos(index);
        }
        if (cumulative != sampleCount || tail != over10ms)
            return std::nullopt;
        return bound;
    }

private:
    /** @brief Saturates a counter and preserves the affected field
     * flag. */
    void
    add(std::uint64_t& value, std::uint64_t amount, std::uint64_t flag
    ) noexcept
    {
        constexpr auto
            limit = std::numeric_limits<std::uint64_t>::max();
        if (amount > limit - value)
        {
            value = limit;
            saturationMask |= flag;
        }
        else
            value += amount;
    }
};
} // namespace service::lobby
