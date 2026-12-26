/** @file
 * @brief Private shared authenticated ingress rules for full and
 * typed candidates.
 */
#pragma once

#include <optional>
#include <string_view>

#include "lobby/LobbyAuthority.h"

namespace service::lobby::detail
{
using Authority = LobbyAuthority;
/** @brief Retains one disposable ingress result until physical WAL
 * publication. */
struct RoomIngressOutcome
{
    /// Exact business result; errors retain the full mutation's lease
    /// ordering.
    Authority::Reply reply;
    /// Numeric accepted operation, absent when no RoomAccept was
    /// staged.
    std::optional<Authority::RoomIngressReceipt> receipt;
    /// Domain hazards or an unconfirmed authorizer require full
    /// replay; proven later business errors may retain the metadata
    /// draft.
    bool needsFull{false};
};
/** @brief Finds the exact gateway/connection transport without
 * interpreting expiry. */
int transport(
    const arena::lobby_meta::Metadata& metadata,
    std::string_view gatewayInstance,
    std::uint64_t externalConnection
);
/** @brief Selects the committed active room using the existing public
 * query rules. */
const RoomRouteRecord* roomRoute(
    const Authority::Snapshot& snapshot,
    const OnlineSnapshot& caller,
    const arena::protocol::Envelope& message
);
/** @brief Reserves one ordered command and its future cutoff
 * capacity. */
std::expected<std::uint64_t, arena::protocol::ErrorCode>
acceptRoomCommand(
    Authority::WorkingState& work,
    const RoomRouteRecord& route,
    const service::room::RuntimeCommand& command,
    const RoomDirectoryLimits& limits,
    std::string stableKey = {}
);
/** @brief Interprets the full mutation, including registry expiry and
 * revocations. */
RoomIngressOutcome processRoomIngress(
    const Authority::RoomIngress& ingress,
    Authority::WorkingState& work,
    const RoomDirectoryLimits& limits,
    Authority::Clock::time_point deadline,
    bool cancelled
);
/** @brief Retains proven post-authorization business errors in
 * eligible drafts. Earlier rejection or domain hazards require full
 * replay. Authority must first prove global maintenance and expiry
 * effects absent. Metadata and commands are private drafts discarded
 * together on fallback. */
RoomIngressOutcome planRoomIngress(
    const Authority::RoomIngress& ingress,
    const Authority::Snapshot& source,
    arena::lobby_meta::Metadata& metadata,
    std::vector<RoomDirectoryCommand>& changes,
    Authority::Clock::time_point now,
    std::int64_t wall,
    const RoomDirectoryLimits& limits,
    Authority::Clock::time_point deadline,
    bool cancelled
);
} // namespace service::lobby::detail
