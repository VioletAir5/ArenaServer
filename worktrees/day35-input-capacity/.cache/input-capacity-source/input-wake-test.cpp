TEST(
    LobbyServiceTest,
    RoomInputRepliesWakeOnDurablePublicationBeforeServicePoll
)
{
    std::optional<Execute> completed;
    Harness h(false);
    h.config.pollInterval = 500ms;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    const auto before = h.service->stats();
    auto input = h.request(1, &match.alice);
    const auto requestId = input.message().request_id();
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(match.incarnation);
    command->set_membership_epoch(match.aliceEpoch);
    command->set_seq(1);
    command->set_dx(1);
    command->set_dy(-1);
    ASSERT_TRUE(h.service->execute(
        std::move(input),
        Harness::context(1s),
        [&](auto response) { completed.emplace(std::move(response)); }
    ));
    // Counter provenance identifies publication even when an existing
    // fallback poll is near; no extra timer is introduced.
    ASSERT_TRUE(h.until([&] { return completed.has_value(); }, 250ms)
    );
    ASSERT_TRUE(*completed);
    ASSERT_TRUE((*completed)->message().has_room_input_response());
    EXPECT_EQ((*completed)->message().request_id(), requestId);
    const auto&
        response = (*completed)->message().room_input_response();
    EXPECT_EQ(response.result(), wire::ROOM_INPUT_APPLIED);
    EXPECT_EQ(response.state().room_id(), match.room);
    EXPECT_EQ(response.state().incarnation(), match.incarnation);
    const auto player = std::find_if(
        response.state().players().begin(),
        response.state().players().end(),
        [&](const auto& value) {
            return value.player_id() ==
                   match.alice.session().player_id();
        }
    );
    ASSERT_NE(player, response.state().players().end());
    EXPECT_EQ(
        player->session_id(),
        match.alice.session().session_id()
    );
    EXPECT_EQ(player->member_epoch(), match.aliceEpoch);
    EXPECT_EQ(player->last_seq(), 1u);
    EXPECT_GT(
        (*completed)->committed_revision(),
        before.committedRevision
    );
    const auto after = h.service->stats();
    EXPECT_EQ(
        after.roomInputsOnPublication,
        before.roomInputsOnPublication + 1
    );
    EXPECT_EQ(
        after.readyReceiptsOnPublication,
        before.readyReceiptsOnPublication
    );
    EXPECT_EQ(
        after.readyWaitCompleted.count,
        before.readyWaitCompleted.count
    );
    EXPECT_EQ(
        after.readyWaitAbandoned.count,
        before.readyWaitAbandoned.count
    );
    EXPECT_EQ(after.roomInputServiceOverloaded, 0u);
}
