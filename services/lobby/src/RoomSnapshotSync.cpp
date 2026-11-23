#include "lobby/RoomSnapshotSync.h"

#include <array>
#include <map>
#include <stdexcept>
#include <tuple>
#include <utility>

#include "room/Aoi.h"
#include "room/RoomActor.h"

namespace service::lobby
{
namespace
{
namespace wire = arena::protocol;
namespace room = service::room;

bool sameStream(
    const wire::RoomSnapshotVersion& version,
    const RoomSnapshotStream& stream
)
{
    return version.room_id() == stream.roomId &&
           version.incarnation() == stream.incarnation &&
           version.route_epoch() == stream.routeEpoch &&
           version.session_epoch() == stream.sessionEpoch &&
           version.membership_epoch() == stream.membershipEpoch;
}

wire::RoomSnapshotVersion versionOf(
    const wire::RoomSnapshot& state, const RoomSnapshotStream& stream
)
{
    wire::RoomSnapshotVersion version;
    version.set_room_id(stream.roomId);
    version.set_incarnation(stream.incarnation);
    version.set_route_epoch(stream.routeEpoch);
    version.set_session_epoch(stream.sessionEpoch);
    version.set_membership_epoch(stream.membershipEpoch);
    version.set_snapshot_id(state.tick());
    version.set_checksum(state.checksum());
    return version;
}

bool sameSnapshot(
    const wire::RoomSnapshot& state,
    const wire::RoomSnapshotVersion& version
)
{
    return state.room_id() == version.room_id() &&
           state.incarnation() == version.incarnation() &&
           state.tick() == version.snapshot_id() &&
           state.checksum() == version.checksum();
}

auto playerFields(const wire::RoomPlayerState& player)
{
    return std::tuple{
        player.session_id(),
        player.member_epoch(),
        player.x(),
        player.y(),
        player.last_seq(),
        player.last_dx(),
        player.last_dy(),
        player.movement_tick(),
        player.movement_credits(),
        player.last_dash_tick(),
        player.dash_uses(),
        player.last_dash()};
}

void diffPlayers(
    const wire::RoomSnapshot& base,
    const wire::RoomSnapshot& target,
    wire::RoomSnapshotDelta& delta
)
{
    const auto& players = target.players();
    auto old = base.players().begin();
    const auto end = base.players().end();
    for (const auto& player : players)
    {
        while (old != end && old->player_id() < player.player_id())
        {
            delta.add_removed_player_ids(old->player_id());
            ++old;
        }
        if (old == end || old->player_id() != player.player_id())
            *delta.add_upsert_players() = player;
        else
        {
            if (playerFields(*old) != playerFields(player))
                *delta.add_upsert_players() = player;
            ++old;
        }
    }
    while (old != end)
    {
        delta.add_removed_player_ids(old->player_id());
        ++old;
    }
}

bool checksumMatches(const wire::RoomSnapshot& state)
{
    if (state.checksum_version() !=
            room::RoomActor::checksumVersionFor(
                state.movement_burst(),
                state.dash_enabled()
            ) ||
        !state.room_id() ||
        static_cast<std::size_t>(state.players_size()) >
            RoomSnapshotSync::maxMembers)
        return false;
    room::Snapshot snapshot{
        arena::domain::RoomId{state.room_id()},
        state.incarnation(),
        state.tick(),
        state.checksum(),
        {},
        state.movement_burst(),
        state.dash_enabled()};
    snapshot.players.reserve(state.players_size());
    for (const auto& player : state.players())
    {
        if (!player.player_id() || !player.session_id())
            return false;
        snapshot.players.push_back(
            {{arena::domain::PlayerId{player.player_id()},
              arena::domain::SessionId{player.session_id()},
              player.member_epoch()},
             player.x(),
             player.y(),
             player.last_seq(),
             player.last_dx(),
             player.last_dy(),
             player.movement_tick(),
             player.movement_credits(),
             player.last_dash_tick(),
             player.dash_uses(),
             player.last_dash()}
        );
    }
    try
    {
        room::ActorConfig config;
        config.positionLimit = state.position_limit();
        config.movementBurst = state.movement_burst();
        config.dashEnabled = state.dash_enabled();
        config.maxMembers = RoomSnapshotSync::maxMembers;
        return room::RoomActor::checksum(snapshot, config) ==
               state.checksum();
    }
    catch (const std::invalid_argument&)
    {
        return false;
    }
}

std::optional<wire::RoomSnapshot> applyDelta(
    const wire::RoomSnapshot& base,
    const wire::RoomSnapshotVersion& target,
    const wire::RoomSnapshotDelta& delta
)
{
    if (static_cast<std::size_t>(delta.upsert_players_size()) >
            RoomSnapshotSync::maxMembers ||
        static_cast<std::size_t>(delta.removed_player_ids_size()) >
            RoomSnapshotSync::maxMembers)
        return std::nullopt;
    std::map<std::uint64_t, const wire::RoomPlayerState*> players;
    for (const auto& player : base.players())
        players.emplace(player.player_id(), &player);
    for (const auto id : delta.removed_player_ids())
        if (!players.erase(id))
            return std::nullopt;
    std::uint64_t previous = 0;
    for (const auto& player : delta.upsert_players())
    {
        if (player.player_id() <= previous)
            return std::nullopt;
        previous = player.player_id();
        players[previous] = &player;
    }
    if (players.size() > RoomSnapshotSync::maxMembers)
        return std::nullopt;
    wire::RoomSnapshot next;
    next.set_room_id(base.room_id());
    next.set_incarnation(base.incarnation());
    next.set_tick(target.snapshot_id());
    next.set_checksum(target.checksum());
    next.set_checksum_version(base.checksum_version());
    next.set_position_limit(base.position_limit());
    next.set_movement_burst(base.movement_burst());
    next.set_dash_enabled(base.dash_enabled());
    for (const auto& entry : players)
        *next.add_players() = *entry.second;
    return next;
}
/** @brief Checks the existing room stream and common frame limits. */
bool validFrame(
    const RoomSnapshotStream& stream, const wire::RoomSnapshot& state
)
{
    return stream.roomId && stream.incarnation && stream.routeEpoch &&
           stream.sessionEpoch && stream.membershipEpoch &&
           state.room_id() == stream.roomId &&
           state.incarnation() == stream.incarnation &&
           static_cast<std::size_t>(state.players_size()) <=
               RoomSnapshotSync::maxMembers &&
           state.ByteSizeLong() <= RoomSnapshotSync::maxBytes;
}

/** @brief Indexes one bounded, committed tick for all of its
 * observers. */
class AoiFrame
{
public:
    explicit AoiFrame(const wire::RoomSnapshot& state)
    {
        m_membershipEpochs.reserve(state.players_size());
        for (const auto& player : state.players())
        {
            if (!player.member_epoch() || !m_index.insert(
                                              player.player_id(),
                                              {player.x(), player.y()}
                                          ))
            {
                m_valid = false;
                return;
            }
            m_membershipEpochs.push_back(player.member_epoch());
        }
    }

