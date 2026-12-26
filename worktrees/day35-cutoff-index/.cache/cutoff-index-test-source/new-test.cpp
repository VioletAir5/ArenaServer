TEST_F(
    LobbyAuthorityTest,
    CutoffIndexesReuseImmutableRegistryAndRefreshEpochAndRoster
)
{
    config.observeTimings = true;
    config.directoryLimits.maxCommands = 3;
    open();
    login(7, 55);
    login(8, 56);
    std::vector<RoomIdentity> ids;
    for (std::uint64_t room = 55; room != 64; ++room)
        ids.push_back(manual(room));
    std::vector<std::shared_ptr<const Authority::Snapshot>>
        publications;
    publications.reserve(16);
    auto watching = authority->subscribeRoomPublications(
        [&]
        {
            if (publications.size() == 16)
            {
                ADD_FAILURE() << "unexpected extra room publications";
                return;
            }
            publications.push_back(authority->snapshot());
        }
    );
    ASSERT_TRUE(watching);
    struct CancelPublication
    {
        Authority::Cancellation cancel;
        ~CancelPublication()
        {
            cancel();
        }
    } subscription{std::move(*watching)};
    const auto authFrom =
        [](const Authority::Snapshot& snapshot, std::uint64_t player)
    {
        const auto entry = std::find_if(
            snapshot.core.registry.entries.begin(),
            snapshot.core.registry.entries.end(),
            [&](const auto& value)
            { return value.snapshot.playerId.value() == player; }
        );
        if (entry == snapshot.core.registry.entries.end())
            throw std::runtime_error("cutoff test session missing");
        const auto& value = entry->snapshot;
        return service::room::RuntimeAuthorization{
            {value.playerId, value.sessionId, value.roomEpoch},
            value.epoch,
            value.connectionId,
            value.presence == Presence::Online};
    };
    const auto checkCutoff =
        [&](const std::shared_ptr<const Authority::Snapshot>&
                snapshot,
            RoomIdentity id,
            std::vector<service::room::RuntimeAuthorization> roster,
            std::vector<service::room::RuntimeAuthorization> callers)
    {
        const auto* route = snapshot->directory->find(id);
        ASSERT_TRUE(route);
        ASSERT_FALSE(route->inbox.empty());
        const auto& accepted = route->inbox.back().operation;
        ASSERT_EQ(accepted.kind, RoomIngressKind::Tick);
        const auto cutoff = service::room::wire::decodeCutoff(
            accepted.payload
        );
        ASSERT_TRUE(cutoff);
        EXPECT_EQ(cutoff->roster, roster);
        EXPECT_EQ(cutoff->currentAuthorizations, callers);
        service::room::RuntimeCutoff expected;
        expected.roster = std::move(roster);
        expected.currentAuthorizations = std::move(callers);
        expected.nowNanos = milliseconds.load() * 1'000'000;
        expected.wallMillis = static_cast<std::uint64_t>(wall.load()
                              ) *
                              1000;
        const auto encoded = service::room::wire::encodeCutoff(
            expected
        );
        ASSERT_TRUE(encoded);
        EXPECT_EQ(accepted.payload, *encoded);
    };
    const auto before = authority->stats().timing;
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto snapshot = authority->snapshot();
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](auto id) {
                    return snapshot->directory->find(id)
                               ->admittedTick == 1;
                }
            );
        }
    ));
    const auto first = authority->snapshot();
    const auto firstTiming = authority->stats().timing;
    EXPECT_GT(
        firstTiming.cutoffRegistryBuilds,
        before.cutoffRegistryBuilds
    );
    EXPECT_GT(
        firstTiming.cutoffRegistryReuses,
        before.cutoffRegistryReuses
    );
    // One bounded round needs three real WALs. At least two published
    // candidates retain the exact same immutable Registry backing.
    ASSERT_GE(publications.size(), 4u);
    bool sharedRegistry = false;
    for (std::size_t i = 2; i < publications.size(); ++i)
        sharedRegistry |= &publications[i - 1]->core.registry ==
                          &publications[i]->core.registry;
    EXPECT_TRUE(sharedRegistry);
    const auto first7 = authFrom(*first, 7);
    const auto first8 = authFrom(*first, 8);
    checkCutoff(first, ids[0], {first7}, {first7});
    checkCutoff(first, ids[1], {first8}, {first8});
    for (std::size_t i = 2; i < ids.size(); ++i)
        checkCutoff(first, ids[i], {}, {});

    // Real Runtime proposals change images and consume their ordered
    // cutoffs, while typed Apply retains this same Registry backing.
    for (const auto id : {ids[0], ids[1]})
    {
        const auto proposal = prepareAcceptedCutoff(id);
        Pending pending{
            std::make_shared<std::optional<Result>>(),
            {}};
        const auto accepted = authority->submitRooms(
            {1, config.journal.maxRecordBytes},
            [proposal](const auto&, auto, auto) {
                return Authority::RoomDelta{{proposal}, pong()};
            },
            Authority::Clock::now() + 3s,
            [result = pending.result](Result value)
            { result->emplace(std::move(value)); }
        );
        ASSERT_TRUE(accepted);
        pending.cancel = std::move(*accepted);
        const auto applied = await(pending);
        ASSERT_TRUE(applied);
        EXPECT_EQ(
            &applied->committed->core.registry,
            &first->core.registry
        );
        EXPECT_EQ(
            applied->committed->directory->find(id)->image,
            proposal.image
        );
        EXPECT_TRUE(
            applied->committed->directory->find(id)->inbox.empty()
        );
    }
    const auto old = binding(7);
    const auto staleQuery = workerCommand(
        ids[0],
        service::room::RuntimeCommandKind::Snapshot,
        7
    );
    const auto peerQuery = workerCommand(
        ids[0],
        service::room::RuntimeCommandKind::Snapshot,
        8
    );
    const auto staleBytes = service::room::wire::encodeCommand(
        staleQuery
    );
    const auto peerBytes = service::room::wire::encodeCommand(
        peerQuery
    );
    ASSERT_TRUE(staleBytes);
    ASSERT_TRUE(peerBytes);
    const auto fresh = login(7, ids[1].room);
    const auto changed = authority->snapshot();
    ASSERT_NE(&changed->core.registry, &first->core.registry);
    const auto new7 = authFrom(*changed, 7);
    const auto current8 = authFrom(*changed, 8);
    EXPECT_GT(new7.sessionEpoch, first7.sessionEpoch);
    EXPECT_NE(new7.connectionHandle, old.connectionId);
    EXPECT_EQ(new7.member.sessionId.value(), fresh.session_id());
    EXPECT_NE(new7.member.sessionId, first7.member.sessionId);
    const auto refreshedFrom = authority->stats().timing;
    const auto prefixed = call(
        [id = ids[0],
         peer = *peerBytes,
         stale = *staleBytes](auto& work, auto capture)
        {
            const auto epoch = work.base->directory->find(id)
                                   ->ownerEpoch;
            work.roomChanges.push_back(RoomAccept{
                id,
                epoch,
                {"peer-query", RoomIngressKind::Input, 0, peer}});
            work.roomChanges.push_back(RoomAccept{
                id,
                epoch,
                {"prior-query", RoomIngressKind::Input, 0, stale}});
            capture(pong());
        },
        true
    );
    ASSERT_TRUE(until(
        [&]
        {
            const auto snapshot = authority->snapshot();
            return snapshot->directory->find(ids[0])->admittedTick ==
                       2 &&
                   snapshot->directory->find(ids[1])->admittedTick ==
                       2;
        }
    ));
    const auto second = authority->snapshot();
    const auto finalTiming = authority->stats().timing;
    EXPECT_GT(
        finalTiming.cutoffRegistryBuilds,
        refreshedFrom.cutoffRegistryBuilds
    );
    EXPECT_GT(
        finalTiming.cutoffPrefixLookups,
        refreshedFrom.cutoffPrefixLookups
    );
    EXPECT_GE(
        finalTiming.cutoffPrefixCommandsExamined,
        refreshedFrom.cutoffPrefixCommandsExamined + 2
    );
    const auto* route = second->directory->find(ids[0]);
    ASSERT_EQ(route->inbox.size(), 3u);
    EXPECT_EQ(route->inbox[0].operation.id, "peer-query");
    EXPECT_EQ(route->inbox[1].operation.id, "prior-query");
    EXPECT_EQ(route->inbox[0].sequence + 1, route->inbox[1].sequence);
    EXPECT_EQ(route->inbox[1].sequence + 1, route->inbox[2].sequence);
    EXPECT_EQ(route->inbox[0].operation.payload, *peerBytes);
    EXPECT_EQ(route->inbox[1].operation.payload, *staleBytes);
    // Player7 left this roster, but its old queued request must use
    // the new current authorization. Caller lookup is player-sorted,
    // independently of the original per-room command order above.
    checkCutoff(second, ids[0], {}, {new7, current8});
    checkCutoff(second, ids[1], {new7, current8}, {new7, current8});
    EXPECT_EQ(first->core.registry.entries.size(), 2u);
    EXPECT_EQ(authFrom(*first, 7), first7);
    EXPECT_EQ(first->directory->find(ids[0])->inbox.size(), 1u);
    EXPECT_EQ(
        prefixed.committed->directory->find(ids[0])->admittedTick,
        2u
    );
}
