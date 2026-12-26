from pathlib import Path
base=Path('.')
p=base/'services/lobby/include/lobby/RoomDirectory.h'
s=p.read_text()
s=s.replace('''/** @brief Is immutable after publication; it contains no actor or
 * live callbacks. */
struct RoomRouteRecord''','''/** @brief Fences ingress independently of retained actor history. */
enum class RoomRouteLifecycle : std::uint8_t
{
    Active,
    Closing,
    Retired
};
/** @brief Is immutable after publication; it contains no actor or
 * live callbacks. */
struct RoomRouteRecord''')
s=s.replace('''    std::optional<RoomHandoff> handoff;
    bool operator==(const RoomRouteRecord&) const = default;''','''    std::optional<RoomHandoff> handoff;
    /// Retired routes remain bounded fencing and archive anchors.
    RoomRouteLifecycle lifecycle{RoomRouteLifecycle::Active};
    bool operator==(const RoomRouteRecord&) const = default;''')
s=s.replace('''    std::size_t maxRooms{4096};''','''    /// Total retained routes, including Closing and Retired lifetimes.
    std::size_t maxRooms{4096};''')
s=s.replace('''    const RoomRouteRecord* find(RoomIdentity) const noexcept;''','''    const RoomRouteRecord* find(RoomIdentity) const noexcept;
    /** @brief Lists all retained identities, including retired lifetimes. */
    std::vector<RoomIdentity> ids() const;''')
p.write_text(s)
p=base/'services/lobby/include/lobby/RoomMigration.h'
s=p.read_text()
s=s.replace('''struct RoomPruneReceipts
{''','''/** @brief Fences new ingress using the exact committed worker image. */
struct RoomRetire
{
    RoomIdentity room;
    std::string owner;
    std::uint64_t epoch{0};
    std::uint64_t cursor{0};
    std::string fingerprint;
};
struct RoomPruneReceipts
{''')
s=s.replace('''    RoomAbort,
    RoomPruneReceipts>;''','''    RoomAbort,
    RoomRetire,
    RoomPruneReceipts>;''')
s=s.replace('''        mutations() const noexcept;

    private:''','''        mutations() const noexcept;
        /** @brief Borrows uncommitted values until this candidate is consumed
         * or destroyed. No mutable shared ownership escapes. */
        const RoomDirectory& planned() const noexcept;

    private:''')
p.write_text(s)
p=base/'services/lobby/src/RoomDirectory.cpp'
s=p.read_text()
a='''std::string
roomImageFingerprint'''
b='''std::vector<RoomIdentity> RoomDirectory::ids() const
{
    std::vector<RoomIdentity> out;
    out.reserve(m_rooms.size());
    for (const auto& [id, room] : m_rooms)
        out.push_back(id);
    return out;
}
std::string
roomImageFingerprint'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=base/'services/lobby/proto/lobby_state.proto'
s=p.read_text()
a='''    RoomCheckpoint rooms = 4;
}'''
b='''    RoomCheckpoint rooms = 4;
    optional bool distributed_rooms = 5;
}'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    DirectoryHandoff handoff = 13;
}'''
b='''    DirectoryHandoff handoff = 13;
    uint32 lifecycle = 14;
}'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=base/'services/lobby/src/RoomMigration.cpp'
s=p.read_text()
a='''    out.set_initial_tick(room.initialTick);'''
b=a+'''
    out.set_lifecycle(static_cast<unsigned>(room.lifecycle));'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    room.initialTick = in.initial_tick();'''
b=a+'''
    if (in.lifecycle() > static_cast<unsigned>(RoomRouteLifecycle::Retired))
        return false;
    room.lifecycle = static_cast<RoomRouteLifecycle>(in.lifecycle());'''
assert s.count(a)==1
s=s.replace(a,b)
a='''        room.receipts.size() > limits.maxReceipts ||
        room.nextSequence - room.image.cursor - 1 !='''
b='''        room.receipts.size() > limits.maxReceipts ||
        static_cast<unsigned>(room.lifecycle) > static_cast<unsigned>(RoomRouteLifecycle::Retired) ||
        (room.lifecycle == RoomRouteLifecycle::Retired && !room.inbox.empty()) ||
        room.nextSequence - room.image.cursor - 1 !='''
