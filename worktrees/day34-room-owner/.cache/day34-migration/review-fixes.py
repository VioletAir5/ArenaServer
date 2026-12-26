from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/RoomMigration.cpp'
s=p.read_text()
end=s.index('\n}',s.index('RoomMigration::RoomMigration('))+1
s=s[:end]+'''    // Root + image + optional handoff, two messages per pending input,
    // and one per receipt must fit the strict recovery node budget.
    if (limits.maxReceipts > itemLimit - 3 ||
        limits.maxInbox > (itemLimit - 3 - limits.maxReceipts) / 2)
        throw std::invalid_argument("room directory exceeds wire item budget");
'''+s[end:]
def once(old,new):
    global s
    assert s.count(old)==1, (old,s.count(old))
    s=s.replace(old,new)
once('                auto saved = std::make_shared<const RoomRouteRecord>(','''                const auto existing = out->m_rooms.lower_bound(RoomIdentity{record.identity.room, 0});
                if (existing != out->m_rooms.end() && existing->first.room == record.identity.room)
                    return std::unexpected(Error::Invalid);
                auto saved = std::make_shared<const RoomRouteRecord>(''')
once('                        if (next->size() >= m_limits.maxRooms)', '''                        const auto existing = next->m_rooms.lower_bound(RoomIdentity{id.room, 0});
                        if (existing != next->m_rooms.end() && existing->first.room == id.room)
                            return reject(Error::Conflict);
                        if (next->size() >= m_limits.maxRooms)''')
once('        std::size_t total = 0;', '''        std::size_t replayRecords = 0;
        for (const auto& [key, value] : base.m_durable->values)
            if (key.starts_with(replayPrefix)) ++replayRecords;
        for (const auto& [key, value] : writes)
            if (key.starts_with(replayPrefix))
            {
                const bool existed = base.m_durable->values.contains(key);
                if (value && !existed) ++replayRecords;
                else if (!value && existed) --replayRecords;
            }
        if (replayRecords > itemLimit) return std::unexpected(Error::Capacity);
        std::size_t total = 0;''')
once('''    const auto expected = candidate.m_planned->revision();
    if (acknowledged != expected || durable->revision != expected)
        return std::unexpected(Error::NotDurable);''','''    const auto expected = candidate.m_expected;
    const bool same = acknowledged == expected;
    const bool next = expected != maximum && acknowledged == expected + 1;
    if (durable->revision != acknowledged ||
        (candidate.m_mutations.empty() ? !(same || next) : !next))
        return std::unexpected(Error::NotDurable);''')
once('''    candidate.m_planned->m_durable = durable;
    return std::shared_ptr<const RoomDirectory>(
        std::move(candidate.m_planned)
    );''','''    auto published = std::move(candidate.m_planned);
    published->m_revision = acknowledged;
    published->m_durable = durable;
    return std::shared_ptr<const RoomDirectory>(std::move(published));''')
p.write_text(s)
p=root/'services/lobby/include/lobby/RoomMigration.h'
s=p.read_text().replace('A no-op retry must still match its already durable base revision.','A no-op can share one authority CAS at base + 1. Successful publication consumes the candidate; failure preserves it for revalidation.')
p.write_text(s)