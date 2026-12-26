from pathlib import Path
import difflib,json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-fairness/authority-scheduler-proposal'
test=(out/'LobbyAuthorityTest-red.cpp').read_text()
marker='    void ready(RoomIdentity id)\n'
helper=r'''    Pending applyAcceptedCutoff(RoomIdentity id)
    {
        const auto base = authority->snapshot();
        const auto* route = base->directory->find(id);
        const auto image = base->roomImages.at(id);
        auto tick = std::find_if(
            route->inbox.begin(), route->inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
        if (tick == route->inbox.end())
            throw std::runtime_error("durable cutoff missing");
        auto cutoff = service::room::wire::decodeCutoff(
            tick->operation.payload
        );
        if (!cutoff)
            throw std::runtime_error("durable cutoff invalid");
        for (auto input = route->inbox.begin(); input != tick; ++input)
        {
            auto command = service::room::wire::decodeCommand(
                input->operation.payload
            );
            if (!command)
                throw std::runtime_error("durable command invalid");
            cutoff->commands.push_back(std::move(*command));
        }
        auto proposal = service::room::RoomRuntime::step(*image, *cutoff);
        if (!proposal)
            throw std::runtime_error("accepted cutoff could not execute");
        const auto value = workerImage(proposal->image, tick->sequence);
        std::vector<RoomAppliedReply> replies;
        for (const auto& input : route->inbox)
        {
            if (input.sequence > tick->sequence)
                break;
            replies.push_back(
                {input.sequence,
                 input.operation.kind == RoomIngressKind::Tick
                     ? std::string{}
                     : pong(value.checksum).SerializeAsString()}
            );
        }
        std::optional<RoomReplayExtent> replay;
        if (proposal->replay)
        {
            auto encoded = service::room::wire::encodeReplayLog(
                {image->policy.actor, image->actor, {*proposal->replay}}
            );
            if (!encoded)
                throw std::runtime_error("accepted replay encoding failed");
            replay = RoomReplayExtent{
                proposal->replay->tick, proposal->replay->tick,
                std::move(*encoded)
            };
        }
        return submit(
            [id, owner = route->owner, epoch = route->ownerEpoch,
             value, replies, replay](auto& work, auto capture)
            {
                work.roomChanges.push_back(
                    RoomApply{id, owner, epoch, value, replies, replay}
                );
                capture(pong(value.checksum));
            }
        );
    }
'''
assert test.count(marker)==1
test=test.replace(marker,helper+marker)
marker='TEST_F(\n    LobbyAuthorityTest,\n    OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl\n)'
addition=r'''TEST_F(
    LobbyAuthorityTest,
    RealSteadyDueDebtSurvivesHeldWalAndUsesTheOriginalCanonicalAckLag
)
{
    open();
    const auto id = manual();
    close();
    config.autoTicks = true;
    milliseconds = 777;
    open();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    const auto heldAt = Authority::Clock::now();
    const auto releaseAfter = heldAt + 175ms;
    ASSERT_TRUE(
        until(
            [&]
            {
                return Authority::Clock::now() >= releaseAfter &&
                       authority->stats().autoDue >= 3;
            }
        )
    );
    const auto held = authority->stats();
    EXPECT_EQ(held.autoAdmitted, 0u);
    EXPECT_EQ(held.autoApplied, 0u);
    EXPECT_EQ(held.pendingAutoDebt, held.autoDue);
    EXPECT_EQ(authority->snapshot()->directory->find(id)->admittedTick, 0u);
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->logicalCutoff, 0u);
    RecordProperty("original_due_hold_start_ns",
                   std::chrono::duration_cast<std::chrono::nanoseconds>(
                       heldAt.time_since_epoch()).count());
    RecordProperty("release_not_before_ns",
                   std::chrono::duration_cast<std::chrono::nanoseconds>(
                       releaseAfter.time_since_epoch()).count());
    RecordProperty("captured_due_before_release", held.autoDue);
    unblockSync();
    ASSERT_TRUE(
        until([&] { return authority->stats().autoAdmitted >= 1; })
    );
    for (std::uint64_t ordinal = 1; ordinal <= held.autoDue; ++ordinal)
    {
        ASSERT_TRUE(
            until(
                [&]
                {
                    return authority->snapshot()->directory->find(id)
                               ->admittedTick >= ordinal;
                }
            )
        );
        const auto* route = authority->snapshot()->directory->find(id);
        ASSERT_EQ(route->admittedTick, ordinal);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, ordinal);
        const auto beforeApply = authority->stats().autoApplied;
        auto applied = applyAcceptedCutoff(id);
        ASSERT_TRUE(await(applied));
        EXPECT_EQ(authority->stats().autoApplied, beforeApply + 1);
        EXPECT_EQ(
            authority->snapshot()->roomImages.at(id)->logicalCutoff,
            ordinal
        );
    }
    const auto completed = authority->stats();
    EXPECT_GE(completed.autoApplied, held.autoDue);
    EXPECT_EQ(
        completed.pendingAutoDebt, completed.autoDue - completed.autoApplied
    );
    EXPECT_GE(completed.maxAutoAckLagNanos, 175'000'000u);
    RecordProperty("last_canonical_ack_observed_ns",
                   std::chrono::duration_cast<std::chrono::nanoseconds>(
                       Authority::Clock::now().time_since_epoch()).count());
    RecordProperty("max_original_due_to_canonical_ack_ns",
                   completed.maxAutoAckLagNanos);
    const auto last = authority->snapshot()->roomImages.at(id)->logicalCutoff;
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(authority->stats().autoDue, 0u);
    EXPECT_EQ(authority->stats().autoApplied, 0u);
    EXPECT_EQ(authority->snapshot()->roomImages.at(id)->logicalCutoff, last);
}

'''
assert test.count(marker)==1
test=test.replace(marker,addition+marker)
old='''    EXPECT_EQ(admitted, 2u);
    tick();'''
assert test.count(old)==1
test=test.replace(old,'''    // One logical round continues through multiple bounded WAL writes.
    ASSERT_TRUE(
        until(
            [&]
            {
                return std::all_of(
                    ids.begin(), ids.end(),
                    [&](auto id)
                    {
                        return authority->snapshot()->directory->find(id)
                                   ->admittedTick == 1;
                    }
                );
            }
        )
    );
    tick();''')
# Remove now-unused local count from the prior one-batch expectation.
old='''    std::size_t admitted = 0;
    for (const auto id : ids)
        admitted += !authority->snapshot()
                         ->directory->find(id)
                         ->inbox.empty();
'''
assert test.count(old)==1
test=test.replace(old,'')
(out/'LobbyAuthorityTest-green.cpp').write_text(test)
print(json.dumps({'greenTestBytes':len(test)}))
