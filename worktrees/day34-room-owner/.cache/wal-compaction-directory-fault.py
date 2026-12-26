from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');p=root/'tests/lobby/DurableStateStoreTest.cpp';s=p.read_text()
s=s.replace('std::atomic<bool> failNextCheckpointSync{false};','std::atomic<bool> failNextCheckpointSync{false};\nstd::atomic<bool> failNextDirectorySync{false};')
anchor='extern "C" int __real_renameat('
i=s.index(anchor)
snippet='''extern "C" int __real_fsync(int descriptor);
extern "C" int __wrap_fsync(int descriptor)
{
    struct stat info{};
    if (failNextDirectorySync.load() && ::fstat(descriptor, &info) == 0 &&
        S_ISDIR(info.st_mode) && failNextDirectorySync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    return __real_fsync(descriptor);
}

'''
s=s[:i]+snippet+s[i:]
anchor='TEST(\n    DurableStateStoreTest,\n    CheckpointSyncLossLeavesAcknowledgedPrefixAndReusesStaleTemp\n)'
assert anchor in s
test='''TEST(DurableStateStoreTest, DirectorySyncLossAfterRenameQuarantinesAndRecoversCheckpoint)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 384;
    config.maxRecordBytes = 128;
    const auto baseline = descriptors();
    {
        Harness owner(config);
        for (std::uint64_t revision = 0; revision < 3; ++revision)
            ASSERT_TRUE(owner.commit(revision, {{"data", std::string(80, '0' + revision)}}));
        failNextDirectorySync = true;
        const auto failed = owner.commit(3, {{"data", std::string(80, '3')}});
        ASSERT_FALSE(failed);
        EXPECT_FALSE(failNextDirectorySync.load());
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(owner.store->snapshot()->revision, 3);
        EXPECT_EQ(owner.store->snapshot()->values.at("data"), std::string(80, '2'));
        EXPECT_TRUE(owner.store->stats().poisoned);
        EXPECT_FALSE(owner.store->commit(3, {{"data", "rejected"}}, [](auto) {}));
        owner.store->stop();
        ASSERT_TRUE(until([&] { return owner.store->stats().closed; }));
        EXPECT_EQ(owner.store->stats().pending, 0);
        EXPECT_EQ(owner.store->stats().pendingBytes, 0);
    }
    {
        std::ifstream input(directory.root / "authority.wal", std::ios::binary);
        std::string magic(8, '\\0');
        input.read(magic.data(), 8);
        EXPECT_EQ(magic, "ARLOBBY2");
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 3);
        EXPECT_EQ(restored.store->snapshot()->values.at("data"), std::string(80, '2'));
        ASSERT_TRUE(restored.commit(3, {{"data", std::string(80, '3')}}));
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 4);
        EXPECT_EQ(restored.store->snapshot()->values.at("data"), std::string(80, '3'));
    }
    EXPECT_EQ(descriptors(), baseline);
}

'''
s=s.replace(anchor,test+anchor);p.write_text(s)
print('added real directory fsync EIO after successful rename regression')
