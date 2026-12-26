TEST(
    LobbyServiceTest,
    MatchJoinAndStatusShareOnlyFourAdjacentFifoControlsOnRealWal
)
{
    std::array<std::optional<Execute>, 7> results;
    std::array<std::uint64_t, 7> requestIds{};
    Harness h(false);
    h.config.authority.autoTicks = false;
    h.start();
    const auto alice = h.login("alice", 1, "match-control-alice-01");
    const auto bob = h.login("bob", 2, "match-control-bob-0001");
    auto join = h.request(1, &alice);
    join.mutable_message()
        ->mutable_match_join_request()
        ->set_join_key(19);
    const auto joined = h.execute(std::move(join));
    ASSERT_TRUE(joined);
    ASSERT_TRUE(joined->message().has_match_join_response());
    const auto aliceTicket = joined->message()
                                 .match_join_response()
                                 .state()
                                 .ticket_id();
    ASSERT_NE(aliceTicket, 0u);
    const auto oldRevision = joined->committed_revision();
    const auto playerCalls = h.dependencies.playerCalls;

    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    auto earlier = std::make_shared<std::optional<Heartbeat>>();
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(heartbeat),
        Harness::context(),
        [earlier](auto value) { earlier->emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));

    for (std::size_t i = 0; i < results.size(); ++i)
    {
        auto request = i == 1 ? h.request(2, &bob)
                              : h.request(1, &alice);
        requestIds[i] = request.message().request_id();
        if (i == 1)
            request.mutable_message()
                ->mutable_match_join_request()
                ->set_join_key(29);
        else if (i == 5)
            request.mutable_message()->mutable_session_state_request(
            );
        else
            request.mutable_message()
                ->mutable_match_status_request()
                ->set_ticket_id(aliceTicket);
        ASSERT_TRUE(h.service->execute(
            std::move(request),
            Harness::context(),
            [&, i](auto value)
            { results[i].emplace(std::move(value)); }
        ));
        // Join performs a real asynchronous Storage lookup before its
        // final Authority mutation. Establish the actual FIFO order.
        ASSERT_TRUE(h.until(
            [&]
            { return h.service->stats().authority.pending == i + 2; }
        )) << i;
    }
    EXPECT_EQ(h.dependencies.playerCalls, playerCalls + 1);
    EXPECT_EQ(h.service->stats().committedRevision, oldRevision);
    EXPECT_FALSE(earlier->has_value());
    for (const auto& result : results)
        EXPECT_FALSE(result.has_value());

    const auto resumed = Clock::now();
    unblockLobbySync();
    ASSERT_TRUE(h.until(
        [&]
        {
            return earlier->has_value() &&
                   std::all_of(
                       results.begin(),
                       results.end(),
                       [](const auto& result)
                       { return result.has_value(); }
                   );
        }
    ));
    ASSERT_TRUE(**earlier);
    for (std::size_t i = 0; i < results.size(); ++i)
    {
        ASSERT_TRUE(*results[i]) << i;
        EXPECT_EQ(
            (**results[i]).message().request_id(),
            requestIds[i]
        );
    }
    const auto revision = [&](std::size_t i)
    { return (**results[i]).committed_revision(); };
    EXPECT_GT(revision(0), (***earlier).committed_revision());
    for (const auto i : {1u, 2u, 3u})
        EXPECT_EQ(revision(i), revision(0));
    EXPECT_GT(revision(4), revision(3));
    EXPECT_GT(revision(5), revision(4));
    EXPECT_GT(revision(6), revision(5));

    const auto& bobReply = (**results[1]);
    ASSERT_TRUE(bobReply.message().has_match_join_response());
    const auto&
        bobState = bobReply.message().match_join_response().state();
    EXPECT_EQ(bobState.player_id(), bob.session().player_id());
    EXPECT_EQ(bobState.join_key(), 29u);
    EXPECT_EQ(bobState.mmr(), 1105u);
    EXPECT_GT(bobState.ticket_id(), aliceTicket);
    EXPECT_EQ(
        bobReply.session().session_id(),
        bob.session().session_id()
    );
    for (const auto i : {0u, 2u, 3u, 4u, 6u})
    {
        const auto& result = (**results[i]);
        ASSERT_TRUE(result.message().has_match_status_response());
        EXPECT_EQ(
            result.message()
                .match_status_response()
                .state()
                .ticket_id(),
            aliceTicket
        );
        EXPECT_EQ(
            result.message()
                .match_status_response()
                .state()
                .player_id(),
            alice.session().player_id()
        );
        EXPECT_EQ(
            result.session().session_id(),
            alice.session().session_id()
        );
    }
    EXPECT_TRUE((**results[5]).message().has_session_state_response()
    );

    DurableRooms durable;
    const auto meta = durableMetadata(h, &durable);
    ASSERT_EQ(durable.core.queue.entries.size(), 2u);
    EXPECT_EQ(durable.core.queue.metrics.joined, 2u);
    EXPECT_EQ(durable.core.queue.metrics.queued, 2u);
    EXPECT_EQ(durable.core.queue.metrics.rejected, 0u);
    ASSERT_TRUE(durable.core.queue.lastNow);
    EXPECT_GE(*durable.core.queue.lastNow, resumed);
    for (const auto& entry : durable.core.queue.entries)
    {
        const bool isAlice = entry.playerId.value() ==
                             alice.session().player_id();
        ASSERT_TRUE(
            isAlice ||
            entry.playerId.value() == bob.session().player_id()
        );
        EXPECT_EQ(
            entry.ticketId.value(),
            isAlice ? aliceTicket : bobState.ticket_id()
        );
        EXPECT_EQ(
            entry.sessionId.value(),
            isAlice ? alice.session().session_id()
                    : bob.session().session_id()
        );
        EXPECT_EQ(entry.joinKey, isAlice ? 19u : 29u);
        EXPECT_EQ(entry.mmr, isAlice ? 1100u : 1105u);
        EXPECT_TRUE(entry.active);
    }
    EXPECT_EQ(meta.transports_size(), 2);
}
