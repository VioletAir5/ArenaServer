/** @file
 * @brief Counts every opted-in RoomInput ending and samples expected
 * overload log pairs without retaining request identities.
 */
#pragma once

#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <iosfwd>
#include <mutex>

#include "envelope.pb.h"

namespace service::gateway
{
class RoomInputLog final
{
public:
    using Clock = std::chrono::steady_clock;
    static constexpr std::array<std::uint32_t, 10> codes{
        0, 1001, 1002, 1003, 1004, 1005, 1006, 2001, 2002, 9000};
    static constexpr std::uint64_t pairsPerWindow = 2;
    enum class Outcome
    {
        Reply,
        Cancelled
    };
    enum class PairOutput
    {
        Enabled,
        Disabled
    };
    class Ticket
    {
    public:
        bool tracked() const noexcept
        {
            return m_tracked;
        }
        std::uint64_t startedNanos() const noexcept;

    private:
        friend class RoomInputLog;
        Clock::time_point m_started{};
        bool m_tracked{false}, m_live{false};
    };
    struct Stats
    {
        std::uint64_t started{0}, ended{0}, handlerEvents{0},
            retainedPairs{0}, suppressedPairs{0}, invalidEvents{0},
            logFailures{0}, lateEvents{0};
        std::array<std::uint64_t, codes.size()> replied{},
            cancelled{};
        bool overflow{false}, closed{false};
        bool drained() const noexcept;
    };

    /** @brief Counts an original start; the caller keeps its ticket
     * through the existing dispatcher completion fence. */
    Ticket begin(Clock::time_point now = Clock::now()) noexcept;
    /** @brief Returns whether the original start and actual end
     * should both be formatted after counting the terminal result.
     * @param[in] output Whether legacy request lines are enabled.
     */
    bool finish(
        Ticket&,
        arena::protocol::ErrorCode,
        Outcome,
        Clock::time_point now = Clock::now(),
        PairOutput output = PairOutput::Enabled
    ) noexcept;
    /// Counts the original handler-entry hook without per-event I/O.
    void recordHandler() noexcept;
    void recordLogFailure() noexcept;
    /** @brief Copies consistent fixed-cardinality counters. */
    Stats stats() const noexcept;
    /** @brief Writes one fixed-schema cumulative JSON summary after
     * request owners drain. A failed stream is never replayed.
     * @return Whether the single summary write completed, not fsync.
     */
    bool closeAndWriteSummary(std::ostream&) noexcept;

private:
    void increment(std::uint64_t&) noexcept;
    mutable std::mutex m_mutex;
    Stats m_counts;
    Clock::time_point m_window{};
    std::uint64_t m_windowPairs{0};
    bool m_hasWindow{false};
};
} // namespace service::gateway
