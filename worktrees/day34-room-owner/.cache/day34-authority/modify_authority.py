from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp'
s=p.read_text()
s=s.replace('#include "lobby/ReplayArchive.h"', '#include "lobby/ReplayArchive.h"\n#include "lobby/LegacyRoomImport.h"\n#include "room/RoomWire.h"')
s=s.replace('std::shared_ptr<const Snapshot> snapshot;\n        std::vector<std::shared_ptr<Job>> jobs;', 'std::shared_ptr<Snapshot> snapshot;\n        std::optional<RoomMigration::Candidate> directoryCandidate;\n        std::vector<std::shared_ptr<Job>> jobs;')
s=s.replace('    std::vector<SessionBinding> revoked;\n};', '    std::vector<SessionBinding> revoked;\n    std::optional<RoomMigration::Candidate> directoryCandidate;\n};',1)
s=s.replace('    std::shared_ptr<Auxiliary> auxiliary\n)', '    std::shared_ptr<Auxiliary> auxiliary, std::shared_ptr<const Snapshot> source\n)')
s=s.replace('    , meta(m_aux->meta)', '    , base(std::move(source))\n    , meta(m_aux->meta)',1)
s=s.replace('    rooms.reset();\n', '',1)
s=s.replace('        , config(std::move(configured))\n        , tickTimer(owner)', '        , config(std::move(configured))\n        , migration(config.directoryLimits, config.bootId)\n        , tickTimer(owner)')
s=s.replace('        const Snapshot* source,\n', '        std::shared_ptr<const Snapshot> source,\n',1)
s=s.replace('            new WorkingState(aux)', '            new WorkingState(aux, source)',1)
start=s.index('        auto roomConfig = config.rooms;')
end=s.index('        return candidate;',start)
s=s[:start]+'''        candidate->legacyRooms = source ? source->core.rooms
            : emptyLegacy(config.rooms, candidate->now);
        normalizeLegacy(candidate->legacyRooms);
        if (!splitLegacyRooms(candidate->legacyRooms))
            throw std::invalid_argument("invalid passive legacy room checkpoint");
'''+s[end:]
s=s.replace('working(source.get(), &frozen)', 'working(source, &frozen)')
s=s.replace('working(result.get(), candidate.m_aux.get())', 'working(result, candidate.m_aux.get())')
s=s.replace('working(snapshot.get())', 'working(snapshot)')
s=s.replace('        if (!current.core.rooms.actors.empty() ||\n            current.core.queue.metrics.queued)', '        if (current.core.queue.metrics.queued)')
start=s.index('        const auto rooms = candidate.rooms->checkpoint();')
end=s.index('        auto* settlements',start)
s=s[:start]+s[end:]
s=s.replace('                    rooms->matches.begin(),\n                    rooms->matches.end(),', '                    candidate.legacyRooms.matches.begin(),\n                    candidate.legacyRooms.matches.end(),',1)
# Retain a result until BOTH legacy and distributed representations are absent.
needle='''                ))
                settlements->DeleteSubrange(index, 1);'''
replacement='''                ) && !hasDistributedMatch(candidate.base->roomImages, delivery.match_id()))
                settlements->DeleteSubrange(index, 1);'''
assert needle in s
s=s.replace(needle,replacement,1)
start=s.index('            bool hosted = false;\n',s.index('    void advance('))
end=s.index('    std::shared_ptr<Snapshot> freeze(',start)
s=s[:start]+'''            const auto used = candidate.legacyRooms.actors.size() +
                candidate.base->roomImages.size() + candidate.meta.pending_rooms_size();
            const auto now = nanos(candidate.now);
            if (!room || used >= config.rooms.maxRooms ||
                candidate.meta.incarnation_high_water() == UINT64_MAX || now < 0 ||
                now > std::numeric_limits<std::int64_t>::max() - 10'000'000'000LL)
            {
                if (room)
                    candidate.online->finishMatch(room->roomId, room->matchId);
                candidate.queue->release(pair.first.matchId, candidate.now);
                continue;
            }
            auto* pending = candidate.meta.add_pending_rooms();
            pending->set_room_id(room->roomId.value());
            pending->set_incarnation(candidate.meta.incarnation_high_water() + 1);
            candidate.meta.set_incarnation_high_water(pending->incarnation());
            pending->set_match_id(room->matchId);
            pending->set_created_unix_ms(std::max<std::uint64_t>(1,
                static_cast<std::uint64_t>(candidate.wallNow) * 1000));
            pending->set_deadline_nanos(now + 10'000'000'000LL);
            // The existing active assignment is its durable pin. Only the
            // remote create result or bounded abort may call queue.release().
        }
    }
'''+s[end:]
start=s.index('        auto rooms = candidate.rooms->checkpoint();',s.index('    std::shared_ptr<Snapshot> freeze('))
end=s.index('        result->meta = candidate.meta;',start)
s=s[:start]+'''        normalizeLegacy(candidate.legacyRooms);
        result->core.rooms = candidate.legacyRooms;
        result->core.distributedRooms = result->core.rooms.actors.empty();
        const auto baseDirectory = candidate.base ? candidate.base->directory : initialDirectory;
        auto planned = migration.plan(*baseDirectory, candidate.roomChanges, nanos(candidate.now));
        if (!planned)
            throw std::invalid_argument("room directory candidate rejected");
        result->directory = baseDirectory; // Bound to the actual synced directory after ACK.
        result->roomImages = projectImages(planned->planned(), candidate.base.get());
        candidate.m_aux->directoryCandidate.emplace(std::move(*planned));
'''+s[end:]
# A room projection can retain the settlement after leaving the passive legacy set.
s=s.replace('''                            )
                        ))
                        throw std::invalid_argument(
                            "unacknowledged settlement intent cannot "''','''                            )
                        ) || hasDistributedMatch(result->roomImages, delivery.match_id()))
                        throw std::invalid_argument(
                            "unacknowledged settlement intent cannot "''',1)
