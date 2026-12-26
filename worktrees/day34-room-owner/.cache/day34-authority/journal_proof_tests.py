from pathlib import Path
p=Path('tests/shared/persistence/AtomicJournalTest.cpp'); s=p.read_text(); s=s.replace('#include <stdexcept>','#include <stdexcept>\n#include <span>',1); s=s.replace('std::atomic<bool> failNextWalSync{false};','std::atomic<bool> failNextWalSync{false};\nstd::atomic<bool> holdNextWalSync{false}, walSyncHeld{false}, releaseWalSync{true};',1)
s=s.replace('    if (failNextWalSync.load())','    if (failNextWalSync.load() || holdNextWalSync.load())',1)
old='''                .ends_with("/authority.wal") &&
            failNextWalSync.exchange(false))
        {
            ++injectedSyncFailures;
            errno = EIO;
            return -1;
        }'''
new='''                .ends_with("/authority.wal"))
        {
            if (holdNextWalSync.exchange(false))
            {
                walSyncHeld = true;
                while (!releaseWalSync.load())
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
            if (failNextWalSync.exchange(false))
            {
                ++injectedSyncFailures;
                errno = EIO;
                return -1;
            }
        }'''; assert old in s; s=s.replace(old,new,1)
marker='TEST('; index=s.index(marker,s.index('struct Harness'))
tests='''struct HeldWalSync
{
    HeldWalSync()
    {
        releaseWalSync = false;
        walSyncHeld = false;
        holdNextWalSync = true;
    }
    ~HeldWalSync()
    {
        releaseWalSync = true;
        holdNextWalSync = false;
    }
};

TEST(AtomicJournalTest, NamespaceProofWaitsForRealSyncAndDoesNotRetainItsBase)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"room/a", "old"}, {"core/a", "old"}}));
    auto base = owner.store->snapshot();
    const std::weak_ptr<const Store::Snapshot> weak = base;
    const std::vector<Store::Mutation> expected{{"room/a", "new"}, {"room/b", "added"}};
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto delivered = result->get_future();
    HeldWalSync held;
    ASSERT_TRUE(owner.store->commit(base->revision,
        {{"core/a", "new"}, {"room/a", "new"}, {"room/b", "added"}},
        [result](auto value) { result->set_value(value); }));
    ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
    EXPECT_EQ(owner.store->snapshot(), base);
    EXPECT_EQ(delivered.wait_for(0ms), std::future_status::timeout);
    EXPECT_FALSE(base->verifiesNamespaceTransition(*base, "room/", expected));
    EXPECT_TRUE(base->verifiesNamespaceTransition(*base, "room/", {}));
    releaseWalSync = true;
    ASSERT_EQ(delivered.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(delivered.get());
    const auto current = owner.store->snapshot();
    ASSERT_EQ(current->revision, base->revision + 1);
    EXPECT_TRUE(current->verifiesNamespaceTransition(*base, "room/", expected));
    const Store::Snapshot detached{base->revision, base->values};
    EXPECT_FALSE(current->verifiesNamespaceTransition(detached, "room/", expected));
    base.reset();
    EXPECT_TRUE(until([&] { return weak.expired(); }));
    EXPECT_EQ(current->values.at("room/b"), "added");
}

TEST(AtomicJournalTest, NamespaceProofChecksEffectiveChangesAndRejectsMalformedCandidates)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}, {"room/b", "two"}}));
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(owner.commit(1, {{"core/a", "other"}, {"room/a", "one"},
        {"room/missing", std::nullopt}, {"roomish/a", "outside"}}));
    const auto same = owner.store->snapshot();
    EXPECT_TRUE(same->verifiesNamespaceTransition(*base, "room/", {}));
    const std::vector<Store::Mutation> noop{{"room/a", "one"}, {"room/missing", std::nullopt}};
    EXPECT_TRUE(same->verifiesNamespaceTransition(*base, "room/", noop));
    EXPECT_FALSE(same->verifiesNamespaceTransition(*same, "room/", noop));
    const std::vector<Store::Mutation> foreign{{"core/a", "other"}};
    const std::vector<Store::Mutation> duplicates{{"room/a", "one"}, {"room/a", "one"}};
    const std::vector<Store::Mutation> unsorted{{"room/b", "two"}, {"room/a", "one"}};
    EXPECT_FALSE(same->verifiesNamespaceTransition(*base, "room/", foreign));
    EXPECT_FALSE(same->verifiesNamespaceTransition(*base, "room/", duplicates));
    EXPECT_FALSE(same->verifiesNamespaceTransition(*base, "room/", unsorted));
    ASSERT_TRUE(owner.commit(2, {{"room/a", "changed"}, {"room/b", std::nullopt}, {"room/c", "new"}}));
    const auto changed = owner.store->snapshot();
    const std::vector<Store::Mutation> complete{{"room/a", "changed"}, {"room/b", std::nullopt}, {"room/c", "new"}};
    EXPECT_TRUE(changed->verifiesNamespaceTransition(*same, "room/", complete));
    const std::vector<Store::Mutation> onlyChanged{{"room/a", "changed"}};
    const std::vector<Store::Mutation> missingDelete{{"room/a", "changed"}, {"room/c", "new"}};
    const std::vector<Store::Mutation> missingAdd{{"room/a", "changed"}, {"room/b", std::nullopt}};
    const std::vector<Store::Mutation> wrongValue{{"room/a", "wrong"}, {"room/b", std::nullopt}, {"room/c", "new"}};
    EXPECT_FALSE(changed->verifiesNamespaceTransition(*same, "room/", onlyChanged));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(*same, "room/", missingDelete));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(*same, "room/", missingAdd));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(*same, "room/", wrongValue));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(*same, "room/", {}));
}

TEST(AtomicJournalTest, NamespaceProofRejectsOtherStoresSkippedRevisionsAndRecovery)
{
    Directory first, second;
    std::shared_ptr<const Store::Snapshot> oldBase;
    const std::vector<Store::Mutation> two{{"room/a", "two"}};
    {
        Harness owner({first.root}), other({second.root});
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        ASSERT_TRUE(other.commit(0, {{"room/a", "one"}}));
        oldBase = owner.store->snapshot();
        const auto unrelated = other.store->snapshot();
        ASSERT_TRUE(owner.commit(1, two));
        const auto middle = owner.store->snapshot();
        EXPECT_TRUE(middle->verifiesNamespaceTransition(*oldBase, "room/", two));
        EXPECT_FALSE(middle->verifiesNamespaceTransition(*unrelated, "room/", two));
        const std::vector<Store::Mutation> three{{"room/a", "three"}};
        ASSERT_TRUE(owner.commit(2, three));
        const auto latest = owner.store->snapshot();
        EXPECT_TRUE(latest->verifiesNamespaceTransition(*middle, "room/", three));
        EXPECT_FALSE(latest->verifiesNamespaceTransition(*oldBase, "room/", three));
    }
    Harness reopened({first.root});
    const auto recovered = reopened.store->snapshot();
    EXPECT_EQ(recovered->revision, 3u);
    const std::vector<Store::Mutation> three{{"room/a", "three"}};
    EXPECT_FALSE(recovered->verifiesNamespaceTransition(*oldBase, "room/", three));
    EXPECT_FALSE(recovered->verifiesNamespaceTransition(*oldBase, "room/", {}));
    EXPECT_TRUE(recovered->verifiesNamespaceTransition(*recovered, "room/", {}));
    const std::vector<Store::Mutation> four{{"room/a", "four"}};
    ASSERT_TRUE(reopened.commit(recovered->revision, four));
    EXPECT_TRUE(reopened.store->snapshot()->verifiesNamespaceTransition(*recovered, "room/", four));
}

TEST(AtomicJournalTest, NamespaceProofIsNotPublishedOnCapacityOrSyncFailure)
{
    {
        Directory directory;
        Store::Config config{directory.root};
        config.maxKeys = 1;
        Harness owner(config);
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        const auto base = owner.store->snapshot();
        const std::vector<Store::Mutation> extra{{"room/b", "two"}};
        const auto rejected = owner.commit(base->revision, extra);
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), Store::Error::Capacity);
        EXPECT_EQ(owner.store->snapshot(), base);
        EXPECT_FALSE(base->verifiesNamespaceTransition(*base, "room/", extra));
        EXPECT_EQ(owner.store->stats().committed, 1u);
    }
    Directory directory;
    std::shared_ptr<const Store::Snapshot> base;
    const std::vector<Store::Mutation> uncertain{{"room/a", "uncertain"}};
    {
        Harness owner({directory.root});
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        base = owner.store->snapshot();
        failNextWalSync = true;
        const auto failed = owner.commit(base->revision, uncertain);
        ASSERT_FALSE(failed);
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(owner.store->snapshot(), base);
        EXPECT_FALSE(base->verifiesNamespaceTransition(*base, "room/", uncertain));
        EXPECT_TRUE(owner.store->stats().poisoned);
    }
    Harness recovered({directory.root});
    EXPECT_FALSE(recovered.store->snapshot()->verifiesNamespaceTransition(*base, "room/", uncertain));
}

'''
s=s[:index]+tests+s[index:]; p.write_text(s)