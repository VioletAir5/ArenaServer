from pathlib import Path
root=Path.cwd();green=root/'.cache/room-delta/green'
p=green/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text();s=s.replace('''                auto slot = std::make_shared<CaptureSlot>();
                if (job->roomBuilder)''','''                auto slot = std::make_shared<CaptureSlot>();
                slots.push_back(slot);
                if (job->roomBuilder)''',1)
s=s.replace('''                        jobs.resize(index);
                        break;''','''                        jobs.resize(index);
                        slots.pop_back();
                        break;''',1)
s=s.replace('''                slots.push_back(std::move(slot));
            }
            std::vector<ScheduledAdmission> scheduled;''','''            }
            std::vector<ScheduledAdmission> scheduled;''',1)
s=s.replace('''                    if (!durable->verifiesTransition(
                            *batch->predecessor, batch->expectedWrites))''','''                    if (durable->revision != batch->snapshot->revision ||
                        !durable->verifiesTransition(
                            *batch->predecessor, batch->expectedWrites))''',1)
p.write_text(s)
p=green/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text();s=s.replace('#include <thread>','#include <thread>\n#include <type_traits>\n#include <utility>',1);idx=s.index('TEST_F(LobbyAuthorityTest, RoomOnlyEntryCannotAdmitPublicIngress)')
insert='''TEST_F(LobbyAuthorityTest, SnapshotCopiesKeepConstDomainAliveAfterMove)
{
    static_assert(std::is_const_v<std::remove_reference_t<decltype(
        (std::declval<const Authority::Snapshot&>().core))>>);
    static_assert(std::is_const_v<std::remove_reference_t<decltype(
        (std::declval<const Authority::Snapshot&>().meta))>>);
    open();
    manual();
    auto original = authority->snapshot();
    const auto core = encodeCoreCheckpoint(original->core).value();
    const auto meta = original->meta.SerializeAsString();
    auto copied = std::make_unique<Authority::Snapshot>(*original);
    auto moved = std::make_unique<Authority::Snapshot>(std::move(*copied));
    EXPECT_EQ(&copied->core, &moved->core);
    EXPECT_EQ(&copied->meta, &moved->meta);
    original.reset();
    moved.reset();
    call([](auto& work, auto capture)
    {
        work.meta.set_reserved_epoch(work.meta.reserved_epoch() + 1);
        capture(pong());
    });
    close();
    EXPECT_EQ(encodeCoreCheckpoint(copied->core).value(), core);
    EXPECT_EQ(copied->meta.SerializeAsString(), meta);
}

TEST_F(LobbyAuthorityTest, RoomBuilderCannotExceedEncodedPayloadDeclaration)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong(123)}; },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); });
    ASSERT_TRUE(admitted);
    auto result = await(pending);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::Capacity);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(authority->stats().pending, 0U);
}

TEST_F(LobbyAuthorityTest, RoomBudgetCreditSurvivesQueueAndReturnsAfterCancelDelivery)
{
    config.maxPending = 8;
    open();
    const auto id = manual();
    const auto credit = config.journal.maxRecordBytes;
    ASSERT_EQ(config.journal.maxPendingBytes / credit, 4U);
    std::vector<Pending> pending;
    for (unsigned i = 0; i != 4; ++i)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto call = authority->submitRooms(
            {1, credit},
            [id](const auto&, auto, auto)
            { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
            Authority::Clock::now() + 3s,
            [result = item.result](Result value)
            { result->emplace(std::move(value)); });
        ASSERT_TRUE(call);
        item.cancel = std::move(*call);
        pending.push_back(std::move(item));
    }
    EXPECT_EQ(authority->stats().pending, 4U);
    auto rejected = authority->submitRooms(
        {1, credit},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
        Authority::Clock::now() + 3s,
        [](Result) { ADD_FAILURE() << "byte rejection called back"; });
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::Capacity);
    pending.front().cancel();
    auto cancelled = await(pending.front());
    ASSERT_FALSE(cancelled);
    EXPECT_EQ(cancelled.error(), Authority::Error::Cancelled);
    Pending retry{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, credit},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
        Authority::Clock::now() + 3s,
        [result = retry.result](Result value)
        { result->emplace(std::move(value)); });
    ASSERT_TRUE(admitted);
    EXPECT_TRUE(await(retry));
    for (std::size_t i = 1; i < pending.size(); ++i) EXPECT_TRUE(await(pending[i]));
    EXPECT_EQ(authority->stats().pending, 0U);
}

TEST_F(LobbyAuthorityTest, TypedBatchStopsAtGenericBarrierAndSameRoom)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const auto first = manual(55), second = manual(56);
    const auto before = authority->snapshot();
    std::vector<Pending> pending;
    std::vector<std::uint64_t> revisions;
    auto enqueue = [&](RoomIdentity id)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submitRooms(
            {1, 1024},
            [id](const auto&, auto, auto)
            { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
            Authority::Clock::now() + 3s,
            [result = item.result](Result value)
            { result->emplace(std::move(value)); });
        if (!admitted) throw std::runtime_error("typed batch fixture rejected");
        item.cancel = std::move(*admitted);
        pending.push_back(std::move(item));
    };
    enqueue(first);
    enqueue(first);
    auto generic = submit([](auto& work, auto capture)
    {
        work.meta.set_reserved_epoch(work.meta.reserved_epoch() + 1);
        capture(pong());
    });
    enqueue(first);
    enqueue(second);
    for (auto& item : pending)
    {
        auto result = await(item);
        ASSERT_TRUE(result);
        revisions.push_back(result->committed->revision);
    }
    auto control = await(generic);
    ASSERT_TRUE(control);
    EXPECT_LT(revisions[0], revisions[1]);
    EXPECT_LT(revisions[1], control->committed->revision);
    EXPECT_LT(control->committed->revision, revisions[2]);
    EXPECT_EQ(revisions[2], revisions[3]);
    EXPECT_EQ(revisions[0], before->revision + 1);
}

TEST_F(LobbyAuthorityTest, UnacknowledgedPulsePreservesEmptyQueueMaintenance)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    milliseconds = 50;
    authority->requestTick();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); });
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(await(pending));
    ASSERT_TRUE(until([&]
    {
        const auto view = authority->snapshot();
        return view->core.queue.lastNow &&
            *view->core.queue.lastNow == Authority::Clock::time_point{} + 50ms;
    }));
    EXPECT_NE(&authority->snapshot()->core, &before->core);
    EXPECT_EQ(authority->snapshot()->directory->find(id)->admittedTick, 1U);
}

''';s=s[:idx]+insert+s[idx:]
# Extend the existing real durable settlement sequence, retaining every
# original assertion and reopen step. An already Finished value cannot
# reenter the new public command path even as an idempotent Apply.
a=s.index('    DurableSettlementAckMayPrecedeWorkerFinishAndSurvivesReopen');b=s.index('\nTEST_F(',a);part=s[a:b]
needle='''    EXPECT_TRUE(authority->snapshot()->core.registry.rooms.empty());
    close();''';insert='''    EXPECT_TRUE(authority->snapshot()->core.registry.rooms.empty());
    const auto finished = authority->snapshot();
    const auto finishedRoute = *finished->directory->find(id);
    Pending forbidden{std::make_shared<std::optional<Result>>(), {}};
    auto typed = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [finishedRoute](const auto&, auto, auto)
        {
            return Authority::RoomDelta{
                {RoomApply{finishedRoute.identity, finishedRoute.owner,
                    finishedRoute.ownerEpoch, finishedRoute.image, {}, {}}}, pong()};
        }, Authority::Clock::now() + 3s,
        [result = forbidden.result](Result value)
        { result->emplace(std::move(value)); });
    ASSERT_TRUE(typed);
    auto rejected = await(forbidden);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), finished);
    close();''';assert needle in part;part=part.replace(needle,insert,1);s=s[:a]+part+s[b:];p.write_text(s)
