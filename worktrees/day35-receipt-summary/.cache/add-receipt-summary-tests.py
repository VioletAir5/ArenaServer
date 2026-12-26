from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-receipt-summary')
p=root/'tests/lobby/RoomMigrationTest.cpp';p.write_text(p.read_text()+r'''

TEST_F(RoomMigrationTest, WeakRecordsShareUnchangedRoomsWithoutRetainingPayload)
{
    create();
    const RoomIdentity other{8, 20};
    commit({RoomCreate{other, "other", image()}});
    auto prior = committed;
    const auto first = committed->weakRecord(key);
    const auto second = committed->weakRecord(other);
    const auto sameOwner = [](const auto& left, const auto& right)
    { return !left.owner_before(right) && !right.owner_before(left); };
    ASSERT_FALSE(first.expired());
    ASSERT_FALSE(second.expired());
    EXPECT_TRUE(committed->weakRecord({9999, 1}).expired());
    commit({RoomAccept{other, 1, input("other-input")}});
    EXPECT_TRUE(sameOwner(first, committed->weakRecord(key)));
    EXPECT_FALSE(sameOwner(second, committed->weakRecord(other)));
    EXPECT_FALSE(second.expired());
    prior.reset();
    EXPECT_TRUE(second.expired());
    EXPECT_FALSE(first.expired());
    commit({RoomAccept{key, 1, input("changed")}});
    EXPECT_TRUE(first.expired());
    EXPECT_FALSE(committed->weakRecord(key).expired());
}

TEST_F(RoomMigrationTest, RecoveredWeakRecordHasANewOwnershipIdentity)
{
    create();
    auto prior = committed;
    const auto old = committed->weakRecord(key);
    const auto revision = committed->revision();
    reopen();
    const auto recovered = committed->weakRecord(key);
    ASSERT_FALSE(old.expired());
    ASSERT_FALSE(recovered.expired());
    EXPECT_TRUE(old.owner_before(recovered) || recovered.owner_before(old));
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(*prior->find(key), *committed->find(key));
    prior.reset();
    EXPECT_TRUE(old.expired());
    EXPECT_FALSE(recovered.expired());
}
''')
p=root/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text();old='    std::chrono::milliseconds coordinatorPoll{2ms};';assert s.count(old)==1;s=s.replace(old,old+'\n    std::size_t coordinatorInflight{32};');old='        config.maxInflight = 32;';assert s.count(old)==1;s=s.replace(old,'        config.maxInflight = coordinatorInflight;')
s+=r'''

TEST(RoomCoordinator, UnrelatedWalKeepsReceiptIdentityAndWeakMemoDoesNotRetainIt)
{
    Stack s;
    const auto id = s.manual();
    const auto key = s.input(id, 1);
    s.tick(id);
    ASSERT_TRUE(s.until([&]
    {
        const auto stats = s.coordinator->stats();
        return !stats.inflight && !stats.rpcInflight && !stats.walInflight;
    }));
    const auto old = s.authority->snapshot()->directory->weakRecord(id);
    const auto receipt = s.authority->snapshot()->directory->find(id)->receipts.at(key);
    ASSERT_TRUE(receipt.applied);
    const auto revision = s.authority->snapshot()->revision;
    for (unsigned i = 0; i != 3; ++i)
        s.transact([](auto&, auto complete) { Stack::capture(complete); });
    ASSERT_TRUE(s.until([&]
    {
        const auto stats = s.coordinator->stats();
        return !stats.inflight && !stats.rpcInflight && !stats.walInflight;
    }));
    const auto current = s.authority->snapshot()->directory->weakRecord(id);
    EXPECT_FALSE(old.owner_before(current));
    EXPECT_FALSE(current.owner_before(old));
    EXPECT_GT(s.authority->snapshot()->revision, revision);
    const auto expires = Authority::Clock::time_point(std::chrono::nanoseconds(receipt.expiresAt));
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(expires - s.origin).count() + 1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    { return !s.authority->snapshot()->directory->find(id)->receipts.contains(key); }));
    EXPECT_TRUE(s.until([&] { return old.expired(); }));
    s.stopCoordinator();
}

TEST(RoomCoordinator, ReceiptMemoRechecksMixedExpiryAndRollbackBeforeData)
{
    Stack s;
    const auto id = s.manual();
    const auto first = s.input(id, 1);
    s.tick(id);
    s.elapsed += 100;
    const auto second = s.input(id, 2);
    s.tick(id);
    const auto pending = s.input(id, 3);
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_TRUE(before.receipts.at(first).applied);
    ASSERT_TRUE(before.receipts.at(second).applied);
    ASSERT_FALSE(before.receipts.at(pending).applied);
    std::int64_t firstExpiry = std::numeric_limits<std::int64_t>::max(), lastExpiry = 0;
    for (const auto& [key, receipt] : before.receipts)
    {
        (void)key;
        if (receipt.applied)
        {
            firstExpiry = std::min(firstExpiry, receipt.expiresAt);
            lastExpiry = std::max(lastExpiry, receipt.expiresAt);
        }
    }
    ASSERT_LT(firstExpiry, lastExpiry);
    const auto elapsedAt = [&](std::int64_t nanos)
    {
        return std::chrono::duration_cast<std::chrono::milliseconds>(
            Authority::Clock::time_point(std::chrono::nanoseconds(nanos)) - s.origin
        ).count();
    };
    // A real Create reply retains the sole Control job; no fake work or
    // callback substitutes for that physical loan.
    const auto other = s.reserve(9);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until([&]
    {
        const auto* route = s.authority->snapshot()->directory->find(id);
        return std::any_of(route->inbox.begin(), route->inbox.end(), [](const auto& item)
        { return item.operation.kind == RoomIngressKind::Tick; });
    }));
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies() { stack.stopCoordinator(); }
    } stop{s};
    s.proxyA = a.port();
    s.proxyB = b.port();
    a.holdMethod = b.holdMethod = "room.create";
    a.holdNext = b.holdNext = true;
    s.reload();
    s.coordinatorInflight = 1;
    s.elapsed = elapsedAt(firstExpiry) + 1;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); }));
    const auto revision = s.authority->snapshot()->revision;
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    EXPECT_EQ(s.authority->snapshot()->revision, revision);
    EXPECT_TRUE(s.authority->snapshot()->directory->find(id)->receipts.contains(first));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->image, before.image);
    // Expired entries remain pending Prune while later applied receipts
    // cross their own deadline; pending receipts never trigger pruning.
    s.elapsed = elapsedAt(lastExpiry) + 1;
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    EXPECT_EQ(s.authority->snapshot()->revision, revision);
    EXPECT_FALSE(s.authority->snapshot()->directory->find(id)->receipts.at(pending).applied);
    // Roll back before all applied expiries without any intervening WAL
    // publication. The same record must be reclassified as Data.
    s.elapsed = elapsedAt(firstExpiry) - 1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    { return s.authority->snapshot()->directory->find(id)->image.logicalTick > before.image.logicalTick; }));
    EXPECT_TRUE(bool(a.held) || bool(b.held));
    EXPECT_EQ(s.authority->snapshot()->directory->find(other), nullptr);
    const auto after = *s.authority->snapshot()->directory->find(id);
    EXPECT_TRUE(after.receipts.contains(first));
    EXPECT_TRUE(after.receipts.contains(second));
    EXPECT_TRUE(after.receipts.at(pending).applied);
    EXPECT_EQ(after.owner, before.owner);
    EXPECT_EQ(after.ownerEpoch, before.ownerEpoch);
    a.release();
    b.release();
    EXPECT_TRUE(s.until([&]
    { return s.authority->snapshot()->directory->find(other) != nullptr; }));
    s.stopCoordinator();
}
'''
# This file already used numeric limits only through transitive headers; make
# the new boundary calculation's dependency explicit.
if '#include <limits>' not in s:s=s.replace('#include <iostream>','#include <iostream>\n#include <limits>')
p.write_text(s)
print('ADDED_TWO_MIGRATION_TWO_COORDINATOR_CASES_NO_BUILD')