from pathlib import Path
import hashlib,json
root=Path.cwd();cache=root/'.cache/room-delta';basefiles=['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/RoomCoordinatorTest.cpp','shared/include/persistence/AtomicJournal.h','shared/src/persistence/AtomicJournal.cpp','tests/shared/persistence/AtomicJournalTest.cpp']
manifest={}
for name in basefiles:
 data=(root/name).read_bytes();manifest[name]=hashlib.sha256(data).hexdigest();p=cache/'original'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
(cache/'base-manifest.json').write_text(json.dumps(dict(commit='aa2c3b855edd466be59e82a6e9ba69b353c61ff9',source=manifest),indent=2)+'\n')
p=root/'services/lobby/include/lobby/LobbyAuthority.h';s=p.read_text();needle='    enum class Error\n';insert='''    /** @brief Bounds returned directory commands and encoded payload bytes.
     * These units are not Worker mailbox operations. Encoded bytes include
     * opaque command payloads and the returned Envelope, not arbitrary
     * std::function captures or journal framing.
     */
    struct RoomBudget
    {
        std::size_t commands{0}, bytes{0};
    };
    struct RoomDelta
    {
        std::vector<RoomDirectoryCommand> commands;
        Reply reply;
    };
    /// Builds only Apply, PruneReceipts or ArchivePublish values from the
    /// current immutable view and the candidate's once-frozen clocks.
    using RoomBuilder = std::function<RoomDelta(
        const Snapshot&, Clock::time_point, std::int64_t)>;
''';assert s.count(needle)==1;s=s.replace(needle,insert+needle)
needle='    /** @brief Coalesces one logical round';insert='''    /** @brief Admits bounded room-local work with the same cancellation
     * and physical completion contract as submit(). This entry cannot
     * authorize public inputs or change membership/retirement state.
     */
    std::expected<Cancellation, Error> submitRooms(
        RoomBudget, RoomBuilder, Clock::time_point deadline, Completion
    );
''';assert s.count(needle)==1;s=s.replace(needle,insert+needle);p.write_text(s)
p=root/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text();needle='void LobbyAuthority::requestTick() noexcept\n';insert='''std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitRooms(
    RoomBudget budget, RoomBuilder builder,
    Clock::time_point deadline, Completion completion
)
{
    if (!builder || !completion || !budget.commands || !budget.bytes)
        return std::unexpected(Error::InvalidState);
    if (budget.commands > m_state->config.directoryLimits.maxCommands ||
        budget.bytes > m_state->config.journal.maxRecordBytes)
        return std::unexpected(Error::Capacity);
    // The first implementation deliberately uses the existing full
    // transaction so the immutable-domain regression is runtime-sensitive.
    return submit(
        [budget, builder = std::move(builder)](WorkingState& work,
                                               Capture capture)
        {
            auto delta = builder(*work.base, work.now, work.wallNow);
            if (delta.commands.size() > budget.commands)
                throw std::bad_alloc();
            for (const auto& command : delta.commands)
                if (!std::holds_alternative<RoomApply>(command) &&
                    !std::holds_alternative<RoomPruneReceipts>(command) &&
                    !std::holds_alternative<RoomArchivePublish>(command))
                    throw std::invalid_argument("not a public room-local command");
            work.roomChanges.insert(work.roomChanges.end(),
                std::make_move_iterator(delta.commands.begin()),
                std::make_move_iterator(delta.commands.end()));
            capture(std::move(delta.reply));
        }, deadline, std::move(completion)
    );
}
''';assert s.count(needle)==1;s=s.replace(needle,insert+needle);p.write_text(s)
p=root/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text();needle='TEST_F(\n    LobbyAuthorityTest,\n    PhysicalSyncHoldsPublication';idx=s.index(needle);insert='''TEST_F(LobbyAuthorityTest, RoomOnlyNoopRetainsDomainAfterRealSync)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    const auto core = encodeCoreCheckpoint(before->core).value();
    const auto meta = before->meta.SerializeAsString();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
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
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    pending.cancel();
    unblockSync();
    auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto next = committed->committed;
    EXPECT_EQ(next->revision, before->revision + 1);
    EXPECT_EQ(next->directory->revision(), next->revision);
    EXPECT_EQ(&next->core, &before->core);
    EXPECT_EQ(&next->meta, &before->meta);
    EXPECT_EQ(encodeCoreCheckpoint(next->core).value(), core);
    EXPECT_EQ(next->meta.SerializeAsString(), meta);
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, next->revision);
    EXPECT_EQ(encodeCoreCheckpoint(authority->snapshot()->core).value(), core);
    EXPECT_EQ(authority->snapshot()->meta.SerializeAsString(), meta);
}

TEST_F(LobbyAuthorityTest, RoomOnlyEntryCannotAdmitPublicIngress)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto)
        {
            return Authority::RoomDelta{
                {RoomAccept{id, 1, {"bypass", RoomIngressKind::Input, 0, "x"}}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    auto rejected = await(pending);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
}

''';s=s[:idx]+insert+s[idx:];p.write_text(s)
print(json.dumps(dict(stage='real-runtime-RED source prepared; no build/test',files=['LobbyAuthority.h','LobbyAuthority.cpp','LobbyAuthorityTest.cpp'])))