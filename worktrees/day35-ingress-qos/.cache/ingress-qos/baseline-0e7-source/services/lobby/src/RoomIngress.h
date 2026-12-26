/** @file
 * @brief Private shared authenticated ingress rules for full and
 * typed candidates.
 */
#pragma once

#include <functional>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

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
/** @brief Indexes only one closed batch's requested immutable lookup
 * positions.
 *
 * The context owns keys and numeric positions, never snapshots,
 * authorization results or mutable lease values. Registry entries and
 * transport keys must not change while the batch uses it.
 */
class RoomIngressLookup
{
public:
    /** @brief Builds first-match positions from potentially unordered
     * values.
     * @param[in] registry Immutable committed registry checkpoint.
     * @param[in] metadata Private batch metadata; only lease scalars
     * may change.
     * @param[in] requests Closed intents whose lookup keys may be
     * indexed.
     */
    RoomIngressLookup(
        const RegistryCheckpoint& registry,
        const arena::lobby_meta::Metadata& metadata,
        std::span<const Authority::RoomIngress* const> requests
    );
    /** @brief Resolves a requested transport or uses the original
     * linear lookup.
     * @param[in] metadata The same draft with current lease scalars.
     * @param[in] instance Exact gateway identity.
     * @param[in] connection Exact external connection identity.
     */
    int findTransport(
        const arena::lobby_meta::Metadata& metadata,
        std::string_view instance,
        std::uint64_t connection
    ) const;
    /** @brief Resolves a first player entry without interpreting
     * authorization.
     * @param[in] registry The same immutable committed registry.
     * @param[in] player Requested player identity.
     */
    const RegistryEntryCheckpoint* findPlayer(
        const RegistryCheckpoint& registry, std::uint64_t player
    ) const;
    /** @brief Returns every indexed room peer, including detached
     * entries.
     * @param[in] room Exact caller room identity.
     */
    const std::vector<std::size_t>* roomPeers(std::uint64_t room
    ) const;

private:
    /** @brief Hashes owned and borrowed gateway keys identically. */
    struct GatewayHash
    {
        using is_transparent = void;
        /** @brief Hashes a gateway without allocating.
         * @param[in] gateway Exact gateway identity.
         */
        std::size_t operator()(std::string_view gateway
        ) const noexcept;
    };
    /// First transport index per requested connection, or -1 when
    /// absent.
    using Connections = std::unordered_map<std::uint64_t, int>;
    /// Owned requested gateway keys; total connection entries are
    /// bounded by B.
    std::unordered_map<
        std::string,
        Connections,
        GatewayHash,
        std::equal_to<>>
        m_transports;
    /// First requested player index, or SIZE_MAX when absent.
    std::unordered_map<std::uint64_t, std::size_t> m_players;
    /// All matching source indices for requested callers' rooms.
    std::unordered_map<std::uint64_t, std::vector<std::size_t>>
        m_roomPeers;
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
 * together on fallback.
 * @param[in] lookup Optional batch positions; null preserves linear
 * lookup.
 */
RoomIngressOutcome planRoomIngress(
    const Authority::RoomIngress& ingress,
    const Authority::Snapshot& source,
    arena::lobby_meta::Metadata& metadata,
    std::vector<RoomDirectoryCommand>& changes,
    Authority::Clock::time_point now,
    std::int64_t wall,
    const RoomDirectoryLimits& limits,
    Authority::Clock::time_point deadline,
    bool cancelled,
    const RoomIngressLookup* lookup
);
} // namespace service::lobby::detail
