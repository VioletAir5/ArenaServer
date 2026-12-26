from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'tests/lobby/AuthorityCodecTest.cpp'
s=p.read_text()
s=s.replace('[](auto& w) { w.set_version(2); },\n        CodecError::UnsupportedVersion','[](auto& w) { w.set_version(3); },\n        CodecError::UnsupportedVersion',1)
anchor='TEST_F(\n    AuthorityCodecTest,\n    RejectsWireNarrowingAndNonBooleanVarintsBeforeParsing\n)'
assert anchor in s
s=s.replace(anchor,'''TEST_F(AuthorityCodecTest, ReadsLegacyV1ButRequiresExplicitV2RoomOwnership)
{
    auto legacy = wireImage();
    ASSERT_EQ(legacy.version(), 2U);
    ASSERT_TRUE(legacy.has_distributed_rooms());
    EXPECT_FALSE(legacy.distributed_rooms());
    legacy.set_version(1);
    legacy.clear_distributed_rooms();
    auto decoded = decodeCoreCheckpoint(legacy.SerializeAsString());
    ASSERT_TRUE(decoded);
    EXPECT_FALSE(decoded->distributedRooms);
    EXPECT_EQ(decoded->rooms.actors, image().rooms.actors);
    auto upgraded = encodeCoreCheckpoint(*decoded);
    ASSERT_TRUE(upgraded);
    wire::CoreCheckpoint v2;
    ASSERT_TRUE(v2.ParseFromString(*upgraded));
    EXPECT_EQ(v2.version(), 2U);
    EXPECT_TRUE(v2.has_distributed_rooms());
    EXPECT_FALSE(v2.distributed_rooms());
    v2.clear_distributed_rooms();
    EXPECT_FALSE(decodeCoreCheckpoint(v2.SerializeAsString()));
    legacy.set_distributed_rooms(false);
    EXPECT_FALSE(decodeCoreCheckpoint(legacy.SerializeAsString()));
    v2.set_distributed_rooms(true);
    EXPECT_FALSE(decodeCoreCheckpoint(v2.SerializeAsString()));
}
TEST_F(AuthorityCodecTest, DistributedCoreKeepsPolicyAndLedgerWithoutDuplicateActors)
{
    auto value = image();
    const auto policy = value.rooms.policy;
    const auto ledger = value.rooms.metrics;
    value.distributedRooms = true;
    value.rooms.actors.clear();
    value.rooms.matches.clear();
    value.rooms.roomCounters.clear();
    value.rooms.unattributedCounters = ledger;
    auto encoded = encodeCoreCheckpoint(value);
    ASSERT_TRUE(encoded);
    auto decoded = decodeCoreCheckpoint(*encoded);
    ASSERT_TRUE(decoded);
    EXPECT_TRUE(decoded->distributedRooms);
    EXPECT_TRUE(decoded->rooms.actors.empty());
    EXPECT_TRUE(decoded->rooms.matches.empty());
    EXPECT_TRUE(decoded->rooms.roomCounters.empty());
    EXPECT_EQ(decoded->rooms.unattributedCounters.ticks, ledger.ticks);
    EXPECT_EQ(decoded->rooms.policy.actor, policy.actor);
    EXPECT_EQ(encodeCoreCheckpoint(*decoded), encoded);
    value.rooms.actors.push_back(image().rooms.actors[0]);
    EXPECT_FALSE(encodeCoreCheckpoint(value));
}

'''+anchor)
p.write_text(s)
p=root/'tests/lobby/LobbyAuthorityTest.cpp'
s=p.read_text()
old='''    login(7);
    const auto old = authority->snapshot();
    const auto current = binding(7);
    {
        std::lock_guard lock(syncMutex);'''
new='''    login(7);
    const auto current = binding(7);
    auto reserved = call([](auto& work, auto capture)
    {
        auto* pending = work.meta.add_pending_rooms();
        pending->set_room_id(55);
        pending->set_incarnation(1);
        pending->set_created_unix_ms(static_cast<std::uint64_t>(work.wallNow) * 1000);
        pending->set_deadline_nanos(10'000'000'000LL);
        work.meta.set_incarnation_high_water(1);
        capture(pong());
    });
    const auto created = service::room::RoomRuntime::create(RoomId{55}, 1, workerPolicy());
    ASSERT_TRUE(created);
    const auto value = workerImage(*created, 0);
    const RoomIdentity id{55, 1};
    const auto old = authority->snapshot();
    ASSERT_TRUE(old->roomImages.empty());
    {
        std::lock_guard lock(syncMutex);'''
assert old in s
s=s.replace(old,new,1)
old='''        [current](auto& candidate, auto capture)
        {
            if (!candidate.online->joinRoom(current, RoomId{55}))
                throw std::runtime_error("join failed");
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));'''
new='''        [current, id, value](auto& candidate, auto capture)
        {
            candidate.roomChanges.push_back(RoomCreate{id, "worker-a", value});
            candidate.meta.clear_pending_rooms();
            if (!candidate.online->joinRoom(current, RoomId{55}))
                throw std::runtime_error("join failed");
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));'''
assert old in s
s=s.replace(old,new,1)
old='''    EXPECT_EQ(result->committed->revision, old->revision + 1);
    EXPECT_EQ(
        result->committed->core.registry.entries.front()'''
new='''    EXPECT_EQ(result->committed->revision, old->revision + 1);
    EXPECT_TRUE(old->roomImages.empty());
    EXPECT_EQ(result->committed->roomImages.at(id)->actor, created->actor);
    EXPECT_NE(result->committed->directory, old->directory);
    EXPECT_EQ(result->committed->directory->revision(), result->committed->revision);
    EXPECT_TRUE(result->committed->core.rooms.actors.empty());
    EXPECT_EQ(
        result->committed->core.registry.entries.front()'''
assert old in s
s=s.replace(old,new,1)
s=s.replace('RoomIngressKind::Input, 0, std::move(*bytes)', '''commands[i].kind == service::room::RuntimeCommandKind::Ready ? RoomIngressKind::Ready :
                        commands[i].kind == service::room::RuntimeCommandKind::SettlementAck ? RoomIngressKind::Settlement : RoomIngressKind::Input,
                    0, std::move(*bytes)''')
p.write_text(s)
print('Updated schema compatibility and WAL-held worker publication tests')