/** @file
 * @brief Records fixed reason counts for selected Room input results.
 */
#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string>

#include "envelope.pb.h"

namespace service::lobby
{
/** @brief Records input outcomes without retaining identity or
 * issuing sanctions. */
class RoomInputSignals final
{
public:
    /** @brief Counts one selected public result for the supplied
     * authenticated route. */
    void
    observe(const arena::protocol::RoomInputRequest&, const arena::protocol::Envelope&) noexcept;

    /** @brief Renders one bounded Prometheus counter family. */
    std::string expose() const;

private:
    enum class Reason
    {
        DirectionBounds,
        EmptySequence,
        SequenceConflict,
        SequenceGap,
        SequenceStale,
        MovementLimit,
        DashCooldown,
        DashDepleted,
        Count
    };

    void record(Reason) noexcept;

    /// One fixed counter per reason. Scrapes can run alongside the
    /// Lobby owner.
    std::array<
        std::atomic<std::uint64_t>,
        static_cast<std::size_t>(Reason::Count)>
        m_counts{};
};
} // namespace service::lobby
