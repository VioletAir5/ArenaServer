from pathlib import Path
p=Path('services/lobby/src/ReplayArchive.cpp')
s=p.read_text().replace('std::expected<service::room::ReplayLog, ReplayArchiveError> segment;', 'std::optional<service::room::ReplayLog> segment;')
s=s.replace('''    out.archives.reserve(keys.size() + anchors.size());
    out.tails.reserve(keys.size() + anchors.size());''','''    out.archives.reserve(anchors.size());
    out.tails.reserve(anchors.size());''')
a='''        archive.log.ticks.reserve(archive.log.ticks.size() + segment->ticks.size());
        for (auto& tick : segment->ticks)
            archive.log.ticks.push_back(std::move(tick));'''
b='''        if (physics)
        {
            archive.log.ticks.reserve(archive.log.ticks.size() + segment->ticks.size());
            for (auto& tick : segment->ticks)
                archive.log.ticks.push_back(std::move(tick));
        }'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    return out;
}
ReplayArchiveError allocationFailure()'''
b='''    std::sort(out.archives.begin(), out.archives.end(), [](const auto& left, const auto& right)
    {
        return std::tuple{left.log.checkpoint.roomId.value(), left.log.checkpoint.incarnation} <
               std::tuple{right.log.checkpoint.roomId.value(), right.log.checkpoint.incarnation};
    });
    std::sort(out.tails.begin(), out.tails.end(), [](const auto& left, const auto& right)
    {
        return std::tuple{left.roomId, left.incarnation} < std::tuple{right.roomId, right.incarnation};
    });
    return out;
}
ReplayArchiveError allocationFailure()'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text().rstrip()
assert s.endswith('} // namespace')
s=s[:-len('} // namespace')]
s+=r'''
TEST_F(RoomMigrationTest, EmptyCandidateExposesOnlyBorrowedValuesAndComposesCoreOnlyCas)
{
    auto candidate = plan({});
    EXPECT_EQ(candidate.expectedRevision(), 0u);
    EXPECT_TRUE(candidate.mutations().empty());
    EXPECT_TRUE(candidate.planned().ids().empty());
    ASSERT_TRUE(write(0, {{"authority/core", "core-only"}}));
    auto published = migration->publish(std::move(candidate), *store, 1);
    ASSERT_TRUE(published);
    EXPECT_EQ((*published)->revision(), 1u);
    EXPECT_TRUE((*published)->ids().empty());
    EXPECT_EQ(committed->revision(), 0u);
}

TEST_F(RoomMigrationTest, RetirementDrainsAcceptedIngressThenFencesEveryWriter)
{
    create();
    commit({RoomAccept{key, 1, input("before-close")}});
    const auto initial = room().image;
    commit({RoomRetire{key, "source", 1, initial.cursor, roomImageFingerprint(key, initial)}});
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Closing);
    EXPECT_FALSE(migration->plan(*committed, {RoomAccept{key, 1, input("late")}}, 1));
    EXPECT_FALSE(migration->plan(*committed, {prepare()}, 1));
    commit({RoomAccept{key, 1, tick(1)}});
    auto drained = image(0, 2);
    drained.logicalTick = 1;
    commit({RoomApply{key, "source", 1, drained, {{1, "closed"}, {2, {}}}, {}}});
    EXPECT_TRUE(room().inbox.empty());
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Closing);
    EXPECT_FALSE(migration->plan(*committed,
        {RoomRetire{key, "source", 1, initial.cursor, roomImageFingerprint(key, initial)}}, 1));
    const auto proof = roomImageFingerprint(key, drained);
    commit({RoomRetire{key, "source", 1, drained.cursor, proof}});
    const auto saved = room();
    EXPECT_EQ(saved.lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_EQ(committed->ids(), std::vector<RoomIdentity>{key});
    for (const auto& command : std::vector<RoomDirectoryCommand>{
            RoomAccept{key, 1, tick(2)},
            RoomApply{key, "source", 1, drained, {{1, "closed"}, {2, {}}}, {}},
            prepare()})
    {
        const auto rejected = migration->plan(*committed, {command}, 1);
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), Error::Phase);
    }
    const auto revision = committed->revision();
    commit({RoomRetire{key, "source", 1, drained.cursor, proof}});
    EXPECT_EQ(committed->revision(), revision);
    reopen();
    EXPECT_EQ(room(), saved);
    commit({RoomPruneReceipts{key}}, limits.receiptRetentionNanos + 2);
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_TRUE(room().receipts.empty());
}

TEST_F(RoomMigrationTest, RetiredLifetimePermitsNewIncarnationButStillConsumesBoundedStorage)
{
    close();
    limits.maxRooms = 2;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    commit({RoomRetire{key, "source", 1, 0, roomImageFingerprint(key, room().image)}});
    const RoomIdentity replacement{key.room, key.incarnation + 1};
    commit({RoomCreate{replacement, "replacement", image()}});
    EXPECT_EQ(committed->size(), 2u);
    EXPECT_EQ(committed->ids(), (std::vector<RoomIdentity>{key, replacement}));
    EXPECT_FALSE(migration->plan(*committed, {RoomCreate{key, "source", image()}}, 1));
    const auto activeConflict = migration->plan(*committed,
        {RoomCreate{{key.room, key.incarnation + 2}, "third", image()}}, 1);
    ASSERT_FALSE(activeConflict);
    EXPECT_EQ(activeConflict.error(), Error::Conflict);
    const auto capacity = migration->plan(*committed,
        {RoomCreate{{8, 30}, "other", image()}}, 1);
    ASSERT_FALSE(capacity);
    EXPECT_EQ(capacity.error(), Error::Capacity);
    reopen();
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_EQ(committed->find(replacement)->lifecycle, RoomRouteLifecycle::Active);
    arena::lobby_state::DirectoryRoom forged;
    ASSERT_TRUE(forged.ParseFromString(store->snapshot()->values.at(roomStorageKey())));
    forged.set_lifecycle(99);
    ASSERT_TRUE(write(store->snapshot()->revision, {{roomStorageKey(), forged.SerializeAsString()}}));
    EXPECT_FALSE(migration->load(*store));
}

TEST_F(RoomMigrationTest, RetirementChecksExactAuthorityAndRejectsUnresolvedHandoffAtomically)
{
    create();
    const auto proof = roomImageFingerprint(key, room().image);
    const auto original = room();
    for (const auto& command : std::vector<RoomDirectoryCommand>{
            RoomRetire{key, "other", 1, 0, proof},
            RoomRetire{key, "source", 2, 0, proof},
            RoomRetire{key, "source", 1, 1, proof},
            RoomRetire{key, "source", 1, 0, "wrong"}})
    {
        EXPECT_FALSE(migration->plan(*committed, {command}, 1));
        EXPECT_EQ(room(), original);
    }
    const auto handoff = prepare();
    commit({handoff});
    const auto rejected = migration->plan(*committed,
        {RoomRetire{key, "source", 1, 0, proof}}, 1);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::Phase);
    commit({RoomAbort{key, handoff.migration}, RoomRetire{key, "source", 3, 0, proof}});
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
}
} // namespace
'''
p.write_text(s)