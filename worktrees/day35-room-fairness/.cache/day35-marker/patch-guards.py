from pathlib import Path
import shutil
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-marker'
shutil.copytree(cache/'green',cache/'green-first')
p=root/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text()
needle='''                            self->back.async_connect(
                                self->owner.target,'''
replacement='''                            if (self->method == "room.stage")
                            {
                                arena::room::StageRequest stage;
                                if (!stage.ParseFromString(parsed.payload()))
                                {
                                    ADD_FAILURE() << "invalid forwarded stage";
                                    self->close();
                                    return;
                                }
                                self->owner.stages.push_back(std::move(stage));
                            }
                            self->back.async_connect(
                                self->owner.target,'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''                            if (self->method ==
                                self->owner.holdMethod)'''
replacement='''                            if (self->method == "room.freeze")
                            {
                                arena::room::CacheReceipt receipt;
                                if (!receipt.ParseFromString(parsed.payload()))
                                {
                                    ADD_FAILURE() << "invalid forwarded freeze receipt";
                                    self->close();
                                    return;
                                }
                                self->owner.freezes.push_back(std::move(receipt));
                            }
                            if (self->method ==
                                self->owner.holdMethod)'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''    std::vector<arena::room::ActivateRequest> activations;'''
replacement='''    std::vector<arena::room::ActivateRequest> activations;
    /// Actual inactive transfer images observed before forwarding.
    std::vector<arena::room::StageRequest> stages;
    /// Successful physical cache-freeze receipts, independent of canonical images.
    std::vector<arena::room::CacheReceipt> freezes;'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
begin=s.index('    void reload()\n');end=s.index('        auto snapshot = arena::runtime::ConfigSnapshot::parse(json);',begin)
s=s[:begin]+'''    /** @brief Publishes real discovery; one node isolates same-node restart recovery. */
    void reload(bool onlyA = false)
    {
        std::string json =
            "{\\"version\\":\\"" + std::to_string(++configVersion) +
            "\\",\\"desiredReady\\":true,\\"drainGraceMs\\":0,\\"nodes\\":["
            "{\\"service\\":\\"room\\",\\"nodeId\\":\\"room-a\\",\\"host\\":"
            "\\"127.0.0.1\\",\\"port\\":" +
            std::to_string(proxyA.value_or(a->port())) + ",\\"ready\\":true}";
        if (!onlyA)
            json += ",{\\"service\\":\\"room\\",\\"nodeId\\":\\"room-b\\",\\"host\\":"
                    "\\"127.0.0.1\\",\\"port\\":" +
                    std::to_string(proxyB.value_or(b->port())) + ",\\"ready\\":true}";
        json += "]}";
'''+s[end:]
needle='''TEST(
    RoomCoordinator,
    ClosingIngressDrainsBeforeLastImageRetiresAndRoomIdCanBeReused
)
{
    Stack s;
    const auto id = s.manual();'''
replacement='''TEST(
    RoomCoordinator,
    ClosingIngressDrainsBeforeLastImageRetiresAndRoomIdCanBeReused
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port());
    s.proxyA = a.port();
    s.reload(true);
    const auto id = s.manual();
    const auto owner = s.authority->snapshot()->directory->find(id)->owner;'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''    ASSERT_NE(replacement.incarnation, id.incarnation);
    EXPECT_EQ(s.authority->snapshot()->directory->size(), 2);'''
replacement='''    ASSERT_NE(replacement.incarnation, id.incarnation);
    const auto* replacementRoute = s.authority->snapshot()->directory->find(replacement);
    EXPECT_EQ(replacementRoute->owner, owner);
    EXPECT_EQ(replacementRoute->ownerEpoch, 1U);
    EXPECT_EQ(a.activationCount(replacement), 1U);
    EXPECT_EQ(s.authority->snapshot()->directory->size(), 2);'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''            .sequence,
        1
    );
}
TEST(
    RoomCoordinator,
    PublicInputReceiptUsesWorkerOutcomeAndOneCommittedSnapshot'''
replacement='''            .sequence,
        1
    );
    EXPECT_EQ(a.activationCount(replacement), 1U);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    PublicInputReceiptUsesWorkerOutcomeAndOneCommittedSnapshot'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''TEST(
    RoomCoordinator,
    PrepareAckPrecedesBackgroundTransferAndTargetKeepsInputSequence
)'''
tests='''TEST(RoomCoordinator, LaggingPrivateCacheMigratesTheLatestCanonicalImage)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    const auto id = s.manual();
    const auto owner = s.authority->snapshot()->directory->find(id)->owner;
    const bool sourceA = *RoomClient::nodeOf(owner) == "room-a";
    auto& source = sourceA ? a : b;
    auto& target = sourceA ? b : a;
    ASSERT_EQ(source.activationCount(id), 1U);
    const auto installed = source.activations.front().image();
    for (std::uint64_t sequence = 1; sequence != 3; ++sequence)
    {
        s.input(id, sequence);
        s.tick(id);
    }
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_GT(before.image.cursor, installed.cursor());
    ASSERT_EQ(source.activationCount(id), 1U);
    auto prepared = std::make_shared<std::optional<std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(id, before.ownerEpoch, 1, sourceA ? "room-b" : "room-a", s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }));
    ASSERT_TRUE(s.until([&] {
        const auto* route = s.authority->snapshot()->directory->find(id);
        return prepared->has_value() && route->ownerEpoch == 2 && route->handoff->phase == RoomMigrationPhase::Committed &&
               !source.freezes.empty() && target.activationCount(id) == 1 && !target.stages.empty();
    }));
    ASSERT_TRUE(**prepared);
    const auto& freeze = source.freezes.front();
    EXPECT_FALSE(freeze.active());
    EXPECT_EQ(freeze.cursor(), installed.cursor());
    EXPECT_EQ(freeze.fingerprint(), installed.fingerprint());
    EXPECT_LT(freeze.cursor(), before.image.cursor);
    const auto& stage = target.stages.front();
    EXPECT_EQ(stage.image().opaque(), before.image.checkpoint);
    EXPECT_EQ(stage.image().cursor(), before.image.cursor);
    EXPECT_EQ(stage.image().checksum(), before.image.checksum);
    EXPECT_EQ(stage.image().fingerprint(), roomImageFingerprint(id, before.image));
    const auto& activation = target.activations.front();
    EXPECT_EQ(activation.owner_epoch(), 2U);
    EXPECT_EQ(activation.transfer_id(), stage.transfer_id());
    EXPECT_EQ(activation.image().SerializeAsString(), stage.image().SerializeAsString());
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->image, before.image);
    s.input(id, 3);
    s.tick(id);
    const auto image = s.authority->snapshot()->roomImages.at(id);
    EXPECT_EQ(image->actor.players.front().sequence, 3U);
    EXPECT_EQ(image->actor.players.front().x, 3);
    EXPECT_EQ(target.activationCount(id), 1U);
    s.stopCoordinator();
}
TEST(RoomCoordinator, RollbackOnTheSameWorkerRequiresANewEpochActivation)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) == "room-a";
    auto& source = sourceA ? a : b;
    auto& target = sourceA ? b : a;
    auto& sourceWorker = sourceA ? s.a : s.b;
    target.holdMethod = "room.stage";
    target.holdNext = true;
    auto prepared = std::make_shared<std::optional<std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(id, before.ownerEpoch, 1, sourceA ? "room-b" : "room-a", s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }));
    ASSERT_TRUE(s.until([&] { return bool(target.held) && sourceWorker->stats().activeRoutes == 0; }));
    const auto frozen = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(frozen.handoff->phase, RoomMigrationPhase::Frozen);
    s.transact([id](auto& work, auto complete) { work.roomChanges.push_back(RoomAbort{id, 1}); Stack::capture(complete); });
    const auto aborted = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(aborted.owner, before.owner);
    ASSERT_EQ(aborted.ownerEpoch, 3U);
    s.tick(id);
    ASSERT_EQ(source.activationCount(id), 2U);
    EXPECT_EQ(source.activations.back().worker_id(), before.owner);
    EXPECT_EQ(source.activations.back().owner_epoch(), 3U);
    const auto resumed = s.authority->snapshot()->directory->find(id)->image;
    EXPECT_GT(resumed.logicalTick, before.image.logicalTick);
    target.release();
    ASSERT_TRUE(s.until([&] { return !s.coordinator->stats().rpcInflight && !s.coordinator->stats().cacheHintInflight; }));
    const auto* current = s.authority->snapshot()->directory->find(id);
    EXPECT_EQ(current->owner, before.owner);
    EXPECT_EQ(current->ownerEpoch, 3U);
    EXPECT_EQ(current->handoff->phase, RoomMigrationPhase::Aborted);
    EXPECT_EQ(current->image, resumed);
    s.stopCoordinator();
}
TEST(RoomCoordinator, RestartedWorkerUuidRequiresANewDurableActivation)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port());
    s.proxyA = a.port();
    s.reload(true);
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().ready && s.coordinator->stats().healthyWorkers == 1; }));
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(a.activationCount(id), 1U);
    s.a->stop();
    ASSERT_TRUE(s.until([&] { return s.a->stats().stopped; }));
    s.a.reset();
    s.a = s.openWorker("room-a");
    a.target.port(s.a->port());
    const auto restarted = s.a->stats().workerId;
    ASSERT_NE(restarted, before.owner);
    ASSERT_TRUE(s.until([&] {
        const auto* route = s.authority->snapshot()->directory->find(id);
        return route->owner == restarted && route->ownerEpoch == 2 &&
               s.a->stats().activeRoutes == 1;
    }));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->image, before.image);
    ASSERT_EQ(a.activationCount(id), 2U);
    EXPECT_EQ(a.activations.back().worker_id(), restarted);
    EXPECT_EQ(a.activations.back().owner_epoch(), 2U);
    EXPECT_FALSE(a.activations.back().transfer_id().empty());
    s.tick(id);
    EXPECT_EQ(a.activationCount(id), 2U);
    EXPECT_GT(s.authority->snapshot()->directory->find(id)->image.logicalTick, before.image.logicalTick);
    s.stopCoordinator();
}
'''
assert s.count(needle)==1;s=s.replace(needle,tests+needle)
p.write_text(s)
print('Added lagging-cache transfer, same-instance rollback epoch, restarted UUID and incarnation activation guards')