    /** @brief Finds the observer by its exact current membership and
     * substitutes durable member generations for index-local IDs.
     */
    std::optional<std::vector<room::AoiEntity>> view(
        std::uint64_t observer,
        std::uint64_t epoch,
        std::uint32_t radius
    ) const
    {
        if (!m_valid)
            return std::nullopt;
        const auto center = m_index.find(observer);
        if (!center || membershipEpoch(*center) != epoch)
            return std::nullopt;
        std::vector<room::AoiEntity> visible;
        m_index.query(center->position, radius, visible, observer);
        for (auto& entity : visible)
            entity.identity.generation = membershipEpoch(entity);
        return visible;
    }

private:
    std::uint64_t membershipEpoch(const room::AoiEntity& entity
    ) const noexcept
    {
        return m_membershipEpochs[entity.identity.generation - 1];
    }

    /// Spatial index and stable membership values share this frame's
    /// lifetime.
    room::AoiIndex m_index{16, RoomSnapshotSync::maxMembers};
    /// Slot order follows successful insertions into the immutable
    /// index.
    std::vector<std::uint64_t> m_membershipEpochs;
    bool m_valid{true};
};

void encodeAoiIdentity(
    const room::AoiEntity& source, wire::RoomAoiEntity& target
)
{
    target.set_player_id(source.identity.id);
    target.set_membership_epoch(source.identity.generation);
}

void encodeAoiEntity(
    const room::AoiEntity& source, wire::RoomAoiEntity& target
)
{
    encodeAoiIdentity(source, target);
    target.set_x(source.position.x);
    target.set_y(source.position.y);
}

void encodeAoiChange(
    const room::AoiChange& change, wire::RoomAoiChange& target
)
{
    switch (change.kind)
    {
    case room::AoiChangeKind::Enter:
        target.set_kind(wire::ROOM_AOI_ENTER);
        break;
    case room::AoiChangeKind::Update:
        target.set_kind(wire::ROOM_AOI_MOVE);
        break;
    case room::AoiChangeKind::Leave:
        target.set_kind(wire::ROOM_AOI_LEAVE);
        encodeAoiIdentity(change.entity, *target.mutable_entity());
        return;
    }
    encodeAoiEntity(change.entity, *target.mutable_entity());
}

} // namespace

struct RoomSnapshotSync::Entry
{
    /// Raw committed snapshot shared by readers of the same room
    /// tick.
    std::array<char, maxBytes> bytes;
    std::uint64_t room{0}, incarnation{0}, tick{0}, checksum{0};
    int size{0};
    /// Built only for AOI readers and released when this slot is
    /// replaced.
    std::unique_ptr<AoiFrame> aoi;

