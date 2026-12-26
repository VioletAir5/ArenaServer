from pathlib import Path
p=Path('services/lobby/src/RoomSnapshotSync.cpp')
s=p.read_text()
s=s.replace('#include "room/RoomActor.h"', '#include "room/Aoi.h"\n#include "room/RoomActor.h"',1)
anchor='} // namespace\n\nstruct RoomSnapshotSync::Entry'
part='''/** @brief Checks the existing room stream and common frame limits. */
bool validFrame(const RoomSnapshotStream& stream, const wire::RoomSnapshot& state)
{
    return stream.roomId && stream.incarnation && stream.routeEpoch &&
           stream.sessionEpoch && stream.membershipEpoch &&
           state.room_id() == stream.roomId &&
           state.incarnation() == stream.incarnation &&
           static_cast<std::size_t>(state.players_size()) <= RoomSnapshotSync::maxMembers &&
           state.ByteSizeLong() <= RoomSnapshotSync::maxBytes;
}

/** @brief Indexes one bounded, committed tick for all of its observers. */
class AoiFrame
{
public:
    explicit AoiFrame(const wire::RoomSnapshot& state)
    {
        m_membershipEpochs.reserve(state.players_size());
        for (const auto& player : state.players())
        {
            if (!player.member_epoch() ||
                !m_index.insert(player.player_id(), {player.x(), player.y()}))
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
    std::optional<std::vector<room::AoiEntity>>
    view(std::uint64_t observer, std::uint64_t epoch, std::uint32_t radius) const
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
    std::uint64_t membershipEpoch(const room::AoiEntity& entity) const noexcept
    {
        return m_membershipEpochs[entity.identity.generation - 1];
    }

    /// Spatial index and stable membership values share this frame's lifetime.
    room::AoiIndex m_index{16, RoomSnapshotSync::maxMembers};
    /// Slot order follows successful insertions into the immutable index.
    std::vector<std::uint64_t> m_membershipEpochs;
    bool m_valid{true};
};

void encodeAoiIdentity(const room::AoiEntity& source, wire::RoomAoiEntity& target)
{
    target.set_player_id(source.identity.id);
    target.set_membership_epoch(source.identity.generation);
}

void encodeAoiEntity(const room::AoiEntity& source, wire::RoomAoiEntity& target)
{
    encodeAoiIdentity(source, target);
    target.set_x(source.position.x);
    target.set_y(source.position.y);
}

void encodeAoiChange(const room::AoiChange& change, wire::RoomAoiChange& target)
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

'''
assert s.count(anchor)==1
s=s.replace(anchor,part+anchor)
anchor='''    int size{0};

    bool matches'''
assert s.count(anchor)==1
s=s.replace(anchor,'''    int size{0};
    /// Built only for AOI readers and released when this slot is replaced.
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

    bool matches''')
a=s.index('std::optional<wire::RoomSnapshotUpdate> RoomSnapshotSync::update(')
b=s.index('void RoomSnapshotReplica::bind(',a)
s=s[:a]+'''RoomSnapshotSync::Entry*
RoomSnapshotSync::find(const wire::RoomSnapshotVersion& version) noexcept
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
    if (!observer || radius > maxAoiRadius || !validFrame(stream, state))
        return std::nullopt;

    wire::RoomAoiUpdate update;
    auto& target = *update.mutable_target();
    *target.mutable_snapshot() = versionOf(state, stream);
    target.set_radius(radius);
    auto* retained = find(target.snapshot());
    std::unique_ptr<AoiFrame> fresh;
    if (!retained)
        fresh = std::make_unique<AoiFrame>(state);
    const auto* frame = retained ? retained->spatialFrame() : fresh.get();
    if (!frame)
        return std::nullopt;
    const auto visible = frame->view(observer, stream.membershipEpoch, radius);
    if (!visible)
        return std::nullopt;

    const auto& ack = request.ack();
    if (request.has_ack() && ack.has_snapshot() && ack.radius() == radius &&
        sameStream(ack.snapshot(), stream) &&
        ack.snapshot().snapshot_id() < target.snapshot().snapshot_id())
    {
        const auto* previous = find(ack.snapshot());
        const auto* baseline = previous ? const_cast<Entry*>(previous)->spatialFrame() : nullptr;
        if (baseline)
        {
            const auto before = baseline->view(observer, stream.membershipEpoch, radius);
            if (before)
            {
                auto& patch = *update.mutable_delta();
                *patch.mutable_baseline() = ack;
                for (const auto& change : room::aoiChanges(*before, *visible))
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

    // Complete the projection before replacing a slot also used as the baseline.
    if (fresh)
        if (auto* entry = remember(target.snapshot(), state))
            entry->aoi = std::move(fresh);
    return update;
}

'''+s[b:]
s=s.replace('        const auto* previous = find(ack.snapshot());\n        const auto* baseline = previous ? const_cast<Entry*>(previous)->spatialFrame() : nullptr;','        auto* previous = find(ack.snapshot());\n        const auto* baseline = previous ? previous->spatialFrame() : nullptr;')
p.write_text(s)
