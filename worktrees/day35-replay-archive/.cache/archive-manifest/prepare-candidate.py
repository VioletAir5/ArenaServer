from pathlib import Path
root=Path(__file__).resolve().parents[2]
s=(root/'services/lobby/src/RoomMigration.cpp').read_text()
s=s.replace('constexpr std::string_view metaKey =', 'constexpr std::string_view archivePrefix = "room-directory/archive/";\nconstexpr std::string_view metaKey =')
needle='std::string metadata(std::string_view boot)'
assert needle in s
helpers='''/** @brief Uses a separate bounded namespace without changing directory v2. */
std::string archiveKey(RoomIdentity id)
{
    return std::string(archivePrefix) + suffix(id);
}
bool validArchiveHead(const RoomArchiveHead& head)
{
    return identity(head.identity) && validImageProof(head.reference.digest) &&
           head.reference.group < 64 && head.archivedThrough > head.initialTick &&
           head.recordCount == head.archivedThrough - head.initialTick &&
           head.sourceBytes >= head.recordCount;
}
std::string encodeArchiveHead(const RoomArchiveHead& head)
{
    wire::DirectoryArchiveHead out;
    out.set_version(1);
    out.set_room_id(head.identity.room);
    out.set_incarnation(head.identity.incarnation);
    out.set_pack_digest(head.reference.digest);
    out.set_pack_group(head.reference.group);
    out.set_initial_tick(head.initialTick);
    out.set_archived_through(head.archivedThrough);
    out.set_record_count(head.recordCount);
    out.set_source_bytes(head.sourceBytes);
    return out.SerializeAsString();
}
bool decodeArchiveHead(std::string_view bytes, RoomArchiveHead& head)
{
    wire::DirectoryArchiveHead in;
    if (!parse(bytes, in) || in.version() != 1) return false;
    head = {{in.room_id(), in.incarnation()}, {in.pack_digest(), in.pack_group()},
            in.initial_tick(), in.archived_through(), in.record_count(), in.source_bytes()};
    return validArchiveHead(head);
}
'''
s=s.replace(needle,helpers+needle)
needle='''            else
                return std::unexpected(Error::Invalid);
        }
        if (any)'''
assert needle in s
s=s.replace(needle,'''            else if (key.starts_with(archivePrefix))
            {
                RoomArchiveHead head;
                if (!decodeArchiveHead(bytes, head) || key != archiveKey(head.identity))
                    return std::unexpected(Error::Invalid);
                if (out->m_archives.size() >= m_limits.maxRooms)
                    return std::unexpected(Error::Capacity);
                if (!out->m_archives.emplace(head.identity, std::move(head)).second)
                    return std::unexpected(Error::Invalid);
            }
            else
                return std::unexpected(Error::Invalid);
        }
        if (any)''',1)
needle='''        for (const auto& [id, room] : out->m_rooms)
        {
            auto& spans = extents[id];
            std::sort(spans.begin(), spans.end());
            auto end = room->initialTick;'''
assert needle in s
s=s.replace(needle,'''        for (const auto& [id, head] : out->m_archives)
        {
            const auto* room = out->find(id);
            if (!room || head.initialTick != room->initialTick ||
                head.archivedThrough >= room->image.tick)
                return std::unexpected(Error::Invalid);
        }
        for (const auto& [id, room] : out->m_rooms)
        {
            auto& spans = extents[id];
            std::sort(spans.begin(), spans.end());
            const auto* archived = out->archive(id);
            auto end = archived ? archived->archivedThrough : room->initialTick;''',1)
needle='''                    else if constexpr (std::is_same_v<T, RoomArchivePublish>)
                    {
                        return reject(Error::NotDurable);
                    }'''
