TEST_F(
    LobbyAuthorityTest,
    SparseArchiveSlicesCannotResetSmallPrefixDeferralForever
)
{
    const auto hot = archiveSource();
    const auto empty = manual(55);
    ASSERT_EQ(
        authority->snapshot()->roomImages.at(empty)->actor.tick,
        0
    );
    RoomMigration::ArchiveBudget slice;
    slice.maxVisitedRooms = 1;
    auto eligible = authority->selectArchives(slice, empty);
    auto gap = authority->selectArchives(slice, hot);
    ASSERT_TRUE(eligible);
    ASSERT_TRUE(gap);
    ASSERT_EQ(eligible->visitedRooms, 1);
    ASSERT_EQ(gap->visitedRooms, 1);
    ASSERT_EQ(eligible->groups.size(), 1);
    ASSERT_TRUE(gap->groups.empty());
    ASSERT_EQ(eligible->groups[0].room, hot.room);
    const auto expectedThrough = eligible->groups[0].lastTick;
    const auto expectedRecords = eligible->groups[0].records.size();
    std::uint64_t expectedBytes = 0;
    for (const auto& record : eligible->groups[0].records)
        expectedBytes += record.key.size() + record.value.size();
    auto controlled = std::make_shared<std::atomic<std::int64_t>>(
        Authority::Clock::now().time_since_epoch().count()
    );
    auto policy = archiverConfig();
    policy.batch = slice;
    policy.minRecords = 1024;
    policy.maxDeferral = 20ms;
    policy.publishTimeout = 1s;
    policy.maxElapsed = 2s;
    policy.maxAttempts = 8;
    policy.now = [controlled]
    {
        return Authority::Clock::time_point{
            Authority::Clock::duration{controlled->load()}
        };
    };
    ASSERT_LT(expectedRecords, policy.minRecords);
    startArchiver(policy);
    // These are real completed selector visits, not a wall-clock
    // guess that the eligible room has been encountered at least
    // once.
    ASSERT_TRUE(until(
        [&]
        {
            return archiver->stats().scans >= 2 &&
                   archiver->stats().visitedRooms >= 2;
        }
    ));
    EXPECT_EQ(archives->stats().written, 0);
    EXPECT_FALSE(authority->snapshot()->directory->archive(hot));
    controlled->store(
        (Authority::Clock::now() + 100ms).time_since_epoch().count()
    );
    for (unsigned visit = 0; visit < 3; ++visit)
    {
        const auto scans = archiver->stats().scans;
        archiver->wake();
        ASSERT_TRUE(until(
            [&]
            {
                return archiver->stats().scans > scans ||
                       authority->snapshot()->directory->archive(
                           hot
                       ) != nullptr;
            }
        ));
        if (authority->snapshot()->directory->archive(hot))
            break;
    }
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(hot) !=
                   nullptr;
        }
    ));
    const auto published = authority->snapshot();
    const auto* head = published->directory->archive(hot);
    ASSERT_TRUE(head);
    EXPECT_EQ(head->archivedThrough, expectedThrough);
    EXPECT_EQ(head->recordCount, expectedRecords);
    EXPECT_EQ(head->sourceBytes, expectedBytes);
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}