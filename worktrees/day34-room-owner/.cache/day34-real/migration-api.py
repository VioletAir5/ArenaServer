from pathlib import Path
p=Path('shared/proto/lobby.proto');s=p.read_text();assert 'message MigrationRequest' not in s
s+='''
// Operations-only control: start acknowledges durable Prepare; status observes WAL facts.
message MigrationRequest {
  uint32 version = 1;
  uint64 room_id = 2;
  uint64 incarnation = 3;
  uint64 owner_epoch = 4;
  uint64 migration_id = 5;
  string target_node = 6;
}
message MigrationStatusRequest {
  uint32 version = 1;
  uint64 room_id = 2;
  uint64 incarnation = 3;
  uint64 migration_id = 4;
}
message MigrationReply {
  enum Phase { NONE = 0; PREPARING = 1; FREEZING = 2; FROZEN = 3; TRANSFERRED = 4; COMMITTED = 5; ABORTED = 6; }
  uint32 version = 1;
  uint64 room_id = 2;
  uint64 incarnation = 3;
  uint64 migration_id = 4;
  string owner = 5;
  uint64 owner_epoch = 6;
  Phase phase = 7;
  string source = 8;
  string target = 9;
  uint64 source_epoch = 10;
  uint64 target_epoch = 11;
  uint64 cutoff = 12;
  sint64 deadline_nanos = 13;
  uint64 physical_tick = 14;
  uint64 logical_tick = 15;
  uint64 checksum = 16;
  uint64 cursor = 17;
  uint64 committed_revision = 18;
}
''';p.write_text(s)
p=Path('services/lobby/include/lobby/LobbyService.h');s=p.read_text()
anchor='    /** @brief Fences admission and drains actual child/WAL work'
s=s.replace(anchor,'''    /** @brief Starts an operations-authorized handoff and returns durable Prepare. */
    Admission migrate(arena::lobby::MigrationRequest,arena::internal_rpc::Context,
        Completion<arena::lobby::MigrationReply>);
    /** @brief Reads immutable migration facts without changing room state. */
    Result<arena::lobby::MigrationReply> migrationStatus(arena::lobby::MigrationStatusRequest) const;
'''+anchor)
p.write_text(s)
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
anchor='RoomCoordinator::Config coordinatorConfig('
helper=r'''std::expected<arena::lobby::MigrationReply,rpc::Status> migrationView(
    const std::shared_ptr<const Snapshot>& snapshot, RoomIdentity identity, std::uint64_t migration)
{
    if (!snapshot || !snapshot->directory) return std::unexpected(rpc::UNAVAILABLE);
    const auto* route=snapshot->directory->find(identity);
    if (!route) return std::unexpected(rpc::NOT_FOUND);
    if (migration && (!route->handoff || route->handoff->id!=migration))
        return std::unexpected(rpc::CONFLICT);
    arena::lobby::MigrationReply reply;
    reply.set_version(1);reply.set_room_id(identity.room);reply.set_incarnation(identity.incarnation);
    reply.set_owner(route->owner);reply.set_owner_epoch(route->ownerEpoch);
    reply.set_physical_tick(route->image.tick);reply.set_logical_tick(route->image.logicalTick);
    reply.set_checksum(route->image.checksum);reply.set_cursor(route->image.cursor);
    reply.set_committed_revision(snapshot->revision);
    if (route->handoff)
    {
        const auto& handoff=*route->handoff;
        reply.set_migration_id(handoff.id);reply.set_source(handoff.source);reply.set_target(handoff.target);
        reply.set_source_epoch(handoff.sourceEpoch);reply.set_target_epoch(handoff.targetEpoch);
        reply.set_cutoff(handoff.cutoff);reply.set_deadline_nanos(handoff.deadline);
        reply.set_phase(static_cast<arena::lobby::MigrationReply::Phase>(static_cast<unsigned>(handoff.phase)+1));
    }
    return reply;
}

'''
assert anchor in s;s=s.replace(anchor,helper+anchor)
anchor='void LobbyService::stop() noexcept\n'
new=r'''LobbyService::Admission LobbyService::migrate(arena::lobby::MigrationRequest request,
    Context context,Completion<arena::lobby::MigrationReply> complete)
{
    if (!complete || request.version()!=1 || !request.room_id() || !request.incarnation() ||
        !request.owner_epoch() || !request.migration_id() || request.target_node().empty() ||
        request.target_node().size()>64 || request.GetReflection()->GetUnknownFields(request).field_count())
        return std::unexpected(rpc::INVALID_ARGUMENT);
    if (context.deadline<=Clock::now()) return std::unexpected(rpc::DEADLINE_EXCEEDED);
    const RoomIdentity room{request.room_id(),request.incarnation()};
    const auto migration=request.migration_id();
    return m_state->coordinator.startMigration(room,request.owner_epoch(),migration,
        std::move(*request.mutable_target_node()),context.deadline,
        [state=m_state,room,migration,complete=std::move(complete)](auto result) mutable
        {
            if (!result) complete(std::unexpected(result.error()));
            else complete(migrationView(state->authority.snapshot(),room,migration));
        });
}
LobbyService::Result<arena::lobby::MigrationReply> LobbyService::migrationStatus(
    arena::lobby::MigrationStatusRequest request) const
{
    if (request.version()!=1 || !request.room_id() || !request.incarnation() ||
        request.GetReflection()->GetUnknownFields(request).field_count())
        return std::unexpected(rpc::INVALID_ARGUMENT);
    return migrationView(m_state->authority.snapshot(),{request.room_id(),request.incarnation()},request.migration_id());
}
'''
assert anchor in s;s=s.replace(anchor,new+anchor)
p.write_text(s)
print('operations contract and immutable migration projections written')