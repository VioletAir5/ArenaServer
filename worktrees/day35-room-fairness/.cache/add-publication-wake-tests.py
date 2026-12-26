from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
a=root/'tests/lobby/LobbyAuthorityTest.cpp'
a.write_text(a.read_text()+r'''

TEST_F(LobbyAuthorityTest, PublicationWakeCatchesUpAndWaitsForRealWalAck)
{
    open();
    const auto id = manual();
    auto count = std::make_shared<std::size_t>(0);
    auto last = std::make_shared<std::uint64_t>(0);
    auto invalid = std::make_shared<bool>(false);
    const auto observer = [this, count, last, invalid]
    {
        const auto snapshot = authority->snapshot();
        if (!snapshot || !authority->stats().ready)
            *invalid = true;
        else
            *last = snapshot->revision;
        ++*count;
    };
    auto subscribed = authority->subscribePublications(observer);
    ASSERT_TRUE(subscribed);
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(*last, authority->snapshot()->revision);
    const auto before = authority->snapshot();
    holdWal();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    EXPECT_EQ(*count, 2);
    EXPECT_EQ(*last, committed->committed->revision);
    (*subscribed)();
    close();
    *count = 0;
    authority = std::make_unique<Authority>(context.get_executor(), config);
    ASSERT_FALSE(authority->stats().ready);
    auto recovering = authority->subscribePublications(observer);
    ASSERT_TRUE(recovering);
    EXPECT_EQ(*count, 0);
    ASSERT_TRUE(until([&] { return authority->stats().ready; }));
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(*last, committed->committed->revision);
    EXPECT_FALSE(*invalid);
    (*recovering)();
}

TEST_F(LobbyAuthorityTest, PublicationCancelReleasesCaptureAndKeepsNewEntry)
{
    open();
    auto retained = std::make_shared<int>(7);
    std::weak_ptr<int> lifetime = retained;
    auto old = authority->subscribePublications([retained] {});
    ASSERT_TRUE(old);
    retained.reset();
    EXPECT_FALSE(lifetime.expired());
    auto occupied = authority->subscribePublications([] {});
    ASSERT_FALSE(occupied);
    EXPECT_EQ(occupied.error(), Authority::Error::Capacity);
    (*old)();
    EXPECT_TRUE(lifetime.expired());
    auto calls = std::make_shared<std::size_t>(0);
    auto next = authority->subscribePublications([calls] { ++*calls; });
    ASSERT_TRUE(next);
    EXPECT_EQ(*calls, 1);
    (*old)();
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(*calls, 2);
    (*next)();
    auto invalid = authority->subscribePublications({});
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Authority::Error::InvalidState);
    authority->stop();
    auto stopped = authority->subscribePublications([] {});
    ASSERT_FALSE(stopped);
    EXPECT_EQ(stopped.error(), Authority::Error::Unavailable);
}

TEST_F(LobbyAuthorityTest, PublicationExceptionCannotUndoAckOrNotifyFailedSync)
{
    open();
    auto calls = std::make_shared<std::size_t>(0);
    const auto failures = authority->stats().callbackFailures;
    auto subscribed = authority->subscribePublications([calls]
    {
        ++*calls;
        throw std::runtime_error("optional publication observer failed");
    });
    ASSERT_TRUE(subscribed);
    EXPECT_EQ(authority->stats().callbackFailures, failures + 1);
    const auto committed = call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(authority->snapshot(), committed.committed);
    EXPECT_TRUE(authority->stats().ready);
    EXPECT_EQ(*calls, 2);
    EXPECT_EQ(authority->stats().callbackFailures, failures + 2);
    failNextSync = true;
    auto failed = submit([](auto&, auto capture) { capture(pong()); });
    EXPECT_FALSE(await(failed));
    EXPECT_EQ(authority->snapshot(), committed.committed);
    EXPECT_EQ(*calls, 2);
    EXPECT_TRUE(authority->stats().failed);
    (*subscribed)();
}

TEST_F(LobbyAuthorityTest, CancelledAcquiredPublicationMayFinishAfterReplacement)
{
    open();
    struct Gate
    {
        std::mutex mutex;
        std::condition_variable changed;
        std::atomic<unsigned> calls{0};
        bool entered{false}, released{false};
    };
    auto gate = std::make_shared<Gate>();
    auto old = authority->subscribePublications([gate]
    {
        if (gate->calls.fetch_add(1) == 0)
            return;
        std::unique_lock lock(gate->mutex);
        gate->entered = true;
        gate->changed.notify_all();
        gate->changed.wait(lock, [&] { return gate->released; });
    });
    ASSERT_TRUE(old);
    auto pending = submit([](auto&, auto capture) { capture(pong()); });
    std::thread owner([&]
    {
        context.restart();
        context.run();
    });
    bool entered = false;
    {
        std::unique_lock lock(gate->mutex);
        entered = gate->changed.wait_for(lock, 4s, [&] { return gate->entered; });
    }
    // The publisher has acquired the old callback. Cancellation must not
    // wait for its body, nor remove the replacement's distinct entry.
    (*old)();
    auto calls = std::make_shared<std::atomic<unsigned>>(0);
    auto next = authority->subscribePublications([calls] { ++*calls; });
    (*old)();
    {
        std::lock_guard lock(gate->mutex);
        gate->released = true;
    }
    gate->changed.notify_all();
    owner.join();
    ASSERT_TRUE(entered);
    ASSERT_TRUE(next);
    EXPECT_EQ(calls->load(), 1);
    EXPECT_TRUE(await(pending));
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(calls->load(), 2);
    EXPECT_EQ(gate->calls.load(), 2);
    (*next)();
}
''')
p=root/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text()
s=s.replace('    boost::asio::io_context io;\n    std::filesystem::path directory;', '''    boost::asio::io_context io;
    /// Tests may pause only Authority recovery while the real Co drains.
    std::unique_ptr<boost::asio::io_context> authorityIo;
    bool driveAuthority{true};
    std::chrono::milliseconds coordinatorPoll{2ms};
    std::filesystem::path directory;''',1)
