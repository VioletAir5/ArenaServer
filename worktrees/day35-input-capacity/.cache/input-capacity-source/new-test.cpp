TEST(
    LobbyServiceTest,
    RoomInputServiceOverloadCountsOnlyTheAdmittedJobLimit
)
{
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    std::optional<Heartbeat> heartbeatResult;
    bool refusedCallback = false;
    Harness h(false);
    h.config.maxJobs = 1;
    h.config.authority.autoTicks = false;
    h.start();
    const auto alice = h.login("alice", 1, "input-capacity-alice-01");
    ASSERT_EQ(h.service->stats().roomInputServiceOverloaded, 0u);
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(heartbeat),
        Harness::context(),
        [&](auto result)
        { heartbeatResult.emplace(std::move(result)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto before = h.service->stats();
    ASSERT_EQ(before.authority.pending, 1u);

    auto ready = h.request(1, &alice);
    ready.mutable_message()->mutable_room_ready_request()->set_ready(
        true
    );
    const auto other = h.service->execute(
        std::move(ready),
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(other);
    EXPECT_EQ(other.error(), rpc::OVERLOADED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 0u);

    // Admission precedes room authorization: only the validated
    // RoomInput shape reaches this full Service job-limit boundary.
    auto input = h.request(1, &alice);
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(1);
    command->set_membership_epoch(1);
    command->set_seq(1);
    command->set_dx(1);
    const auto full = h.service->execute(
        input,
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(full);
    EXPECT_EQ(full.error(), rpc::OVERLOADED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);

    auto invalid = input;
    invalid.set_session_epoch(0);
    const auto malformed = h.service->execute(
        std::move(invalid),
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(malformed);
    EXPECT_EQ(malformed.error(), rpc::INVALID_ARGUMENT);
    auto expired = Harness::context();
    expired.deadline = Clock::now() - 1ms;
    const auto late = h.service->execute(
        std::move(input),
        std::move(expired),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(late);
    EXPECT_EQ(late.error(), rpc::DEADLINE_EXCEEDED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);
    EXPECT_EQ(
        h.service->stats().authority.pending,
        before.authority.pending
    );
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    EXPECT_FALSE(heartbeatResult.has_value());
    EXPECT_FALSE(refusedCallback);
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return heartbeatResult.has_value(); }));
    ASSERT_TRUE(*heartbeatResult);
    EXPECT_GT(
        (*heartbeatResult)->committed_revision(),
        before.committedRevision
    );
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);
    EXPECT_FALSE(refusedCallback);
}