start=s.index('        mutations.reserve(',s.index('    std::vector<AtomicJournal::Mutation>\n    encode('))
end=s.index('        return mutations;',start)
s=s[:start]+'''        const auto& changes = candidate->m_aux->directoryCandidate->mutations();
        mutations.reserve(changes.size() + 2);
        mutations.push_back({std::string(coreKey), std::move(*core)});
        mutations.push_back({std::string(metadataKey), std::move(metadata)});
        mutations.insert(mutations.end(), changes.begin(), changes.end());
'''+s[end:]
s=s.replace('            batch->snapshot = next;\n            batch->jobs', '            batch->snapshot = next;\n            batch->directoryCandidate = std::move(candidate->m_aux->directoryCandidate);\n            batch->jobs',1)
s=s.replace('                batch->snapshot = snapshot;\n                batch->bootstrap', '                batch->snapshot = snapshot;\n                batch->directoryCandidate = std::move(candidate->m_aux->directoryCandidate);\n                batch->bootstrap',1)
start=s.index('                    if (batch->bootstrap && !self->stopping.load())')
end=s.index('                    self->published.store(',start)
s=s[:start]+'''                    auto directory = self->migration.publish(
                        std::move(*batch->directoryCandidate), *self->store, *result);
                    if (!directory)
                    {
                        self->failJobs(batch->jobs, Error::OutcomeUnknown);
                        self->fail();
                        return;
                    }
                    batch->snapshot->directory = std::move(*directory);
'''+s[end:]
s=s.replace('''        const auto accepted = store->commit(
            batch->snapshot->revision - 1,''','''        if (batch->bootstrap && !stopping.load())
            armTick(); // Allocate the initial timer before journal admission.
        const auto accepted = store->commit(
            batch->snapshot->revision - 1,''',1)
s=s.replace('''            const auto durable = store->snapshot();
            if (durable->values.empty())''','''            const auto durable = store->snapshot();
            auto directory = migration.load(*store);
            if (!directory)
                throw std::invalid_argument("room directory recovery failed");
            initialDirectory = *directory;
            if (durable->values.empty())''',1)
s=s.replace('''            snapshot->core = std::move(*decoded);
            if (!validMetadata''','''            snapshot->core = std::move(*decoded);
            snapshot->directory = *directory;
            snapshot->roomImages = projectImages(**directory, nullptr);
            if (!validMetadata''',1)
s=s.replace('    const Config config;\n', '    const Config config;\n    RoomMigration migration;\n    std::shared_ptr<const RoomDirectory> initialDirectory;\n',1)
p.write_text(s)
# Codec v2 retains explicit migration mode, with v1 decode only.
p=root/'services/lobby/src/AuthorityCodec.cpp';s=p.read_text();start=s.index('wire::CoreCheckpoint encodeCore(');end=s.index('wire::TickEnvelope encodeTick(',start)
s=s[:start]+'''wire::CoreCheckpoint encodeCore(const CoreCheckpoint& v)
{
    wire::CoreCheckpoint w;
    Budget budget;
    w.set_version(2);
    w.set_distributed_rooms(v.distributedRooms);
    if (v.distributedRooms)
        require(v.rooms.actors.empty() && v.rooms.matches.empty() && v.rooms.roomCounters.empty());
    encode(v.registry, w.mutable_registry(), budget);
    encode(v.queue, w.mutable_queue(), budget);
    encode(v.rooms, w.mutable_rooms(), budget);
    return w;
}
CoreCheckpoint decodeCore(const wire::CoreCheckpoint& w)
{
    if (w.version() != 1 && w.version() != 2)
        throw Rejected{CodecError::UnsupportedVersion};
    require(w.has_registry() && w.has_queue() && w.has_rooms());
    require(w.version() == 1 ? !w.has_distributed_rooms() : w.has_distributed_rooms());
    Budget budget;
    CoreCheckpoint value{
        decode(w.registry(), budget), decode(w.queue(), budget), decode(w.rooms(), budget),
        w.version() == 2 && w.distributed_rooms()};
    if (value.distributedRooms)
        require(value.rooms.actors.empty() && value.rooms.matches.empty() && value.rooms.roomCounters.empty());
    return value;
}
'''+s[end:];p.write_text(s)
print('Authority production local RoomService path removed; helpers/validators/tests next')