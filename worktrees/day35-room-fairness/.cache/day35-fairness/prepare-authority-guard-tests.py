from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-fairness/authority-scheduler-proposal'
test=(out/'LobbyAuthorityTest-green.cpp').read_text()
marker='TEST_F(\n    LobbyAuthorityTest,\n    RealSteadyDueDebtSurvivesHeldWalAndUsesTheOriginalCanonicalAckLag\n)'
extra=r'''TEST_F(
    LobbyAuthorityTest,
    FrozenManualTargetResumesAfterAbortAndDoesNotLeakToANewIncarnation
)
{
    open();
    const auto id = manual();
    call(
        [id](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomPrepare{id, 1, 1, "worker-b", 5'000'000'000LL}
            );
            work.roomChanges.push_back(RoomFreeze{id, 1, false});
            capture(pong());
        }
    );
    authority->requestTick();
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(authority->snapshot()->directory->find(id)->admittedTick, 0u);
    EXPECT_TRUE(authority->snapshot()->directory->find(id)->inbox.empty());
    call(
        [id](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomAbort{id, 1});
            capture(pong());
        }
    );
    ASSERT_TRUE(
        until(
            [&]
            { return authority->snapshot()->directory->find(id)->admittedTick == 1; }
        )
    );
    EXPECT_EQ(authority->snapshot()->directory->find(id)->ownerEpoch, 3u);
    auto applied = applyAcceptedCutoff(id);
    ASSERT_TRUE(await(applied));
    const auto old = *authority->snapshot()->directory->find(id);
    call(
        [id, old](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomRetire{id, old.owner, old.ownerEpoch, old.image.cursor,
                           roomImageFingerprint(id, old.image)}
            );
            capture(pong());
        }
    );
    ASSERT_EQ(authority->snapshot()->directory->find(id)->lifecycle,
              RoomRouteLifecycle::Retired);
    const auto replacement = manual(id.room);
    ASSERT_NE(replacement.incarnation, id.incarnation);
    EXPECT_EQ(authority->snapshot()->directory->find(replacement)->admittedTick, 0u);
    EXPECT_TRUE(authority->snapshot()->directory->find(replacement)->inbox.empty());
    authority->requestTick();
    ASSERT_TRUE(
        until(
            [&]
            {
                return authority->snapshot()->directory->find(replacement)
                           ->admittedTick == 1;
            }
        )
    );
    EXPECT_EQ(authority->snapshot()->directory->find(id)->admittedTick, 1u);
}

TEST_F(
    LobbyAuthorityTest,
    StopDrainsTheAdmittedRoundWriteWithoutStartingItsContinuation
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    const auto before = authority->snapshot();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    authority->stop();
    EXPECT_FALSE(authority->stats().stopped);
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    std::uint64_t admitted = 0;
    for (const auto id : ids)
        admitted += authority->snapshot()->directory->find(id)->admittedTick;
    EXPECT_EQ(admitted, 2u);
    EXPECT_EQ(authority->snapshot()->revision, before->revision + 1);
    EXPECT_TRUE(authority->stats().journal.closed);
    EXPECT_EQ(authority->stats().pending, 0u);
}

'''
assert test.count(marker)==1
test=test.replace(marker,extra+marker)
# Preserve 64-bit timestamps and counters in GTest XML.
test=test.replace('std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       heldAt.time_since_epoch()).count());','std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       heldAt.time_since_epoch()).count()));')
test=test.replace('std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       releaseAfter.time_since_epoch()).count());','std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       releaseAfter.time_since_epoch()).count()));')
test=test.replace('RecordProperty("captured_due_before_release", held.autoDue);','RecordProperty("captured_due_before_release", std::to_string(held.autoDue));')
test=test.replace('std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       Authority::Clock::now().time_since_epoch()).count());','std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(\n                       Authority::Clock::now().time_since_epoch()).count()));')
test=test.replace('                   completed.maxAutoAckLagNanos);','                   std::to_string(completed.maxAutoAckLagNanos));')
(out/'LobbyAuthorityTest-green.cpp').write_text(test)
print('prepared guards and lossless timestamp properties')
