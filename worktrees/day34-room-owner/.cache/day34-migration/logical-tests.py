from pathlib import Path
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text()
assert s.count('#include "lobby_state.pb.h"') == 1
s=s.replace('#include "lobby_state.pb.h"', '#include "lobby_state.pb.h"\n#include "room/RoomRuntime.h"\n#include "room/RoomWire.h"')
assert s.count('const RoomIdentity key{7, 19};') == 1
s=s.replace('const RoomIdentity key{7, 19};', 'RoomIdentity key{7, 19};')
assert s.count('return "room-directory/room/7/19";') == 1
s=s.replace('return "room-directory/room/7/19";', 'return "room-directory/room/" + std::to_string(key.room) + "/" +\n               std::to_string(key.incarnation);')
end='} // namespace\n'
s=s.rstrip()+chr(10)
assert s.endswith(end)
s=s[:-len(end)]
s += r'''
namespace runtime = service::room;
namespace roomWire = service::room::wire;

class RuntimeRoomMigrationTest : public RoomMigrationTest
{
protected:
    std::optional<runtime::RuntimeImage> live;

    static runtime::RuntimeAuthorization authorization(std::uint64_t player)
    {
        return {{runtime::PlayerId{player}, runtime::SessionId{player + 10}, player + 99},
                player + 20, player + 1000, true};
    }
    runtime::RuntimeCommand command(runtime::RuntimeCommandKind kind, std::uint64_t player = 1)
    {
        runtime::RuntimeCommand out;
        out.kind = kind;
        out.caller = authorization(player);
        out.incarnation = key.incarnation;
        out.matchId = 101;
        return out;
    }
    runtime::RuntimeCutoff cutoff()
    {
        return {{authorization(1), authorization(2)},
                {authorization(1), authorization(2)}, {},
                static_cast<std::int64_t>((live->logicalCutoff + 1) * 50'000'000),
                1'700'000'000'000 + live->logicalCutoff * 50};
    }
    RoomWorkerImage workerImage(const runtime::RuntimeImage& source, std::uint64_t cursor)
    {
        const auto bytes = roomWire::encodeImage(source);
        if (!bytes)
            throw std::runtime_error("runtime image encoding rejected");
        return {source.actor.tick, source.actor.checksum, cursor, *bytes,
                source.logicalCutoff};
    }
    void initialize(std::uint64_t duration = 2)
    {
        key.room = (std::uint64_t{1} << 63) | 101;
        runtime::RuntimePolicy policy;
        policy.battleDurationTicks = duration;
        auto created = runtime::RoomRuntime::create(
            runtime::RoomId{key.room}, key.incarnation, policy,
            runtime::RuntimeAllocation{101, {authorization(1).member, authorization(2).member},
                                       {1000, 2000}},
            1'700'000'000'000);
        if (!created)
            throw std::runtime_error("managed runtime creation rejected");
        live = std::move(*created);
        commit({RoomCreate{key, "source", workerImage(*live, 0)}});
    }
    runtime::RuntimeProposal advance(runtime::RuntimeCutoff cut)
    {
        const auto logical = live->logicalCutoff + 1;
        auto cursor = room().image.cursor;
        std::vector<RoomDirectoryCommand> accepted;
        std::vector<RoomAppliedReply> replies;
        for (std::size_t i = 0; i < cut.commands.size(); ++i)
        {
            const auto bytes = roomWire::encodeCommand(cut.commands[i]);
            if (!bytes)
                throw std::runtime_error("runtime command encoding rejected");
            const auto kind = cut.commands[i].kind == runtime::RuntimeCommandKind::Ready
                                  ? RoomIngressKind::Ready : RoomIngressKind::Settlement;
            accepted.push_back(RoomAccept{key, room().ownerEpoch,
                {"command/" + std::to_string(logical) + "/" + std::to_string(i), kind, 0, *bytes}});
            replies.push_back({++cursor, {}});
        }
        auto context = cut;
        context.commands.clear();
        const auto bytes = roomWire::encodeCutoff(context);
        if (!bytes)
            throw std::runtime_error("runtime cutoff encoding rejected");
        accepted.push_back(RoomAccept{key, room().ownerEpoch,
            {"tick/" + std::to_string(logical), RoomIngressKind::Tick, logical, *bytes}});
        replies.push_back({++cursor, {}});
        commit(std::move(accepted), cut.nowNanos);

        auto proposal = runtime::RoomRuntime::step(*live, cut);
        if (!proposal)
            throw std::runtime_error("real runtime cutoff rejected");
        for (std::size_t i = 0; i < proposal->results.size(); ++i)
            replies[i].response = proposal->results[i].error
                ? "error/" + std::to_string(static_cast<int>(*proposal->results[i].error)) : "ok";
        std::optional<RoomReplayExtent> extent;
        if (proposal->replay)
        {
            const auto encoded = roomWire::encodeTick(*proposal->replay);
            if (!encoded)
                throw std::runtime_error("real replay encoding rejected");
            const auto replayed = runtime::RoomActor::replay(
                {live->policy.actor, live->actor, {*proposal->replay}});
            if (!replayed || replayed->snapshot != proposal->image.actor)
                throw std::runtime_error("real cutoff replay diverged");
            extent = RoomReplayExtent{proposal->replay->tick, proposal->replay->tick, *encoded};
        }
        commit({RoomApply{key, room().owner, room().ownerEpoch,
                         workerImage(proposal->image, cursor), std::move(replies), std::move(extent)}},
               cut.nowNanos);
        live = proposal->image;
        return std::move(*proposal);
    }
    void enterPlaying()
    {
        auto cut = cutoff();
        auto first = command(runtime::RuntimeCommandKind::Ready, 1);
        auto second = command(runtime::RuntimeCommandKind::Ready, 2);
        first.ready = second.ready = true;
        cut.commands = {first, second};
        advance(std::move(cut));
        if (live->managed->phase != runtime::RuntimePhase::Ready)
            throw std::runtime_error("ready phase skipped");
        advance(cutoff());
        if (live->managed->phase != runtime::RuntimePhase::Playing)
            throw std::runtime_error("playing phase missing");
    }
    void restoreRuntime()
    {
        reopen();
        const auto decoded = roomWire::decodeImage(room().image.checkpoint);
        if (!decoded || !runtime::RoomRuntime::validate(*decoded))
            throw std::runtime_error("recovered worker image invalid");
        EXPECT_EQ(decoded->logicalCutoff, room().image.logicalTick);
        EXPECT_EQ(decoded->actor.tick, room().image.tick);
        EXPECT_EQ(decoded->actor.checksum, room().image.checksum);
        live = *decoded;
    }
};

TEST_F(RuntimeRoomMigrationTest, SettlingFinishedAndExpiryConsumeCutoffsWithoutInventingReplay)
{
    initialize();
    enterPlaying();
    auto cut = cutoff();
    auto move = command(runtime::RuntimeCommandKind::Input);
    move.sequence = 1;
    move.dx = 1;
    cut.commands = {move};
    const auto ended = advance(std::move(cut));
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Settling);
    ASSERT_TRUE(ended.replay);
    const auto frozen = live->actor;
    const auto physical = frozen.tick;
    const auto beforeQuery = room().image.cursor;

    cut = cutoff();
    cut.commands = {command(runtime::RuntimeCommandKind::Status),
                    command(runtime::RuntimeCommandKind::Settlement)};
    const auto queried = advance(std::move(cut));
    EXPECT_FALSE(queried.replay);
    ASSERT_EQ(queried.results.size(), 2u);
    EXPECT_FALSE(queried.results[0].error);
    EXPECT_EQ(queried.results[1].error, runtime::RuntimeError::Unavailable);
    EXPECT_EQ(room().image.cursor, beforeQuery + 3);
    EXPECT_EQ(live->actor, frozen);
    EXPECT_EQ(room().admittedTick, live->logicalCutoff);
    restoreRuntime();

    cut = cutoff();
    runtime::RuntimeCommand ack;
    ack.kind = runtime::RuntimeCommandKind::SettlementAck;
    ack.matchId = 101;
    ack.committed = true;
    cut.commands = {ack};
    const auto finished = advance(std::move(cut));
    EXPECT_FALSE(finished.replay);
    EXPECT_TRUE(finished.releaseMembership);
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Finished);
    EXPECT_EQ(live->actor, frozen);

    cut = cutoff();
    cut.commands = {command(runtime::RuntimeCommandKind::Settlement)};
    const auto result = advance(std::move(cut));
    ASSERT_EQ(result.results.size(), 1u);
    EXPECT_FALSE(result.results[0].error);
    EXPECT_FALSE(result.replay);
    cut = cutoff();
    cut.nowNanos = *live->managed->expiresAtNanos;
    const auto expired = advance(std::move(cut));
    EXPECT_TRUE(expired.retire);
    EXPECT_FALSE(expired.replay);
    EXPECT_EQ(live->actor.tick, physical);
    EXPECT_GT(live->logicalCutoff, physical);
    const auto saved = room();
    restoreRuntime();
    EXPECT_EQ(room(), saved);
    for (const auto& [id, receipt] : room().receipts)
        EXPECT_TRUE(receipt.applied) << id;
    std::size_t extents = 0;
    for (const auto& [name, bytes] : store->snapshot()->values)
        if (name.starts_with("room-directory/replay/"))
        {
            arena::lobby_state::DirectoryReplay extent;
            ASSERT_TRUE(extent.ParseFromString(bytes));
            const auto record = roomWire::decodeTick(extent.payload());
            ASSERT_TRUE(record);
            EXPECT_EQ(record->tick, ++extents);
            EXPECT_EQ(extent.first_tick(), record->tick);
            EXPECT_EQ(extent.last_tick(), record->tick);
        }
    EXPECT_EQ(extents, physical);
}

TEST_F(RuntimeRoomMigrationTest, UnavailableMemberAbortsWithoutPhysicsAndMigratesExactLogicalCutoff)
{
    initialize(20);
    enterPlaying();
    const auto frozen = live->actor;
    auto cut = cutoff();
    cut.roster.pop_back();
    cut.commands = {command(runtime::RuntimeCommandKind::Status)};
    const auto aborted = advance(std::move(cut));
    EXPECT_FALSE(aborted.replay);
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Settling);
    ASSERT_TRUE(live->managed->result);
    EXPECT_EQ(live->managed->result->reason, runtime::RuntimeReason::MemberUnavailable);
    EXPECT_EQ(live->actor, frozen);
    EXPECT_EQ(live->logicalCutoff, frozen.tick + 1);
    restoreRuntime();
    const auto saved = room().image;
    const auto migration = prepare();
    const auto proof = roomImageFingerprint(key, saved);
    commit({migration, RoomFreeze{key, migration.migration},
            RoomFrozen{key, migration.migration, proof},
            RoomTransferred{key, migration.migration, "target", 2, proof},
            RoomCommit{key, migration.migration}});
    EXPECT_EQ(room().image, saved);
    restoreRuntime();
    cut = cutoff();
    cut.commands = {command(runtime::RuntimeCommandKind::Status)};
    advance(std::move(cut));
    EXPECT_EQ(room().owner, "target");
    EXPECT_EQ(room().image.tick, frozen.tick);
    EXPECT_EQ(room().image.logicalTick, saved.logicalTick + 1);
    EXPECT_EQ(room().image.cursor, saved.cursor + 2);
}

TEST_F(RoomMigrationTest, LogicalCutoffRollbackJumpAndFabricatedPhysicsFailAtomically)
{
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    const auto before = room();
    auto frozen = image(0, 1);
    frozen.logicalTick = 1;
    for (const auto logical : {std::uint64_t{0}, std::uint64_t{2}})
    {
        auto wrong = frozen;
        wrong.logicalTick = logical;
        const auto result = migration->plan(*committed,
            {RoomApply{key, "source", 1, wrong, {{1, {}}}, {}}}, 1);
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), Error::Invalid);
        EXPECT_EQ(room(), before);
    }
    auto advanced = frozen;
    advanced.tick = 2;
    EXPECT_FALSE(migration->plan(*committed,
        {RoomApply{key, "source", 1, advanced, {{1, {}}}, RoomReplayExtent{1, 2, "fake"}}}, 1));
    advanced.tick = 1;
    EXPECT_FALSE(migration->plan(*committed,
        {RoomApply{key, "source", 1, advanced, {{1, {}}}, {}}}, 1));
    EXPECT_FALSE(migration->plan(*committed,
        {RoomApply{key, "source", 1, frozen, {{1, {}}}, RoomReplayExtent{1, 1, "fake"}}}, 1));
    commit({RoomApply{key, "source", 1, frozen, {{1, {}}}, {}}});
    const auto saved = room();
    reopen();
    EXPECT_EQ(room(), saved);
    EXPECT_EQ(room().image.logicalTick, 1u);
    EXPECT_EQ(room().image.tick, 0u);
    EXPECT_TRUE(room().inbox.empty());
}

TEST_F(RoomMigrationTest, FingerprintUsesSharedV2IdentityIncludingLogicalCutoff)
{
    const auto original = image();
    auto changed = original;
    ++changed.logicalTick;
    const auto proof = roomImageFingerprint(key, original);
    ASSERT_EQ(proof.size(), 64u);
    const auto shared = roomWire::imageFingerprint(
        {key.room, key.incarnation, original.tick, original.checksum,
         original.cursor, original.logicalTick}, original.checkpoint);
    ASSERT_TRUE(shared);
    EXPECT_EQ(proof, *shared);
    EXPECT_NE(proof, roomImageFingerprint(key, changed));
    auto bounds = limits;
    bounds.maxImageBytes = roomWire::kMaxImageBytes + 1;
    EXPECT_THROW(RoomMigration(bounds, "boot"), std::invalid_argument);
}

TEST_F(RoomMigrationTest, DirectoryVersionOneFailsClosedWithoutChangingCommittedBytes)
{
    create();
    const auto saved = room();
    const auto savedRoom = store->snapshot()->values.at(roomStorageKey());
    const auto savedMeta = store->snapshot()->values.at("room-directory/meta");
    arena::lobby_state::DirectoryMeta meta;
    ASSERT_TRUE(meta.ParseFromString(savedMeta));
    meta.set_version(1);
    ASSERT_TRUE(write(store->snapshot()->revision,
                      {{"room-directory/meta", meta.SerializeAsString()}}));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(room(), saved);
    ASSERT_TRUE(write(store->snapshot()->revision,
                      {{"room-directory/meta", savedMeta}}));
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(savedRoom));
    record.set_version(1);
    ASSERT_TRUE(write(store->snapshot()->revision,
                      {{roomStorageKey(), record.SerializeAsString()}}));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(store->snapshot()->values.at(roomStorageKey()), record.SerializeAsString());
    EXPECT_EQ(room(), saved);
}
} // namespace
'''
p.write_text(s)