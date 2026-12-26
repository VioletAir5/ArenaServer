TEST_F(
    LobbyAuthorityTest,
    QueuedWakeCannotConsumeTheSameDurableReceiptBeforeItsPreparedNotification
)
{
    // Separate actual owner queues make the ordering explicit: no
    // executor advances incidentally while another completion is
    // being delivered.
    storeCompletionIo = std::make_unique<boost::asio::io_context>();
    archiverIo = std::make_unique<boost::asio::io_context>();
    archives = std::make_shared<ReplayArchiveStore>(
        storeCompletionIo->get_executor(),
        ReplayArchiveStore::Config{
            .directory = directory / "archives"
        }
    );
    config.archiveStore = archives;
    open();
    const auto id = match();
    ready(id);
    for (unsigned n = 0; n < 4; ++n)
        workerStep(id);
    const auto before = authority->snapshot();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    const auto drive = [](auto& io, auto predicate)
    {
        const auto end = Authority::Clock::now() + 4s;
        while (!predicate() && Authority::Clock::now() < end)
        {
            io.restart();
            io.poll_one();
            std::this_thread::yield();
        }
        return predicate();
    };
    archiver = std::make_unique<ReplayArchiver>(
        archiverIo->get_executor(),
        *authority,
        archives,
        archiverConfig()
    );
    // Store completion queue is deliberately untouched. Even a
    // completed disk sync retains its real accepted write/delivery
    // loan here.
    ASSERT_TRUE(drive(
        *archiverIo,
        [&]
        {
            return archiver->stats().pending == 1 &&
                   archives->stats().pending == 1;
        }
    ));
    EXPECT_EQ(archiver->stats().writtenPacks, 0);
    EXPECT_EQ(authority->snapshot(), before);
    // This invoker is enqueued before the disk callback can cancel
    // the already-registered owner notification; archiverIo stays
    // paused.
    archiver->wake();
    ASSERT_TRUE(drive(
        *storeCompletionIo,
        [&] { return archives->stats().pending == 0; }
    ));
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_EQ(archiver->stats().writtenPacks, 0);
    // The wake consumes ready first. Its prepared notification is
    // still delivered, while Authority's queued publication cannot
    // yet ACK.
    ASSERT_TRUE(drive(
        *archiverIo,
        [&] { return archiver->stats().writtenPacks == 1; }
    ));
    archiverIo->restart();
    archiverIo->poll();
    EXPECT_EQ(archiver->stats().writtenPacks, 1);
    EXPECT_EQ(archiver->stats().pending, 1);
    EXPECT_GT(archiver->stats().pendingBytes, 0);
    EXPECT_EQ(authority->stats().pending, 1);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(archiver->stats().failed);
    // Only now advance the real Authority WAL owner and both delivery
    // queues, retaining all three executors through physical
    // shutdown.
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(id) !=
                       nullptr &&
                   archiver->stats().pending == 0;
        }
    ));
    EXPECT_EQ(archiver->stats().writtenPacks, 1);
    EXPECT_EQ(archiver->stats().publishedGroups, 1);
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}