s=s.replace('        config.poll = 2ms;','        config.poll = coordinatorPoll;',1)
s=s.replace('            io.run_for(1ms);\n            std::this_thread::sleep_for(1ms);','''            io.run_for(1ms);
            if (authorityIo && driveAuthority)
            {
                authorityIo->restart();
                authorityIo->poll();
            }
            std::this_thread::sleep_for(1ms);''',1)
s=s.replace('    ~Stack()\n    {\n        stopCoordinator();','    ~Stack()\n    {\n        driveAuthority = true;\n        stopCoordinator();',1)
s+=r'''

TEST(RoomCoordinator, PublicationRunsTickBeforeTheFirstPollCanBeDue)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    s.coordinatorPoll = 100ms;
    const auto started = Authority::Clock::now();
    const auto earliestPoll = started + s.coordinatorPoll;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&]
    {
        const auto stats = s.coordinator->stats();
        return stats.ready && stats.healthyWorkers == 2 &&
               !stats.inflight && !stats.rpcInflight && !stats.walInflight;
    }));
    s.io.restart();
    s.io.poll();
    ASSERT_LT(Authority::Clock::now(), earliestPoll)
        << "fixture qualification exceeded the original poll window";
    const auto before = s.authority->snapshot()->directory->find(id)->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    bool applied = false;
    auto observed = Authority::Clock::now();
    while (observed < earliestPoll)
    {
        s.io.restart();
        s.io.poll();
        observed = Authority::Clock::now();
        applied = s.authority->snapshot()->directory->find(id)->image.logicalTick > before;
        if (applied)
            break;
        std::this_thread::sleep_for(100us);
    }
    const auto nanos = [](auto time)
    { return std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count(); };
    RecordProperty("coordinator_constructor_before_ns", std::to_string(nanos(started)));
    RecordProperty("first_poll_earliest_due_ns", std::to_string(nanos(earliestPoll)));
    RecordProperty("tick_observed_ns", std::to_string(nanos(observed)));
    RecordProperty("actual_applied_before_poll", applied && observed < earliestPoll);
    EXPECT_TRUE(applied);
    EXPECT_LT(observed, earliestPoll);
    s.stopCoordinator();
}

TEST(RoomCoordinator, OccupiedPublicationSlotKeepsPollingAndRetriesAfterCancel)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    auto calls = std::make_shared<unsigned>(0);
    auto occupied = s.authority->subscribePublications([calls] { ++*calls; });
    ASSERT_TRUE(occupied);
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().ready; }));
    const auto before = s.authority->snapshot()->directory->find(id)->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until([&]
    { return s.authority->snapshot()->directory->find(id)->image.logicalTick > before; }));
    EXPECT_GT(*calls, 1);
    (*occupied)();
    bool rebound = false;
    ASSERT_TRUE(s.until([&]
    {
        auto probe = s.authority->subscribePublications([] {});
        if (probe)
            (*probe)();
        else
            rebound = probe.error() == Authority::Error::Capacity;
        return rebound;
    }));
    (*occupied)();
    auto stillBound = s.authority->subscribePublications([] {});
    if (stillBound)
        (*stillBound)();
    ASSERT_FALSE(stillBound);
    EXPECT_EQ(stillBound.error(), Authority::Error::Capacity);
    s.stopCoordinator();
    auto available = s.authority->subscribePublications([] {});
    ASSERT_TRUE(available);
    (*available)();
}

TEST(RoomCoordinator, ReplacementBeforeRecoveryReadyIgnoresTheStoppedGeneration)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until([&]
    { return !s.authority->snapshot()->directory->find(id)->inbox.empty(); }));
    s.authority->stop();
    ASSERT_TRUE(s.until([&] { return s.authority->stats().stopped; }));
    s.authority.reset();
    s.authorityIo = std::make_unique<boost::asio::io_context>();
    s.driveAuthority = false;
    Authority::Config config;
    config.bootId = "same-test-boot";
    config.journal.directory = s.directory / "lobby";
    config.autoTicks = false;
    config.rooms.maxPendingPerRoom = 256;
    config.now = [&s] { return s.now(); };
    config.wallNow = [] { return std::int64_t{1700000000}; };
    s.authority = std::make_unique<Authority>(s.authorityIo->get_executor(), std::move(config));
    s.openCoordinator();
    auto stopped = std::move(s.coordinator);
    stopped->stop();
    ASSERT_TRUE(s.until([&] { return stopped->stats().stopped; }));
    EXPECT_FALSE(s.authority->stats().ready);
    s.openCoordinator();
    ASSERT_TRUE(s.until([&]
    { return s.coordinator->stats().healthyWorkers == 2 && !s.coordinator->stats().rpcInflight; }));
    EXPECT_FALSE(s.authority->stats().ready);
    s.driveAuthority = true;
    ASSERT_TRUE(s.until([&]
    {
        const auto snapshot = s.authority->snapshot();
        return snapshot && snapshot->directory->find(id)->image.logicalTick > before.image.logicalTick;
    }));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->owner, before.owner);
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->ownerEpoch, before.ownerEpoch);
    s.transact([](auto&, auto complete) { Stack::capture(complete); });
    s.until([] { return false; }, 20ms);
    EXPECT_TRUE(stopped->stats().stopped);
    EXPECT_EQ(stopped->stats().rpcInflight, 0);
    EXPECT_EQ(stopped->stats().inflight, 0);
    EXPECT_EQ(stopped->stats().walInflight, 0);
    s.stopCoordinator();
}
'''
p.write_text(s)
print('ADDED_AUTHORITY4_COORDINATOR3_NO_BUILD')