p=green/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text();idx=s.index('TEST(\n    RoomCoordinator, StableOwnerUsesOneActivationAcrossCanonicalTicks')
insert='''TEST(RoomCoordinator, OrdinaryReplyRetainsTheQualifiedCutoffDomain)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until([&]
    {
        return s.coordinator->stats().ready &&
            s.coordinator->stats().healthyWorkers == 2;
    }));
    const auto id = s.manual();
    const auto initial = s.authority->snapshot();
    const auto* route = initial->directory->find(id);
    ASSERT_TRUE(route);
    auto& source = *RoomClient::nodeOf(route->owner) == "room-a" ? a : b;
    source.holdNext = true;
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(source.held); }, 300ms));
    arena::rpc::Response frame;
    ASSERT_TRUE(frame.ParseFromString(source.held->response));
    ASSERT_EQ(frame.status(), arena::rpc::OK);
    arena::room::ExecuteReply reply;
    ASSERT_TRUE(reply.ParseFromString(frame.payload()));
    ASSERT_FALSE(reply.release_membership());
    ASSERT_FALSE(reply.retire());
    const auto cutoff = s.authority->snapshot();
    ASSERT_GT(cutoff->directory->find(id)->admittedTick, route->admittedTick);
    source.release();
    ASSERT_TRUE(s.until([&]
    {
        return s.authority->snapshot()->directory->find(id)->image.cursor >= reply.image().cursor();
    }, 300ms));
    const auto committed = s.authority->snapshot();
    EXPECT_EQ(&committed->core, &cutoff->core);
    EXPECT_EQ(&committed->meta, &cutoff->meta);
    EXPECT_EQ(committed->directory->find(id)->ownerEpoch, route->ownerEpoch);
    EXPECT_EQ(committed->roomImages.at(id)->actor.tick, reply.image().physical_tick());
    EXPECT_FALSE(s.authority->stats().failed);
    s.stopCoordinator();
}

''';s=s[:idx]+insert+s[idx:];p.write_text(s)
print('cache GREEN lifetime/credit/FIFO/maintenance/managed-final and actual RPC-domain cases prepared')