    bool read(wire::RoomSnapshot& state) const
    {
        return size && state.ParseFromArray(bytes.data(), size);
    }

    const AoiFrame* spatialFrame()
    {
        if (!aoi)
        {
            wire::RoomSnapshot state;
            if (!read(state))
                return nullptr;
            aoi = std::make_unique<AoiFrame>(state);
        }
        return aoi.get();
    }

    bool matches(const wire::RoomSnapshotVersion& version) const
    {
        return size && room == version.room_id() &&
               incarnation == version.incarnation() &&
               tick == version.snapshot_id() &&
               checksum == version.checksum();
    }
};

RoomSnapshotSync::RoomSnapshotSync() = default;
RoomSnapshotSync::~RoomSnapshotSync() = default;

RoomSnapshotSync::Entry*
RoomSnapshotSync::find(const wire::RoomSnapshotVersion& version
) noexcept
{
    if (m_history)
        for (std::size_t i = 0; i < historyEntries; ++i)
            if (m_history[i].matches(version))
                return &m_history[i];
    return nullptr;
}

RoomSnapshotSync::Entry* RoomSnapshotSync::remember(
    const wire::RoomSnapshotVersion& version,
    const wire::RoomSnapshot& state
)
{
    if (!m_history)
        m_history = std::make_unique<Entry[]>(historyEntries);
    auto& entry = m_history[m_next];
    entry.aoi.reset();
    entry.size = 0;
    const auto size = static_cast<int>(state.ByteSizeLong());
    if (!size || !state.SerializeToArray(entry.bytes.data(), size))
        return nullptr;
    entry.room = version.room_id();
    entry.incarnation = version.incarnation();
    entry.tick = version.snapshot_id();
    entry.checksum = version.checksum();
    entry.size = size;
    m_next = (m_next + 1) % historyEntries;
    return &entry;
}

std::optional<wire::RoomSnapshotUpdate> RoomSnapshotSync::update(
    const RoomSnapshotStream& stream,
    wire::RoomSnapshot state,
    const wire::RoomSnapshotSyncRequest& request
)
{
    if (!validFrame(stream, state))
        return std::nullopt;
    wire::RoomSnapshotUpdate full;
    const auto target = versionOf(state, stream);
    *full.mutable_target() = target;
    *full.mutable_full() = std::move(state);
    if (full.ByteSizeLong() > maxBytes)
        return std::nullopt;

    std::optional<wire::RoomSnapshotUpdate> delta;
    if (request.has_ack() && sameStream(request.ack(), stream) &&
        request.ack().snapshot_id() < target.snapshot_id())
    {
        const auto* baseline = find(request.ack());
        wire::RoomSnapshot base;
        if (baseline && baseline->read(base) &&
            base.position_limit() == full.full().position_limit() &&
            base.movement_burst() == full.full().movement_burst() &&
            base.dash_enabled() == full.full().dash_enabled() &&
            base.checksum_version() == full.full().checksum_version())
        {
            delta.emplace();
            *delta->mutable_target() = target;
            auto& patch = *delta->mutable_delta();
            *patch.mutable_baseline() = request.ack();
            diffPlayers(base, full.full(), patch);
            if (delta->ByteSizeLong() >= full.ByteSizeLong())
                delta.reset();
        }
    }
    if (!find(target))
        remember(target, full.full());
    if (delta)
        return delta;
    return full;
}

std::optional<wire::RoomAoiUpdate> RoomSnapshotSync::updateAoi(
    const RoomSnapshotStream& stream,
    const wire::RoomSnapshot& state,
    std::uint64_t observer,
    const wire::RoomAoiRequest& request
)
{
    const auto radius = request.radius();
    if (!observer || radius > maxAoiRadius ||
        !validFrame(stream, state))
        return std::nullopt;

    wire::RoomAoiUpdate update;
    auto& target = *update.mutable_target();
    *target.mutable_snapshot() = versionOf(state, stream);
    target.set_radius(radius);
    auto* retained = find(target.snapshot());
    std::unique_ptr<AoiFrame> fresh;
    if (!retained)
        fresh = std::make_unique<AoiFrame>(state);
    const auto* frame = retained ? retained->spatialFrame()
                                 : fresh.get();
    if (!frame)
        return std::nullopt;
    const auto visible = frame->view(
        observer,
        stream.membershipEpoch,
        radius
    );
    if (!visible)
        return std::nullopt;

    const auto& ack = request.ack();
    if (request.has_ack() && ack.has_snapshot() &&
        ack.radius() == radius &&
        sameStream(ack.snapshot(), stream) &&
        ack.snapshot().snapshot_id() <
            target.snapshot().snapshot_id())
    {
        auto* previous = find(ack.snapshot());
        const auto* baseline = previous ? previous->spatialFrame()
                                        : nullptr;
        if (baseline)
        {
            const auto before = baseline->view(
                observer,
                stream.membershipEpoch,
                radius
            );
            if (before)
            {
                auto& patch = *update.mutable_delta();
                *patch.mutable_baseline() = ack;
                for (const auto& change :
                     room::aoiChanges(*before, *visible))
                    encodeAoiChange(change, *patch.add_changes());
                if (update.ByteSizeLong() > maxBytes)
                    update.clear_delta();
            }
        }
    }
    if (!update.has_delta())
    {
        auto& full = *update.mutable_full();
        for (const auto& entity : *visible)
            encodeAoiEntity(entity, *full.add_entities());
        if (update.ByteSizeLong() > maxBytes)
            return std::nullopt;
    }

    // Complete the projection before replacing a slot also used as
    // the baseline.
    if (fresh)
        if (auto* entry = remember(target.snapshot(), state))
            entry->aoi = std::move(fresh);
    return update;
}

void RoomSnapshotReplica::bind(RoomSnapshotStream stream)
{
    if (m_stream != stream)
    {
        m_stream = stream;
        m_state.reset();
        m_needsFull = false;
    }
}

RoomSnapshotApply
RoomSnapshotReplica::apply(const wire::RoomSnapshotUpdate& update)
{
    const auto& target = update.target();
    if (!m_stream || !update.has_target() ||
        !sameStream(target, *m_stream) ||
        (m_state && target.snapshot_id() < m_state->tick()))
        return RoomSnapshotApply::Ignored;
    if (m_state && target.snapshot_id() == m_state->tick() &&
        target.checksum() == m_state->checksum() && !m_needsFull)
        return RoomSnapshotApply::Ignored;

    std::optional<wire::RoomSnapshot> candidate;
    if (update.ByteSizeLong() <= RoomSnapshotSync::maxBytes)
    {
        if (update.has_full())
            candidate = update.full();
        else if (update.has_delta() && m_state && !m_needsFull &&
                 update.delta().has_baseline() &&
                 sameStream(update.delta().baseline(), *m_stream) &&
                 sameSnapshot(*m_state, update.delta().baseline()) &&
                 target.snapshot_id() > m_state->tick())
            candidate = applyDelta(*m_state, target, update.delta());
    }
    if (!candidate || !sameSnapshot(*candidate, target) ||
        !checksumMatches(*candidate))
    {
        m_needsFull = true;
        return RoomSnapshotApply::NeedsFull;
    }
    m_state = std::move(*candidate);
    m_needsFull = false;
    return RoomSnapshotApply::Applied;
}

const wire::RoomSnapshot* RoomSnapshotReplica::state() const noexcept
{
    return m_state ? &*m_state : nullptr;
}

wire::RoomSnapshotSyncRequest RoomSnapshotReplica::request() const
{
    wire::RoomSnapshotSyncRequest request;
    if (m_stream && m_state && !m_needsFull)
        *request.mutable_ack() = versionOf(*m_state, *m_stream);
    return request;
}
} // namespace service::lobby
