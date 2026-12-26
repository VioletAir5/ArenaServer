from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'tests/lobby/DurableStateStoreTest.cpp'
s=p.read_text();anchor='TEST(\n    DurableStateStoreTest,\n    AtomicBatchesRetainSnapshotsAndReopenCompleteState\n)'
assert anchor in s
test=r'''TEST(DurableStateStoreTest, RewritesCompactBoundedMultiFrameStateAndPreserveCas)
{
    Directory directory;
    const auto baseline = descriptors();
    Store::Config config{directory.root};
    config.maxBytes = 1024;
    config.maxRecordBytes = 128;
    std::shared_ptr<const Store::Snapshot> old;
    {
        Harness owner(config);
        ASSERT_TRUE(owner.commit(0, {{"left", std::string(80, 'a')}}));
        ASSERT_TRUE(owner.commit(1, {{"right", std::string(80, 'b')}}));
        old = owner.store->snapshot();
        for (std::uint64_t revision = 2; revision < 1000; ++revision)
        {
            const auto result = owner.commit(
                revision, {{"left", std::to_string(revision)}}
            );
            ASSERT_TRUE(result) << revision;
            EXPECT_EQ(*result, revision + 1);
            EXPECT_LE(owner.store->stats().fileBytes, config.maxBytes);
        }
        const auto stale = owner.commit(2, {{"left", "stale"}});
        ASSERT_FALSE(stale);
        EXPECT_EQ(stale.error(), Store::Error::Conflict);
        EXPECT_EQ(old->values.at("left"), std::string(80, 'a'));
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 1000);
        EXPECT_EQ(restored.store->snapshot()->values.at("left"), "999");
        EXPECT_EQ(restored.store->snapshot()->values.at("right"), std::string(80, 'b'));
        ASSERT_TRUE(restored.commit(1000, {{"right", std::nullopt}}));
    }
    EXPECT_EQ(descriptors(), baseline);
}

'''
s=s.replace(anchor,test+anchor);p.write_text(s)
(root/'.cache/wal-compaction').mkdir(parents=True,exist_ok=True)
print('added bounded WAL rewrite regression')
