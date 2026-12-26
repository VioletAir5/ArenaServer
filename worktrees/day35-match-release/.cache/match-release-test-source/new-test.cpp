TEST(
    LobbyServiceTest,
    MatchStatusCompletesOnExactDurableCreateWithoutSecondMutation
)
{
    std::optional<Execute> result;
    Harness h(false);
    CreateReplyGate a(h.io, h.workers[0]->port());
    CreateReplyGate b(h.io, h.workers[1]->port());
    struct ReleaseAndStopBeforeGates
    {
        Harness& harness;
        CreateReplyGate& a;
        CreateReplyGate& b;
        ~ReleaseAndStopBeforeGates()
        {
            unblockLobbySync();
            a.release();
            b.release();
            harness.stop();
        }
    } cleanup{h, a, b};
    h.config.rooms.nodes[0].endpoint.port(a.port());
    h.config.rooms.nodes[1].endpoint.port(b.port());
    h.config.pollInterval = 1000ms;
    h.config.authority.observeTimings = true;
    h.start();
    const auto alice = h.login("alice", 1, "release-status-alice-01");
    const auto bob = h.login("bob", 2, "release-status-bob-0001");
    std::array<wire::MatchTicket, 2> admitted;
    for (std::size_t i = 0; i < admitted.size(); ++i)
    {
        const auto& session = i ? bob : alice;
        auto join = h.request(i + 1, &session);
        join.mutable_message()
            ->mutable_match_join_request()
            ->set_join_key(29);
        const auto joined = h.execute(std::move(join));
        ASSERT_TRUE(joined);
        ASSERT_TRUE(joined->message().has_match_join_response());
        admitted[i] = joined->message().match_join_response().state();
        ASSERT_NE(admitted[i].ticket_id(), 0u);
    }
    ASSERT_TRUE(h.until([&] { return a.waiting() || b.waiting(); }));
    ASSERT_NE(a.waiting(), b.waiting());
    const auto created = a.waiting() ? a.reply() : b.reply();
    ASSERT_NE(created.image().room_id(), 0u);
    ASSERT_NE(created.image().incarnation(), 0u);
    ASSERT_EQ(h.service->stats().matchedPairs, 1u);
    ASSERT_EQ(h.service->stats().roomActors, 0u);
    const auto before = h.service->stats();
    constexpr auto statusIndex = static_cast<std::size_t>(
        LobbyAuthority::TimingJob::MatchStatus
    );
    ASSERT_EQ(
        before.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        0u
    );
    auto status = h.request(1, &alice);
    const auto requestId = status.message().request_id();
    status.mutable_message()
        ->mutable_match_status_request()
        ->set_ticket_id(admitted[0].ticket_id());
    ASSERT_TRUE(h.service->execute(
        std::move(status),
        Harness::context(1s),
        [&](auto value) { result.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.service->stats();
            return stats.authority.timing.jobs[statusIndex]
                           .queuedToSelected.count == 1 &&
                   stats.committedRevision >
                       before.committedRevision &&
                   !stats.authority.pending &&
                   !stats.authority.writeInFlight;
        }
    ));
    ASSERT_FALSE(result.has_value());
    ASSERT_EQ(h.service->stats().roomActors, 0u);
    const auto waiting = h.service->stats();
    {
        std::lock_guard lock(lobbySyncMutex);
        createSyncAfter = waiting.authority.journal.fileBytes;
        createSyncHeld = false;
        releaseLobbySync = false;
        holdCreateSync = true;
    }
    a.release();
    b.release();
    ASSERT_TRUE(h.until([] { return createSyncHeld.load(); }));
    const auto unpublished = h.service->stats();
    EXPECT_EQ(
        unpublished.committedRevision,
        waiting.committedRevision
    );
    EXPECT_EQ(unpublished.roomActors, 0u);
    EXPECT_EQ(
        unpublished.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        1u
    );
    EXPECT_EQ(
        unpublished.matchStatusesOnPublication,
        before.matchStatusesOnPublication
    );
    EXPECT_FALSE(result.has_value());
    const auto releaseRevision = unpublished.committedRevision + 1;
    unblockLobbySync();
    // The one-second fallback cannot explain the source-counted wake.
    ASSERT_TRUE(h.until([&] { return result.has_value(); }, 500ms));
    ASSERT_TRUE(*result);
    ASSERT_TRUE((*result)->message().has_match_status_response());
    EXPECT_EQ((*result)->message().request_id(), requestId);
    EXPECT_EQ((*result)->committed_revision(), releaseRevision);
    EXPECT_EQ(
        (*result)->session().player_id(),
        alice.session().player_id()
    );
    EXPECT_EQ(
        (*result)->session().session_id(),
        alice.session().session_id()
    );
    EXPECT_EQ((*result)->session().epoch(), alice.session().epoch());
    EXPECT_EQ(
        (*result)->session().room_id(),
        created.image().room_id()
    );
    const auto
        ticket = (*result)->message().match_status_response().state();
    EXPECT_EQ(ticket.player_id(), admitted[0].player_id());
    EXPECT_EQ(ticket.ticket_id(), admitted[0].ticket_id());
    EXPECT_EQ(ticket.join_key(), 29u);
    EXPECT_EQ(ticket.mmr(), 1100u);
    EXPECT_EQ(ticket.state(), wire::MATCH_TICKET_ASSIGNED);
    EXPECT_FALSE(ticket.active());
    EXPECT_EQ(ticket.remaining_ms(), 0u);
    EXPECT_NE(ticket.match_id(), 0u);
    EXPECT_EQ(ticket.room_id(), created.image().room_id());
    EXPECT_EQ(ticket.opponent_player_id(), bob.session().player_id());
    EXPECT_EQ(ticket.opponent_ticket_id(), admitted[1].ticket_id());
    const auto completed = h.service->stats();
    EXPECT_EQ(
        completed.matchStatusesOnPublication,
        before.matchStatusesOnPublication + 1
    );
    EXPECT_EQ(
        completed.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        1u
    );
    EXPECT_EQ(
        completed.authority.timing.jobs[statusIndex]
            .cancelledOrExpired,
        0u
    );

    DurableRooms durable;
    const auto metadata = durableMetadata(h, &durable);
    ASSERT_EQ(durable.core.queue.entries.size(), 2u);
    EXPECT_EQ(durable.core.queue.metrics.matchedPairs, 1u);
    EXPECT_EQ(durable.core.queue.metrics.releasedPairs, 1u);
    EXPECT_EQ(durable.core.queue.metrics.rejected, 0u);
    const auto entry = std::find_if(
        durable.core.queue.entries.begin(),
        durable.core.queue.entries.end(),
        [&](const auto& value)
        { return value.ticketId.value() == ticket.ticket_id(); }
    );
    ASSERT_NE(entry, durable.core.queue.entries.end());
    ASSERT_TRUE(entry->finished);
    ASSERT_TRUE(entry->reclaimFrom);
    ASSERT_TRUE(entry->roomId);
    EXPECT_EQ(entry->playerId.value(), alice.session().player_id());
    EXPECT_EQ(entry->sessionId.value(), alice.session().session_id());
    EXPECT_EQ(entry->roomId->value(), ticket.room_id());
    EXPECT_EQ(entry->matchId, ticket.match_id());
    EXPECT_FALSE(entry->active);
    const auto waited = std::chrono::duration_cast<
                            std::chrono::milliseconds>(
                            *entry->finished - entry->admitted
    )
                            .count();
    ASSERT_GE(waited, 0);
    EXPECT_EQ(ticket.waited_ms(), static_cast<std::uint64_t>(waited));
    const auto& policy = durable.core.queue.policy;
    const auto steps = static_cast<std::uint64_t>(waited) /
                       static_cast<std::uint64_t>(
                           policy.expansionInterval.count()
                       );
    const auto window = std::min<std::uint64_t>(
        policy.maximumWindow,
        policy.initialWindow + steps * policy.expansionStep
    );
    EXPECT_EQ(ticket.window(), window);
    const RoomIdentity id{
        created.image().room_id(),
        created.image().incarnation()};
    const auto image = durable.images.find(id);
    ASSERT_NE(image, durable.images.end());
    ASSERT_TRUE(image->second.managed);
    const auto& allocation = image->second.managed->allocation;
    EXPECT_EQ(allocation.matchId, ticket.match_id());
    const std::array sessions{alice.session(), bob.session()};
    for (const auto& session : sessions)
    {
        EXPECT_TRUE(std::any_of(
            allocation.members.begin(),
            allocation.members.end(),
            [&](const auto& member)
            {
                return member.playerId.value() ==
                           session.player_id() &&
                       member.sessionId.value() ==
                           session.session_id();
            }
        ));
        const auto current = std::find_if(
            durable.core.registry.entries.begin(),
            durable.core.registry.entries.end(),
            [&](const auto& value) {
                return value.snapshot.playerId.value() ==
                       session.player_id();
            }
        );
        ASSERT_NE(current, durable.core.registry.entries.end());
        EXPECT_EQ(
            current->snapshot.sessionId.value(),
            session.session_id()
        );
        ASSERT_TRUE(current->snapshot.roomId);
        EXPECT_EQ(
            current->snapshot.roomId->value(),
            ticket.room_id()
        );
        EXPECT_TRUE(current->leaseValid);
        EXPECT_EQ(current->snapshot.presence, Presence::Online);
        EXPECT_TRUE(std::any_of(
            allocation.members.begin(),
            allocation.members.end(),
            [&](const auto& member)
            {
                return member.playerId ==
                           current->snapshot.playerId &&
                       member.sessionId ==
                           current->snapshot.sessionId &&
                       member.epoch == current->snapshot.roomEpoch;
            }
        ));
        const auto transport = std::find_if(
            metadata.transports().begin(),
            metadata.transports().end(),
            [&](const auto& value)
            { return value.player_id() == session.player_id(); }
        );
        ASSERT_NE(transport, metadata.transports().end());
        EXPECT_EQ(transport->epoch(), session.epoch());
        EXPECT_GT(transport->lease_deadline_nanos(), 0);
    }
}
