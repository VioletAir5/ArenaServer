from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/src/LobbyAuthority.cpp')
s=p.read_text()
needle='''        result->roomImages = projectImages(planned->planned(), candidate.base.get());
        candidate.m_aux->directoryCandidate'''
replacement=r'''        result->roomImages = projectImages(planned->planned(), candidate.base.get());
        if (previous)
        {
            for (const auto& [id, image] : result->roomImages)
            {
                if (previous->roomImages.contains(id))
                    continue;
                const auto legacy = std::find_if(previous->core.rooms.actors.begin(), previous->core.rooms.actors.end(),
                    [&](const auto& actor) { return actor.roomId.value() == id.room && actor.incarnation == id.incarnation; });
                if (legacy != previous->core.rooms.actors.end())
                {
                    auto values = previous->core.rooms;
                    normalizeLegacy(values);
                    auto imported = splitLegacyRooms(values);
                    if (!imported)
                        throw std::invalid_argument("legacy adoption source is invalid");
                    const auto expected = std::find_if(imported->images.begin(), imported->images.end(),
                        [&](const auto& value) { return value.actor.roomId.value() == id.room && value.actor.incarnation == id.incarnation; });
                    const auto bytes = expected == imported->images.end()
                        ? std::expected<std::string, service::room::wire::CodecError>(std::unexpected(service::room::wire::CodecError::Invalid))
                        : service::room::wire::encodeImage(*expected);
                    if (!bytes || *bytes != planned->planned().find(id)->image.checkpoint)
                        throw std::invalid_argument("worker adoption changed a committed legacy value");
                }
                else
                {
                    const auto reservation = std::find_if(previous->meta.pending_rooms().begin(), previous->meta.pending_rooms().end(),
                        [&](const auto& pending) { return pending.room_id() == id.room && pending.incarnation() == id.incarnation; });
                    if (reservation == previous->meta.pending_rooms().end() || reservation->deadline_nanos() <= nanos(candidate.now) ||
                        (image->managed ? image->managed->allocation.matchId != reservation->match_id() ||
                            image->managed->createdUnixMs != reservation->created_unix_ms() : reservation->match_id() != 0))
                        throw std::invalid_argument("worker create has no live durable reservation");
                }
            }
            for (const auto& actor : previous->core.rooms.actors)
                if (std::none_of(result->core.rooms.actors.begin(), result->core.rooms.actors.end(),
                        [&](const auto& retained) { return retained.roomId == actor.roomId; }) &&
                    !planned->planned().find({actor.roomId.value(), actor.incarnation}))
                    throw std::invalid_argument("legacy room removed before worker adoption");
        }
        candidate.m_aux->directoryCandidate'''
assert needle in s;s=s.replace(needle,replacement,1)
needle='''            for (const auto& receipt : old.receipts())'''
replacement=r'''            for (const auto& pending : result->meta.pending_rooms())
            {
                const auto prior = std::find_if(old.pending_rooms().begin(), old.pending_rooms().end(),
                    [&](const auto& value) { return value.room_id() == pending.room_id(); });
                if (prior != old.pending_rooms().end() && prior->incarnation() == pending.incarnation())
                {
                    if (prior->SerializeAsString() != pending.SerializeAsString())
                        throw std::invalid_argument("pending room budget or identity was renewed");
                }
                else if (pending.incarnation() <= old.incarnation_high_water() ||
                         pending.deadline_nanos() <= nanos(candidate.now) ||
                         static_cast<std::uint64_t>(pending.deadline_nanos()) -
                             static_cast<std::uint64_t>(nanos(candidate.now)) > 10'000'000'000ULL ||
                         (prior != old.pending_rooms().end() && prior->deadline_nanos() > nanos(candidate.now)))
                    throw std::invalid_argument("invalid new room reservation");
            }
            for (const auto& receipt : old.receipts())'''
assert needle in s;s=s.replace(needle,replacement,1)
# Do not retire an uncommitted match or leave a player bound to a tombstone.
needle='''                addRetiredCounters(candidate.legacyRooms.unattributedCounters, decodeProjection(id, final->image)->counters);'''
replacement=r'''            {
                const auto image = decodeProjection(id, final->image);
                if (image->managed)
                {
                    if (image->managed->phase != service::room::RuntimePhase::Finished ||
                        std::any_of(result->core.registry.rooms.begin(), result->core.registry.rooms.end(),
                            [&](const auto& room) { return room.roomId.value() == id.room; }))
                        throw std::invalid_argument("managed room retired before membership release");
                }
                else if (std::any_of(result->core.registry.entries.begin(), result->core.registry.entries.end(),
                    [&](const auto& entry) { return entry.snapshot.roomId && entry.snapshot.roomId->value() == id.room; }))
                    throw std::invalid_argument("manual room retired with bound players");
                addRetiredCounters(candidate.legacyRooms.unattributedCounters, image->counters);
            }'''
assert needle in s;s=s.replace(needle,replacement,1)
p.write_text(s)
print('Reservation/adoption provenance and no-dangling retirement invariants written')