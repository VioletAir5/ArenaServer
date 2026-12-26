from pathlib import Path
p=Path('tests/lobby/LobbyServiceTest.cpp'); s=p.read_text(); marker='TEST(\n    LobbyServiceTest,\n    CancelledRoomWaiterDoesNotDiscardItsPhysicallyAdmittedCommand\n)'; assert marker in s
new='''TEST(LobbyServiceTest, CommittedSnapshotReadsPreserveInputAckWithoutNewJournalWork)
{
    Harness h;
    const auto alice = h.login("alice", 1, "read-snapshot-alice-01");
    h.joinRoom(1, alice, 73);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    std::optional<wire::RoomSnapshot> initial;
    ASSERT_TRUE(h.until([&]
    {
        const auto value = h.execute(query);
        if (value && value->message().has_room_snapshot_response())
            initial = value->message().room_snapshot_response().state();
        return initial && initial->players_size() == 1;
    }));
    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
    auto input = h.request(1, &alice);
    auto* command = input.mutable_message()->mutable_room_input_request();
    command->set_actor_incarnation(initial->incarnation());
    command->set_membership_epoch(initial->players(0).member_epoch());
    command->set_seq(1);
    command->set_dx(1);
    const auto applied = h.execute(input);
    ASSERT_TRUE(applied);
    ASSERT_TRUE(applied->message().has_room_input_response());
    ASSERT_EQ(applied->message().room_input_response().result(), wire::ROOM_INPUT_APPLIED);
    const auto expected = applied->message().room_input_response().state();
    const auto before = h.service->stats();
    for (unsigned index = 0; index != 24; ++index)
    {
        query.mutable_message()->set_request_id(++h.requestId);
        const auto read = h.execute(query);
        ASSERT_TRUE(read);
        ASSERT_TRUE(read->message().has_room_snapshot_response());
        EXPECT_EQ(read->message().request_id(), query.message().request_id());
        EXPECT_EQ(read->message().room_snapshot_response().state().SerializeAsString(), expected.SerializeAsString());
        EXPECT_EQ(read->committed_revision(), before.committedRevision);
    }
    EXPECT_EQ(h.service->stats().committedRevision, before.committedRevision);
    EXPECT_EQ(h.service->stats().roomTicks, before.roomTicks);
}

TEST(LobbyServiceTest, CommittedTerminalQueriesRetainExactLogicalCohortWithoutWrites)
{
    Harness h;
    const auto match = h.match();
    h.ready(match);
    std::optional<wire::RoomStatus> finished;
    ASSERT_TRUE(h.until([&]
    {
        const auto read = h.roomStatus(1, match.alice);
        if (read && read->message().has_room_status_response())
            finished = read->message().room_status_response().state();
        return finished && finished->phase() == wire::ROOM_PHASE_FINISHED;
    }));
    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
    auto query = h.request(1, &match.alice);
    query.mutable_message()->mutable_settlement_request()->set_match_id(match.id);
    const auto before = h.service->stats();
    for (unsigned index = 0; index != 12; ++index)
    {
        const auto status = h.roomStatus(1, match.alice);
        ASSERT_TRUE(status);
        ASSERT_TRUE(status->message().has_room_status_response());
        EXPECT_EQ(status->message().room_status_response().state().SerializeAsString(), finished->SerializeAsString());
        EXPECT_EQ(status->committed_revision(), before.committedRevision);
        query.mutable_message()->set_request_id(++h.requestId);
        const auto result = h.execute(query);
        ASSERT_TRUE(result);
        ASSERT_TRUE(result->message().has_settlement_response());
        EXPECT_EQ(result->message().settlement_response().state().SerializeAsString(), finished->settlement().SerializeAsString());
        EXPECT_EQ(result->committed_revision(), before.committedRevision);
    }
    EXPECT_EQ(h.service->stats().committedRevision, before.committedRevision);
    EXPECT_EQ(h.service->stats().roomTicks, before.roomTicks);
    const auto fresh = h.login("alice", 3, "read-new-logical-session-01");
    ASSERT_NE(fresh.session().session_id(), match.alice.session().session_id());
    businessError(h.roomStatus(1, match.alice), wire::ERR_UNAUTHENTICATED);
    businessError(h.roomStatus(3, fresh), wire::ERR_BUSINESS_FAILURE);
    auto outsider = h.request(3, &fresh);
    outsider.mutable_message()->mutable_settlement_request()->set_match_id(match.id);
    businessError(h.execute(outsider), wire::ERR_BUSINESS_FAILURE);
}

TEST(LobbyServiceTest, CommittedReadsCannotRenewExpiredTransportOrJwt)
{
    {
        auto now = Clock::now();
        Harness h(false);
        h.config.authority.now = [&] { return now; };
        h.config.authority.autoTicks = false;
        h.config.transportLease = 150ms;
        h.start();
        const auto alice = h.login("alice", 1, "read-lease-alice-00001");
        h.joinRoom(1, alice, 74);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto before = h.service->stats().committedRevision;
        now += 100ms;
        const auto read = h.execute(query);
        ASSERT_TRUE(read);
        ASSERT_TRUE(read->message().has_room_snapshot_response());
        EXPECT_EQ(read->committed_revision(), before);
        now += 51ms;
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        EXPECT_EQ(h.service->stats().committedRevision, before);
        EXPECT_EQ(h.dependencies.authCalls, 1u);
    }
    {
        auto wall = civilNow();
        Harness h(false);
        h.config.authority.wallNow = [&] { return wall; };
        h.config.authority.autoTicks = false;
        h.start();
        const auto alice = h.login("alice", 1, "read-expiry-alice-0001");
        h.joinRoom(1, alice, 75);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto before = h.service->stats().committedRevision;
        wall = alice.session().expires_at_unix();
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        EXPECT_EQ(h.service->stats().committedRevision, before);
        EXPECT_EQ(h.dependencies.authCalls, 1u);
    }
}

TEST(LobbyServiceTest, CommittedSnapshotsConvergeAfterJoinLeaveAndRejoin)
{
    Harness h;
    const auto alice = h.login("alice", 1, "read-roster-alice-0001");
    const auto bob = h.login("bob", 2, "read-roster-bob-000001");
    h.joinRoom(1, alice, 76);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    std::optional<wire::RoomSnapshot> image;
    const auto readMembers = [&](unsigned count)
    {
        const auto read = h.execute(query);
        if (read && read->message().has_room_snapshot_response())
            image = read->message().room_snapshot_response().state();
        return image && image->players_size() == static_cast<int>(count);
    };
    ASSERT_TRUE(h.until([&] { return readMembers(1); }));
    const auto oldEpoch = image->players(0).member_epoch();
    h.joinRoom(2, bob, 76);
    ASSERT_TRUE(h.until([&] { return readMembers(2); }));
    auto leave = h.request(1, &alice);
    leave.mutable_message()->mutable_room_leave_request();
    const auto left = h.execute(leave);
    ASSERT_TRUE(left);
    ASSERT_TRUE(left->message().has_room_leave_response());
    query = h.request(2, &bob);
    query.mutable_message()->mutable_room_snapshot_request();
    ASSERT_TRUE(h.until([&] { return readMembers(1); }));
    EXPECT_EQ(image->players(0).player_id(), bob.session().player_id());
    h.joinRoom(1, alice, 76);
    ASSERT_TRUE(h.until([&] { return readMembers(2); }));
    const auto found = std::find_if(image->players().begin(), image->players().end(),
        [&](const auto& player) { return player.player_id() == alice.session().player_id(); });
    ASSERT_NE(found, image->players().end());
    EXPECT_GT(found->member_epoch(), oldEpoch);
}

'''
s=s.replace(marker,new+marker,1); p.write_text(s)