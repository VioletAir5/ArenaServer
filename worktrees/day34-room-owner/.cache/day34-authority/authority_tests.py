from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyAuthorityTest.cpp');s=p.read_text();s=s.replace('#include "storage.pb.h"','#include "storage.pb.h"\n#include "lobby/ReplayArchive.h"\n#include "room/RoomWire.h"\n#include "room/RoomRuntime.h"')
marker='''    SessionBinding binding(std::uint64_t player)'''
helpers=r'''    service::room::RuntimePolicy workerPolicy() const
    {
        return {config.rooms.actor, config.rooms.maxPendingPerRoom, config.rooms.battleDurationTicks,
            config.rooms.readyTimeoutTicks, config.rooms.resultRetention.count() * 1'000'000};
    }
    RoomWorkerImage workerImage(const service::room::RuntimeImage& image, std::uint64_t cursor)
    {
        const auto opaque = service::room::wire::encodeImage(image);
        if (!opaque)
            throw std::runtime_error("worker image encoding failed");
        return {image.actor.tick, image.actor.checksum, cursor, *opaque, image.logicalCutoff};
    }
    RoomIdentity createPending(const arena::lobby_meta::PendingRoom& reservation)
    {
        std::optional<service::room::RuntimeAllocation> allocation;
        if (reservation.match_id())
        {
            const auto snapshot = authority->snapshot();
            const auto found = std::find_if(snapshot->core.registry.rooms.begin(), snapshot->core.registry.rooms.end(),
                [&](const auto& room) { return room.roomId.value() == reservation.room_id(); });
            if (found == snapshot->core.registry.rooms.end() || !found->managed)
                throw std::runtime_error("missing reserved cohort");
            const auto& a = found->managed->members[0];
            const auto& b = found->managed->members[1];
            allocation = service::room::RuntimeAllocation{reservation.match_id(),
                {{{a.playerId, a.sessionId, a.roomEpoch}, {b.playerId, b.sessionId, b.roomEpoch}}},
                {a.initialMmr, b.initialMmr}};
        }
        auto image = service::room::RoomRuntime::create(RoomId{reservation.room_id()}, reservation.incarnation(),
            workerPolicy(), allocation, reservation.created_unix_ms());
        if (!image)
            throw std::runtime_error("real worker initialization failed");
        const RoomIdentity id{reservation.room_id(), reservation.incarnation()};
        const auto value = workerImage(*image, 0);
        call([id, value, reservation](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomCreate{id, "worker-a", value});
            if (reservation.match_id() && !work.queue->release(reservation.match_id(), work.now, RoomId{id.room}))
                throw std::runtime_error("assignment pin release failed");
            auto* pending = work.meta.mutable_pending_rooms();
            for (int i = pending->size(); i-- > 0;)
                if (pending->Get(i).room_id() == id.room)
                    pending->DeleteSubrange(i, 1);
            capture(pong());
        });
        return id;
    }
    RoomIdentity manual(std::uint64_t room = 55)
    {
        auto reserved = call([room](auto& work, auto capture)
        {
            auto* pending = work.meta.add_pending_rooms();
            pending->set_room_id(room);
            pending->set_incarnation(work.meta.incarnation_high_water() + 1);
            work.meta.set_incarnation_high_water(pending->incarnation());
            pending->set_created_unix_ms(static_cast<std::uint64_t>(work.wallNow) * 1000);
            pending->set_deadline_nanos(work.now.time_since_epoch().count() + 10'000'000'000LL);
            capture(pong());
        });
        return createPending(reserved.committed->meta.pending_rooms(0));
    }
    RoomIdentity match()
    {
        const auto first = login(7), second = login(8);
        call([first, second](auto& work, auto capture)
        {
            work.meta.set_ticket_next(10);
            work.meta.set_ticket_last(1000);
            if (!work.queue->join(PlayerId{7}, arena::domain::SessionId{first.session_id()}, 1, 1000, work.now) ||
                !work.queue->join(PlayerId{8}, arena::domain::SessionId{second.session_id()}, 1, 1000, work.now))
                throw std::runtime_error("matching admission failed");
            capture(pong());
        });
        milliseconds += 50;
        authority->requestTick();
        if (!until([&] { return authority->snapshot()->meta.pending_rooms_size() == 1; }))
            throw std::runtime_error("durable pending room missing");
        if (!authority->snapshot()->core.rooms.actors.empty() || !authority->snapshot()->roomImages.empty() ||
            authority->snapshot()->core.queue.metrics.assignedPlayers != 2)
            throw std::runtime_error("pending match ran a local kernel or lost its pin");
        return createPending(authority->snapshot()->meta.pending_rooms(0));
    }
    service::room::RuntimeCommand workerCommand(RoomIdentity id,
        service::room::RuntimeCommandKind kind, std::uint64_t player)
    {
        service::room::RuntimeCommand command;
        command.kind = kind;
        command.incarnation = id.incarnation;
        const auto snapshot = authority->snapshot();
        for (const auto& entry : snapshot->core.registry.entries)
            if (entry.snapshot.playerId.value() == player)
                command.caller = service::room::RuntimeAuthorization{
                    {entry.snapshot.playerId, entry.snapshot.sessionId, entry.snapshot.roomEpoch},
                    entry.snapshot.epoch, entry.snapshot.connectionId, entry.snapshot.presence == Presence::Online};
        return command;
    }
    Authority::CommitReply workerStep(RoomIdentity id, std::vector<service::room::RuntimeCommand> commands = {},
        bool retire = false, bool blockSettlement = false)
    {
        const auto base = authority->snapshot();
        const auto* route = base->directory->find(id);
        const auto image = base->roomImages.at(id);
        service::room::RuntimeCutoff cutoff;
        milliseconds += 50;
        cutoff.nowNanos = milliseconds.load() * 1'000'000;
        cutoff.wallMillis = static_cast<std::uint64_t>(wall.load()) * 1000;
        for (const auto& entry : base->core.registry.entries)
        {
            const auto& v = entry.snapshot;
            service::room::RuntimeAuthorization auth{
                {v.playerId, v.sessionId, v.roomEpoch}, v.epoch, v.connectionId, v.presence == Presence::Online};
            cutoff.currentAuthorizations.push_back(auth);
            if (v.roomId && v.roomId->value() == id.room)
                cutoff.roster.push_back(auth);
        }
        std::vector<RoomDirectoryCommand> accept;
        for (std::size_t i = 0; i != commands.size(); ++i)
        {
            auto bytes = service::room::wire::encodeCommand(commands[i]);
            if (!bytes)
                throw std::runtime_error("worker command encoding failed");
            accept.push_back(RoomAccept{id, route->ownerEpoch,
                {"op/" + std::to_string(image->logicalCutoff + 1) + "/" + std::to_string(i),
                    RoomIngressKind::Input, 0, std::move(*bytes)}});
        }
        auto context = service::room::wire::encodeCutoff(cutoff);
        if (!context)
            throw std::runtime_error("worker cutoff encoding failed");
        accept.push_back(RoomAccept{id, route->ownerEpoch,
            {"tick/" + std::to_string(image->logicalCutoff + 1), RoomIngressKind::Tick,
                image->logicalCutoff + 1, std::move(*context)}});
        call([accept](auto& work, auto capture)
        { work.roomChanges.insert(work.roomChanges.end(), accept.begin(), accept.end()); capture(pong()); });
        if (authority->snapshot()->roomImages.at(id) != image)
            throw std::runtime_error("ingress replaced an unchanged immutable view");
        cutoff.commands = std::move(commands);
        auto proposal = service::room::RoomRuntime::step(*image, cutoff);
        if (!proposal)
            throw std::runtime_error("real worker cutoff failed");
        const auto cursor = route->nextSequence + accept.size() - 1;
        const auto value = workerImage(proposal->image, cursor);
        std::vector<RoomAppliedReply> replies;
        for (std::size_t i = 0; i != accept.size(); ++i)
            replies.push_back({route->nextSequence + i,
                i + 1 == accept.size() ? std::string{} : pong(proposal->image.actor.checksum).SerializeAsString()});
        std::optional<RoomReplayExtent> replay;
        if (proposal->replay)
        {
            auto bytes = service::room::wire::encodeReplayLog({image->policy.actor, image->actor, {*proposal->replay}});
            if (!bytes)
                throw std::runtime_error("worker replay encoding failed");
            replay = RoomReplayExtent{proposal->replay->tick, proposal->replay->tick, std::move(*bytes)};
        }
        const auto release = proposal->releaseMembership;
        const auto matchId = proposal->image.managed ? proposal->image.managed->allocation.matchId : 0;
        return call([id, owner = route->owner, epoch = route->ownerEpoch, value, replies, replay,
            release, retire, blockSettlement, matchId](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomApply{id, owner, epoch, value, replies, replay});
            if (release && !work.online->finishMatch(RoomId{id.room}, matchId))
                throw std::runtime_error("membership release failed");
            if (retire)
            {
                const auto registry = work.online->checkpoint();
                for (const auto& entry : registry.entries)
                    if (entry.snapshot.roomId && entry.snapshot.roomId->value() == id.room)
                        work.online->leaveRoom(entry.binding);
                work.roomChanges.push_back(RoomRetire{id, owner, epoch, value.cursor, roomImageFingerprint(id, value)});
            }
            if (blockSettlement)
                work.meta.mutable_settlements(0)->set_phase(arena::lobby_meta::SettlementDelivery::BLOCKED);
            capture(pong(value.checksum));
        });
    }
    void ready(RoomIdentity id)
    {
        auto a = workerCommand(id, service::room::RuntimeCommandKind::Ready, 7);
        auto b = workerCommand(id, service::room::RuntimeCommandKind::Ready, 8);
        a.ready = b.ready = true;
        workerStep(id, {a, b});
        workerStep(id);
    }
'''
assert marker in s;s=s.replace(marker,helpers+marker,1)
start=s.index('TEST_F(\n    LobbyAuthorityTest,\n    TwoPlayersMatchReadyAndOneHundredRandomCutoffsRecoverTheSameChecksums')
end=s.index('TEST_F(\n    LobbyAuthorityTest,\n    LeaseAndReceiptExpiryAreExclusiveAndGraceIsNotResetByReopen',start)
new=r'''TEST_F(LobbyAuthorityTest, TwoPlayersMatchReadyAndOneHundredWorkerCutoffsRecoverTheSameChecksums)
{
    open();
    const auto id = match();
    ready(id);
    ASSERT_EQ(authority->snapshot()->roomImages.at(id)->managed->phase, service::room::RuntimePhase::Playing);
    auto reference = service::room::RoomActor::restore(authority->snapshot()->roomImages.at(id)->actor, config.rooms.actor);
    ASSERT_TRUE(reference);
    std::mt19937 random(0xA11CEu);
    for (std::uint64_t sequence = 1; sequence <= 100; ++sequence)
    {
        const auto before = (*reference)->snapshot();
        std::vector<service::room::Member> members;
        for (const auto& player : before.players) members.push_back(player.member);
        const auto dx = static_cast<std::int32_t>(random() % 3) - 1;
        const auto dy = static_cast<std::int32_t>(random() % 3) - 1;
        const auto expected = (*reference)->step(members, {{before.players.front().member, sequence, dx, dy}}).snapshot;
        auto command = workerCommand(id, service::room::RuntimeCommandKind::Input, 7);
        command.sequence = sequence; command.dx = dx; command.dy = dy;
        const auto committed = workerStep(id, {command});
        EXPECT_EQ(committed.committed->roomImages.at(id)->actor, expected);
        EXPECT_EQ(committed.reply->request_id(), expected.checksum);
        EXPECT_TRUE(committed.committed->core.rooms.actors.empty());
        EXPECT_TRUE(committed.committed->core.distributedRooms);
        EXPECT_EQ(committed.committed->directory->revision(), committed.committed->revision);
        if (sequence % 10 == 0)
        {
            close(); open();
            EXPECT_EQ(authority->snapshot()->roomImages.at(id)->actor, expected);
        }
    }
    const auto final = authority->snapshot()->roomImages.at(id)->actor;
    close();
    AtomicJournal journal(context.get_executor(), config.journal);
    const auto archives = assembleReplayArchives(*journal.snapshot(), {}, config.journal.maxKeys);
    ASSERT_TRUE(archives);
    ASSERT_EQ(archives->size(), 1u);
    EXPECT_EQ(archives->front().finalSnapshot, final);
    EXPECT_GE(archives->front().log.ticks.size(), 100u);
    journal.stop();
    ASSERT_TRUE(until([&] { return journal.stats().closed; }));
}

TEST_F(LobbyAuthorityTest, ZeroAttemptBlockedSettlementKeepsItsOriginalBudgetAcrossReopen)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match();
    ready(id);
    const auto image = authority->snapshot()->roomImages.at(id);
    ASSERT_EQ(image->managed->phase, service::room::RuntimePhase::Settling);
    const auto& match = *image->managed;
    arena::storage::SaveResultRequest request;
    auto* record = request.mutable_match();
    record->set_match_id(match.allocation.matchId); record->set_room_id(id.room);
    record->set_result_version(1); record->set_state("completed"); record->set_finish_reason("completed");
    record->set_final_tick(match.result->finalTick); record->set_final_checksum(match.result->finalChecksum);
    for (std::size_t i = 0; i != 2; ++i)
    {
        auto* member = record->add_participants();
        member->set_player_id(match.allocation.members[i].playerId.value());
        member->set_session_id(match.allocation.members[i].sessionId.value());
        member->set_membership_epoch(match.allocation.members[i].epoch);
        member->set_initial_mmr(match.allocation.initialMmr[i]); member->set_slot(i + 1);
    }
    call([request](auto& work, auto capture)
    {
        const auto now = work.now.time_since_epoch().count();
        auto* delivery = work.meta.add_settlements();
        delivery->set_match_id(request.match().match_id());
        delivery->set_stable_idempotency_key("settlement/" + std::to_string(request.match().match_id()));
        delivery->set_max_attempts(8); delivery->set_first_attempt_nanos(now);
        delivery->set_deadline_nanos(now + 1'000'000'000); delivery->set_next_attempt_nanos(now);
        delivery->set_retry_base_ms(10); delivery->set_retry_max_ms(100);
        delivery->set_request(request.SerializeAsString()); capture(pong());
    });
    const auto original = authority->snapshot()->meta.settlements(0);
    milliseconds += 1000;
    service::room::RuntimeCommand failed;
    failed.kind = service::room::RuntimeCommandKind::SettlementAck;
    failed.matchId = match.allocation.matchId; failed.committed = false;
    workerStep(id, {failed}, false, true);
    close(); open();
    const auto restored = authority->snapshot()->meta.settlements(0);
    EXPECT_EQ(restored.phase(), arena::lobby_meta::SettlementDelivery::BLOCKED);
    EXPECT_EQ(restored.attempts(), 0u);
    EXPECT_EQ(restored.deadline_nanos(), original.deadline_nanos());
    const auto before = authority->snapshot();
    auto reset = submit([](auto& work, auto capture)
    { work.meta.mutable_settlements(0)->set_deadline_nanos(work.meta.settlements(0).deadline_nanos() + 1); capture(pong()); });
    ASSERT_FALSE(await(reset)); EXPECT_EQ(authority->snapshot(), before);
    auto dropped = submit([](auto& work, auto capture) { work.meta.clear_settlements(); capture(pong()); });
    EXPECT_FALSE(await(dropped)); EXPECT_EQ(authority->snapshot(), before);
}

TEST_F(LobbyAuthorityTest, FinalApplyAndRetireMoveKnownCountersExactlyOnce)
{
    open(); login(7, 55);
    const auto id = manual();
    auto input = workerCommand(id, service::room::RuntimeCommandKind::Input, 7);
    input.sequence = 1; input.dx = 1;
    workerStep(id, {input}, true);
    const auto snapshot = authority->snapshot();
    EXPECT_TRUE(snapshot->roomImages.empty());
    EXPECT_EQ(snapshot->core.rooms.unattributedCounters.ticks, 1u);
    EXPECT_EQ(snapshot->core.rooms.unattributedCounters.applied, 1u);
    const auto route = *snapshot->directory->find(id);
    ASSERT_EQ(route.lifecycle, RoomRouteLifecycle::Retired);
    call([id, route](auto& work, auto capture)
    { work.roomChanges.push_back(RoomRetire{id, route.owner, route.ownerEpoch, route.image.cursor,
        roomImageFingerprint(id, route.image)}); capture(pong()); });
    EXPECT_EQ(authority->snapshot()->core.rooms.unattributedCounters.ticks, 1u);
    EXPECT_EQ(authority->snapshot()->core.rooms.unattributedCounters.applied, 1u);
    close(); open();
    EXPECT_EQ(authority->snapshot()->core.rooms.unattributedCounters.applied, 1u);
    EXPECT_TRUE(authority->snapshot()->roomImages.empty());
}

TEST_F(LobbyAuthorityTest, PendingRoomReservationCannotRenewOrPublishWithoutItsDurableIdentity)
{
    open(); login(7, 55);
    call([](auto& work, auto capture)
    {
        auto* p = work.meta.add_pending_rooms(); p->set_room_id(55); p->set_incarnation(1);
        p->set_created_unix_ms(1700000000000); p->set_deadline_nanos(10'000'000'000LL);
        work.meta.set_incarnation_high_water(1); capture(pong());
    });
    const auto before = authority->snapshot();
    auto renewed = submit([](auto& work, auto capture)
    { work.meta.mutable_pending_rooms(0)->set_deadline_nanos(11'000'000'000LL); capture(pong()); });
    EXPECT_FALSE(await(renewed)); EXPECT_EQ(authority->snapshot(), before);
    const auto id = createPending(before->meta.pending_rooms(0));
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->actor.tick, 0u);
    EXPECT_TRUE(authority->snapshot()->meta.pending_rooms().empty());
    EXPECT_TRUE(authority->snapshot()->core.rooms.actors.empty());
}

'''
s=s[:start]+new+s[end:];p.write_text(s)
print('Authority tests now exercise durable directory and real worker value candidates')