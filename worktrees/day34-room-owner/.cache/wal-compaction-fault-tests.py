from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');p=root/'tests/lobby/DurableStateStoreTest.cpp';s=p.read_text()
s=s.replace('std::atomic<unsigned> injectedSyncFailures{0};','''std::atomic<unsigned> injectedSyncFailures{0};
std::atomic<bool> failNextCheckpointSync{false};
std::atomic<int> checkpointPausePhase{0};
int checkpointSignal = -1;

bool checkpointDescriptor(int descriptor)
{
    std::array<char, 4096> path{};
    const auto length = ::readlink(
        ("/proc/self/fd/" + std::to_string(descriptor)).c_str(),
        path.data(), path.size()
    );
    return length > 0 &&
           std::string_view(path.data(), static_cast<std::size_t>(length))
               .ends_with("/.authority.compact");
}

void checkpointPause(int phase)
{
    if (checkpointPausePhase.load() != phase)
        return;
    const char signal = static_cast<char>('0' + phase);
    if (::write(checkpointSignal, &signal, 1) != 1)
        ::_exit(91);
    for (;;)
        ::pause();
}''')
s=s.replace('extern "C" int __wrap_fdatasync(int descriptor)\n{','''extern "C" int __wrap_fdatasync(int descriptor)
{
    if (checkpointDescriptor(descriptor))
    {
        if (failNextCheckpointSync.exchange(false))
        {
            errno = EIO;
            return -1;
        }
        const auto result = __real_fdatasync(descriptor);
        if (result == 0)
            checkpointPause(1);
        return result;
    }''')
s=s.replace('    return __real_renameat(a, b, c, d);','''    const auto result = __real_renameat(a, b, c, d);
    if (result == 0 && std::string_view(b) == ".authority.compact" &&
        std::string_view(d) == "authority.wal")
        checkpointPause(2);
    return result;''')
anchor='TEST(DurableStateStoreTest, RewritesCompactBoundedMultiFrameStateAndPreserveCas)'
tests=r'''TEST(DurableStateStoreTest, CheckpointSyncLossLeavesAcknowledgedPrefixAndReusesStaleTemp)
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
        failNextCheckpointSync = true;
        const auto failed = owner.commit(3, {{"data", std::string(80, '3')}});
        ASSERT_FALSE(failed);
        EXPECT_FALSE(failNextCheckpointSync.load());
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_TRUE(owner.store->stats().poisoned);
        EXPECT_EQ(owner.store->snapshot()->revision, 3);
        EXPECT_EQ(owner.store->snapshot()->values.at("data"), std::string(80, '2'));
    }
    EXPECT_TRUE(std::filesystem::exists(directory.root / ".authority.compact"));
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 3);
        ASSERT_TRUE(restored.commit(3, {{"data", std::string(80, '3')}}));
        EXPECT_EQ(restored.store->stats().compactions, 1);
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 4);
        EXPECT_EQ(restored.store->snapshot()->values.at("data"), std::string(80, '3'));
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(DurableStateStoreTest, KillBeforeAndAfterRenameRecoversSamePrefixAndNewWriter)
{
    for (const int phase : {1, 2})
    {
        Directory directory;
        Store::Config config{directory.root};
        config.maxBytes = 384;
        config.maxRecordBytes = 128;
        {
            Harness owner(config);
            for (std::uint64_t revision = 0; revision < 3; ++revision)
                ASSERT_TRUE(owner.commit(revision, {{"data", std::string(80, '0' + revision)}}));
        }
        const auto baseline = descriptors();
        std::array<int, 2> channel{};
        ASSERT_EQ(::pipe(channel.data()), 0);
        const auto child = ::fork();
        ASSERT_GE(child, 0);
        if (child == 0)
        {
            ::close(channel[0]);
            checkpointSignal = channel[1];
            checkpointPausePhase = phase;
            try
            {
                Harness owner(config);
                owner.commit(3, {{"data", std::string(80, '3')}});
            }
            catch (...)
            {
                ::_exit(92);
            }
            ::_exit(93);
        }
        ::close(channel[1]);
        char observed = 0;
        const bool reached = readByte(channel[0], observed);
        ::close(channel[0]);
        const auto killed = ::kill(child, SIGKILL);
        int status = 0;
        const bool reaped = reapChild(child, status);
        ASSERT_TRUE(reached) << phase;
        EXPECT_EQ(observed, '0' + phase);
        EXPECT_EQ(killed, 0);
        ASSERT_TRUE(reaped);
        EXPECT_TRUE(WIFSIGNALED(status));
        EXPECT_EQ(WTERMSIG(status), SIGKILL);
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
}

TEST(DurableStateStoreTest, CompactedEmptyStateRetainsRevisionAndRejectsIncompleteCheckpoint)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 384;
    config.maxRecordBytes = 128;
    {
        Harness owner(config);
        for (std::uint64_t revision = 0; revision < 3; ++revision)
            ASSERT_TRUE(owner.commit(revision, {{"data", std::string(80, '0')}}));
        ASSERT_TRUE(owner.commit(3, {{"data", std::nullopt}}));
        ASSERT_TRUE(owner.commit(4, {{"again", std::string(80, 'x')}}));
        EXPECT_GT(owner.store->stats().compactions, 0);
    }
    const auto journal = directory.root / "authority.wal";
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 5);
        EXPECT_FALSE(restored.store->snapshot()->values.contains("data"));
        EXPECT_EQ(restored.store->snapshot()->values.at("again"), std::string(80, 'x'));
        for (std::uint64_t revision = 5; revision < 12; ++revision)
            ASSERT_TRUE(restored.commit(revision, {{"again", std::string(80, 'y')}}));
    }
    std::ifstream input(journal, std::ios::binary);
    const std::string bytes((std::istreambuf_iterator<char>(input)), {});
    input.close();
    ASSERT_EQ(bytes.substr(0, 8), "ARLOBBY2");
    const auto baseline = descriptors();
    // Header declares a mandatory checkpoint frame. This partial body must
    // fail closed instead of returning an empty state at the base revision.
    std::filesystem::resize_file(journal, 30);
    boost::asio::io_context io;
    EXPECT_THROW(Store(io.get_executor(), config), std::runtime_error);
    EXPECT_EQ(std::filesystem::file_size(journal), 30);
    EXPECT_EQ(descriptors(), baseline);
}

'''
assert anchor in s;s=s.replace(anchor,tests+anchor);p.write_text(s);print('added real sync-loss and two SIGKILL checkpoint phases')
