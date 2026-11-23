/** @file
 * @brief Shares the authoritative integer movement input bounds.
 */
#pragma once

#include <cstdint>

namespace service::room
{
enum class ControlShape
{
    Valid,
    EmptySequence,
    DirectionBounds
};

/** @brief Classifies a control without consulting arrival order or
 * client time. */
constexpr ControlShape classifyControl(
    std::uint64_t sequence, std::int32_t dx, std::int32_t dy
) noexcept
{
    if (!sequence)
        return ControlShape::EmptySequence;
    if (dx < -1 || dx > 1 || dy < -1 || dy > 1)
        return ControlShape::DirectionBounds;
    return ControlShape::Valid;
}
} // namespace service::room