assert s.count(a)==1
s=s.replace(a,b)
a='''RoomMigration::RoomMigration(
'''
b='''const RoomDirectory& RoomMigration::Candidate::planned() const noexcept
{
    return *m_planned;
}
RoomMigration::RoomMigration(
'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                const auto existing = out->m_rooms.lower_bound(
                    RoomIdentity{record.identity.room, 0}
                );
                if (existing != out->m_rooms.end() &&
                    existing->first.room == record.identity.room)
                    return std::unexpected(Error::Invalid);'''
b='''                if (record.lifecycle != RoomRouteLifecycle::Retired)
                    for (auto existing = out->m_rooms.lower_bound(RoomIdentity{record.identity.room, 0});
                         existing != out->m_rooms.end() && existing->first.room == record.identity.room;
                         ++existing)
                        if (existing->second->lifecycle != RoomRouteLifecycle::Retired)
                            return std::unexpected(Error::Invalid);'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    if (commands.empty() || commands.size() > m_limits.maxCommands ||'''
b='''    if (commands.size() > m_limits.maxCommands ||'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                            return room->owner == c.owner &&
                                           room->ownerEpoch == 1 &&'''
b='''                            return room->lifecycle == RoomRouteLifecycle::Active &&
                                           room->owner == c.owner &&
                                           room->ownerEpoch == 1 &&'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                        const auto
                            existing = next->m_rooms.lower_bound(
                                RoomIdentity{id.room, 0}
                            );
                        if (existing != next->m_rooms.end() &&
                            existing->first.room == id.room)
                            return reject(Error::Conflict);'''
b='''                        for (auto existing = next->m_rooms.lower_bound(RoomIdentity{id.room, 0});
                             existing != next->m_rooms.end() && existing->first.room == id.room;
                             ++existing)
                            if (existing->second->lifecycle != RoomRouteLifecycle::Retired)
                                return reject(Error::Conflict);'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                            if (c.epoch != room->ownerEpoch)
                                return reject(Error::StaleEpoch);
                            if (!validOperation('''
b='''                            if (c.epoch != room->ownerEpoch)
                                return reject(Error::StaleEpoch);
                            if (room->lifecycle == RoomRouteLifecycle::Retired ||
                                (room->lifecycle == RoomRouteLifecycle::Closing &&
                                 c.operation.kind != RoomIngressKind::Tick))
                                return reject(Error::Phase);
                            if (!validOperation('''
assert s.count(a)==1
s=s.replace(a,b)
a='''                            if (!validImage(c.image, m_limits))
                                return reject(Error::Invalid);
                            if (c.image == room->image)'''
b='''                            if (room->lifecycle == RoomRouteLifecycle::Retired)
                                return reject(Error::Phase);
                            if (!validImage(c.image, m_limits))
                                return reject(Error::Invalid);
                            if (c.image == room->image)'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                            if (!c.migration || !label(c.target))
                                return reject(Error::Invalid);'''
b='''                            if (room->lifecycle != RoomRouteLifecycle::Active)
                                return reject(Error::Phase);
                            if (!c.migration || !label(c.target))
                                return reject(Error::Invalid);'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                        else if constexpr (
                            std::is_same_v<T, RoomPruneReceipts>
                        )'''
b='''                        else if constexpr (std::is_same_v<T, RoomRetire>)
                        {
                            if (c.owner != room->owner || c.epoch != room->ownerEpoch)
                                return reject(Error::StaleEpoch);
                            if (c.cursor != room->image.cursor ||
                                c.fingerprint != roomImageFingerprint(id, room->image))
                                return reject(Error::Conflict);
                            if (room->handoff && !terminal(room->handoff->phase))
                                return reject(Error::Phase);
                            room->lifecycle = room->inbox.empty() ? RoomRouteLifecycle::Retired
                                                                 : RoomRouteLifecycle::Closing;
                            return {};
                        }
                        else if constexpr (
                            std::is_same_v<T, RoomPruneReceipts>
                        )'''
assert s.count(a)==1
s=s.replace(a,b)
a='''                        else
                        {
                            if (!room->handoff ||'''
b='''                        else
                        {
                            if (room->lifecycle != RoomRouteLifecycle::Active)
                                return reject(Error::Phase);
                            if (!room->handoff ||'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)