assert needle in s
branch='''                    else if constexpr (std::is_same_v<T, RoomArchivePublish>)
                    {
                        if (!m_archiveStore || !c.receipt || !m_archiveStore->owns(*c.receipt))
                            return reject(Error::NotDurable);
                        if (!room) return reject(Error::NotFound);
                        const auto& pack = c.receipt->pack();
                        if (c.group >= pack.groups.size()) return reject(Error::Invalid);
                        const auto& group = pack.groups[c.group];
                        if (group.room != id.room || group.incarnation != id.incarnation ||
                            group.records.empty() || !group.firstTick || group.lastTick < group.firstTick ||
                            group.lastTick - group.firstTick >= 4096 ||
                            group.records.size() != group.lastTick - group.firstTick + 1)
                            return reject(Error::Invalid);
                        if (c.priorHead && (!validArchiveHead(*c.priorHead) ||
                            c.priorHead->identity != id || c.priorHead->initialTick != room->initialTick))
                            return reject(Error::Invalid);
                        const auto previous = c.priorHead ? std::optional(c.priorHead->reference) : std::nullopt;
                        const auto from = c.priorHead ? c.priorHead->archivedThrough : room->initialTick;
                        if (group.previous != previous) return reject(Error::Conflict);
                        if (from == maximum || group.firstTick != from + 1) return reject(Error::Invalid);
                        auto count = c.priorHead ? c.priorHead->recordCount : 0;
                        auto bytes = c.priorHead ? c.priorHead->sourceBytes : 0;
                        if (group.records.size() > maximum - count) return reject(Error::Exhausted);
                        count += group.records.size();
                        for (const auto& record : group.records)
                        {
                            const auto size = record.key.size() + record.value.size();
                            if (size > maximum - bytes) return reject(Error::Exhausted);
                            bytes += size;
                        }
                        RoomArchiveHead head{id, {pack.digest, c.group}, room->initialTick, group.lastTick, count, bytes};
                        if (!validArchiveHead(head)) return reject(Error::Invalid);
                        const auto current = next->m_archives.find(id);
                        // An exact repeated publication no longer has inline source keys.
                        if (current != next->m_archives.end() && current->second == head) return {};
                        if (current == next->m_archives.end() ? c.priorHead.has_value() :
                            (!c.priorHead || current->second != *c.priorHead))
                            return reject(Error::Conflict);
                        const auto* canonicalRoom = base.find(id);
                        if (!canonicalRoom || group.lastTick >= canonicalRoom->image.tick ||
                            group.lastTick >= room->image.tick)
                            return reject(Error::NotDurable);
                        for (std::size_t index = 0; index < group.records.size(); ++index)
                        {
                            const auto& record = group.records[index];
                            wire::DirectoryReplay extent;
                            if (record.tick != group.firstTick + index || record.key != replayKey(id, record.tick) ||
                                !parse(record.value, extent) || extent.version() != 2 ||
                                extent.room_id() != id.room || extent.incarnation() != id.incarnation ||
                                extent.first_tick() != record.tick || extent.last_tick() != record.tick ||
                                extent.payload().empty() || extent.payload().size() > m_limits.maxReplayBytes)
                                return reject(Error::Invalid);
                            // A durable file alone cannot promote a staged proposal into
                            // its first canonical record. The source must already be ACKed.
                            const auto canonical = base.m_durable->values.find(record.key);
                            if (canonical == base.m_durable->values.end()) return reject(Error::NotDurable);
                            if (canonical->second != record.value) return reject(Error::Conflict);
                            // Earlier commands may have removed or replaced a canonical
                            // key. Read their current overlay before planning deletion.
                            const auto changed = writes.find(record.key);
                            if (changed != writes.end() && (!changed->second || *changed->second != record.value))
                                return reject(Error::Conflict);
                        }
                        // All source checks precede this command's first mutation.
                        next->m_archives.insert_or_assign(id, head);
                        writes.insert_or_assign(archiveKey(id), encodeArchiveHead(head));
                        for (const auto& record : group.records) writes.insert_or_assign(record.key, std::nullopt);
                        return {};
                    }'''
s=s.replace(needle,branch,1)
(root/'.cache/archive-manifest/RoomMigration.candidate.cpp').write_text(s)
print('Prepared cache-only manifest implementation; product remains explicit RED branch')