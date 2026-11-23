/** @file
 * @brief Exposes authoritative input reasons without identity labels.
 */
#include "lobby/RoomInputSignals.h"

#include <limits>
#include <string_view>

#include "room/ControlShape.h"

namespace service::lobby
{
namespace wire = arena::protocol;

void RoomInputSignals::record(Reason reason) noexcept
{
    auto& counter = m_counts[static_cast<std::size_t>(reason)];
    auto previous = counter.load(std::memory_order_relaxed);
    while (previous != std::numeric_limits<std::uint64_t>::max() &&
           !counter.compare_exchange_weak(
               previous,
               previous + 1,
               std::memory_order_relaxed
           ))
    {
    }
}

void RoomInputSignals::observe(
    const wire::RoomInputRequest& input, const wire::Envelope& reply
) noexcept
{
    if (input.actor_incarnation() && input.membership_epoch() &&
        reply.has_error() &&
        reply.error().code() == wire::ERR_INVALID_REQUEST)
    {
        switch (
            room::classifyControl(input.seq(), input.dx(), input.dy())
        )
        {
        case room::ControlShape::DirectionBounds:
            record(Reason::DirectionBounds);
            return;
        case room::ControlShape::EmptySequence:
            record(Reason::EmptySequence);
            return;
        case room::ControlShape::Valid:
            return;
        }
    }
    if (!reply.has_room_input_response())
        return;
    switch (reply.room_input_response().result())
    {
    case wire::ROOM_INPUT_CONFLICT:
        record(Reason::SequenceConflict);
        return;
    case wire::ROOM_INPUT_GAP:
        record(Reason::SequenceGap);
        return;
    case wire::ROOM_INPUT_DASH_COOLDOWN:
        record(Reason::DashCooldown);
        return;
    case wire::ROOM_INPUT_DASH_DEPLETED:
        record(Reason::DashDepleted);
        return;
    case wire::ROOM_INPUT_MOVEMENT_LIMIT:
        record(Reason::MovementLimit);
        return;
    case wire::ROOM_INPUT_STALE:
        record(Reason::SequenceStale);
        return;
    default:
        return;
    }
}

std::string RoomInputSignals::expose() const
{
    static constexpr std::array<std::string_view, 8> names{
        "direction_bounds",
        "empty_sequence",
        "sequence_conflict",
        "sequence_gap",
        "sequence_stale",
        "movement_limit",
        "dash_cooldown",
        "dash_depleted"};
    static_assert(
        names.size() == static_cast<std::size_t>(Reason::Count)
    );
    constexpr std::string_view
        family = "arena_room_input_signals_total";
    auto result = std::string("# HELP ") + std::string(family) +
                  " Authoritative Room input outcomes by reason. "
                  "Gaps and stale inputs are ordering signals.\n"
                  "# TYPE " +
                  std::string(family) + " counter\n";
    for (std::size_t index = 0; index < names.size(); ++index)
        result.append(family)
            .append("{service=\"lobby\",reason=\"")
            .append(names[index])
            .append("\"} ")
            .append(std::to_string(
                m_counts[index].load(std::memory_order_relaxed)
            ))
            .push_back('\n');
    return result;
}
} // namespace service::lobby
