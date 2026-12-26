/** @file
 * @brief CACHE-ONLY automatic canonical ACK histogram proposal.
 * Intended as a LobbyAuthority nested value in Stats; not applied or built.
 */
#pragma once
#include <array>
#include <bit>
#include <cstdint>
#include <cstddef>
#include <limits>
#include <optional>
namespace service::lobby::proposal
{
/** @brief Retains fixed disjoint bins without per-ACK allocation or scanning.
 * Authority owner updates under its existing Stats mutex. Observers compute
 * percentiles from detached Stats copies; no owner-thread percentile scan.
 */
struct AutoAckHistogram
{
    static constexpr std::size_t linearBuckets = 100, tailBuckets = 16;
    static constexpr std::size_t bucketCount = linearBuckets + tailBuckets;
    static constexpr std::uint64_t stepNanos = 100'000;
    static constexpr std::uint64_t tenMillisNanos = 10'000'000;
    static constexpr std::uint64_t finiteMaxNanos = tenMillisNanos << tailBuckets;
    /// Finite disjoint bins: [0,100us], then (previous upper, upper].
    std::array<std::uint64_t, bucketCount> buckets{};
    /// Valid timed ACKs, including the separate overflow bin.
    std::uint64_t sampleCount{0};
    /// Exact lag >10ms, including overflow.
    std::uint64_t over10ms{0};
    /// Valid lag >655.36s; still counted in sampleCount and over10ms.
    std::uint64_t overflow{0};
    /// Saturating valid latency sum in nanoseconds, not an ACK count.
    std::uint64_t totalLagNanos{0};
    /// Classified automatic ACKs lacking original due provenance.
    std::uint64_t missingDue{0};
    /// Classified automatic ACKs with ack<due or unrepresentable duration.
    std::uint64_t invalidLag{0};
    /// Sticky counter saturation flags; any flag invalidates window arithmetic.
    std::uint64_t saturationMask{0};
    enum Saturation : std::uint64_t
    {
        Bucket=1, Samples=2, OverTenMillis=4, Overflow=8,
        TotalLag=16, MissingDue=32, InvalidLag=64
    };
    /** @brief Returns a right-closed finite bin, without overflowing ceil-add. */
    static constexpr std::optional<std::size_t>
    bucketIndex(std::uint64_t lag) noexcept
    {
        if (lag > finiteMaxNanos) return std::nullopt;
        if (lag <= tenMillisNanos) return lag ? (lag-1)/stepNanos : 0;
        return linearBuckets + std::bit_width((lag-1)/tenMillisNanos) - 1;
    }
    /** @brief Returns a conservative finite bin upper bound in nanoseconds. */
    static constexpr std::optional<std::uint64_t>
    upperBoundNanos(std::size_t index) noexcept
    {
        if (index >= bucketCount) return std::nullopt;
        if (index < linearBuckets) return (index+1)*stepNanos;
        return tenMillisNanos << (index-linearBuckets+1);
    }
    /** @brief Records exactly one timed automatic canonical physical ACK. */
    void recordLagNanos(std::uint64_t lag) noexcept
    {
        add(sampleCount,1,Samples);
        add(totalLagNanos,lag,TotalLag);
        if (lag > tenMillisNanos) add(over10ms,1,OverTenMillis);
        if (auto index=bucketIndex(lag)) add(buckets[*index],1,Bucket);
        else add(overflow,1,Overflow);
    }
    /** @brief Counts missing due without inventing a zero-duration sample. */
    void recordMissingDue() noexcept { add(missingDue,1,MissingDue); }
    /** @brief Counts invalid time without inventing a successful sample. */
    void recordInvalidLag() noexcept { add(invalidLag,1,InvalidLag); }
private:
    /** @brief Saturates a counter and preserves the affected field flag. */
    void add(std::uint64_t& value,std::uint64_t amount,
             std::uint64_t flag) noexcept
    {
        constexpr auto limit=std::numeric_limits<std::uint64_t>::max();
        if (amount > limit-value) { value=limit; saturationMask|=flag; }
        else value+=amount;
    }
};
static_assert(sizeof(AutoAckHistogram)==984);
static_assert(AutoAckHistogram::bucketIndex(0)==0);
static_assert(AutoAckHistogram::bucketIndex(100'000)==0);
static_assert(AutoAckHistogram::bucketIndex(100'001)==1);
static_assert(AutoAckHistogram::bucketIndex(10'000'000)==99);
static_assert(AutoAckHistogram::bucketIndex(10'000'001)==100);
static_assert(AutoAckHistogram::bucketIndex(20'000'000)==100);
static_assert(AutoAckHistogram::bucketIndex(20'000'001)==101);
static_assert(AutoAckHistogram::bucketIndex(655'360'000'000ULL)==115);
static_assert(!AutoAckHistogram::bucketIndex(655'360'000'001ULL));
}
