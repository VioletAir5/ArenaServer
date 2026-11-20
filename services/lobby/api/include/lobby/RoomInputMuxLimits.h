/** @file
 * @brief Bounds the private Gateway-to-Lobby RoomInput stream.
 */
#pragma once

#include <chrono>
#include <cstddef>

#include "rpc/MultiplexedChannel.h"

namespace service::lobby::roomInputMux
{
/// The application window fits within the native framing ceilings.
inline constexpr std::size_t maxWindow = 1024;
inline constexpr std::size_t maxResultWindow = maxWindow - 1;
inline constexpr std::size_t maxPayloadBytes = 16 * 1024;
inline constexpr std::size_t maxQueuedBytes = 256 * 1024;

/** @brief Sets the same transport caps on both peers.
 * @param[in] window Validated maximum number of concurrent calls.
 */
inline constexpr arena::internal_rpc::MultiplexedChannel::Limits
channelLimits(std::size_t window) noexcept
{
    // One data frame per call, one cancel slot per call and one
    // spare.
    return {
        maxPayloadBytes,
        2 * window + 1,
        maxQueuedBytes,
        std::chrono::milliseconds(250),
        std::chrono::milliseconds(250)};
}

using Channel = arena::internal_rpc::MultiplexedChannel;
static_assert(
    channelLimits(maxWindow).maxQueuedFrames <=
    Channel::maximumQueuedFrames
);
static_assert(
    (maxWindow + 1) * Channel::framePrefixBytes < maxQueuedBytes
);
} // namespace service::lobby::roomInputMux
