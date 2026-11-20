/** @file
 * @brief Collects duration samples in fixed inclusive buckets.
 */
#pragma once

#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <limits>

namespace arena::persistence
{
/** @brief Bounded aggregate for one timing stage.
 * Mutate and copy under the caller's existing ownership or lock.
 */
struct DurationStats
{
    /// Inclusive bucket bounds. The final bucket has no upper bound.
    static constexpr std::array<std::uint64_t, 9> upperMillis{
        1, 5, 10, 25, 50, 100, 250, 500, 1000};
    /// Samples recorded before saturation.
    std::uint64_t count{0};
    /// Largest observed duration in steady-clock nanoseconds.
    std::uint64_t maxNanos{0};
    /// Sample counts indexed by the first qualifying upper bound.
    std::array<std::uint64_t, upperMillis.size() + 1> buckets{};

    /** @brief Records one sample without allocating.
     * @param[in] elapsed Difference between two steady-clock reads.
     */
    void record(std::chrono::steady_clock::duration elapsed) noexcept
    {
        const auto nanos = static_cast<std::uint64_t>(
            std::max(
                std::chrono::nanoseconds::zero(),
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    elapsed
                )
            )
                .count()
        );
        maxNanos = std::max(maxNanos, nanos);
        if (count == std::numeric_limits<std::uint64_t>::max())
            return;
        const auto bucket = std::lower_bound(
            upperMillis.begin(),
            upperMillis.end(),
            nanos,
            [](auto millis, auto elapsedNanos)
            { return millis * 1'000'000 < elapsedNanos; }
        );
        ++buckets[static_cast<std::size_t>(
            bucket - upperMillis.begin()
        )];
        ++count;
    }
};
} // namespace arena::persistence
