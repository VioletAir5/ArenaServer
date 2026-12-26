TEST(
    RoomCoordinator,
    ColdFirstRosterDispatchAdvancesOnceThenOrdinaryKeepsNextDataTurn
)
{
    Stack s(4);
    s.stopCoordinator();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct ReleaseRepliesAndStop
    {
        Stack& stack;
        ReplyProxy& a;
        ReplyProxy& b;
        ~ReleaseRepliesAndStop()
        {
            a.holdAllMatching = b.holdAllMatching = false;
            a.releaseAllMatching();
            b.releaseAllMatching();
            stack.stopCoordinator();
        }
    } cleanup{s, a, b};
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorProbe = 1000ms;
    constexpr auto budget = 8 * arena::internal_rpc::Client::maxFrame;
    s.openCoordinator(64, budget);
    qualifyMethodFixtureClock(s);
    const std::array warm{s.manual(7, 1), s.manual(8, 2)};
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id)
                       {
                           const auto* route = snapshot->directory
                                                   ->find(id);
                           return route && route->inbox.empty() &&
                                  route->image.logicalTick > 0;
                       }
                   );
        }
    ));
    for (const auto id : warm)
        ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 1u);
    const auto activations = a.activations.size() +
                             b.activations.size();
    const auto attempts = a.executeAttempts + b.executeAttempts;
    const auto before = s.coordinator->stats();
    a.holdAllMatching = b.holdAllMatching = true;
    const auto heldCount = [&]
    { return a.heldMatching.size() + b.heldMatching.size(); };
    const auto heldRoom = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        arena::rpc::Response envelope;
        arena::room::ExecuteReply reply;
        if (envelope.ParseFromString(
                proxy.heldMatching.front()->response
            ) &&
            envelope.status() == arena::rpc::OK &&
            reply.ParseFromString(envelope.payload()))
            return RoomIdentity{
                reply.image().room_id(),
                reply.image().incarnation()};
        ADD_FAILURE() << "invalid real Execute response";
        return RoomIdentity{};
    };
    const auto releaseHeld = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        proxy.releaseMatching();
    };
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return heldCount() == 1 &&
                   s.coordinator->stats().dataByteRejected >
                       before.dataByteRejected &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id) { return hasDurableTick(s, id); }
                   );
        }
    ));
    const auto gate = heldRoom();
    ASSERT_TRUE(gate == warm[0] || gate == warm[1]);
    const auto ordinary = gate == warm[0] ? warm[1] : warm[0];
    const auto older = s.authority->snapshot();
    ASSERT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);

    // Create uses the real Control lane while the ordinary Execute
    // retains its Data loan. Neither new image has been activated.
    std::array<RoomIdentity, 2> cold;
    for (std::size_t i = 0; i < cold.size(); ++i)
    {
        cold[i] = s.reserve(9 + i);
        ASSERT_TRUE(s.until(
            [&] {
                return s.authority->snapshot()->directory->find(
                    cold[i]
                );
            }
        ));
        s.join(cold[i], 3 + i);
    }
    for (const auto id : cold)
    {
        const auto snapshot = s.authority->snapshot();
        const auto* route = snapshot->directory->find(id);
        ASSERT_FALSE(older->directory->find(id));
        ASSERT_EQ(route->image.logicalTick, 0u);
        ASSERT_TRUE(route->inbox.empty());
        ASSERT_TRUE(route->receipts.empty());
        ASSERT_FALSE(route->handoff);
        ASSERT_TRUE(snapshot->roomImages.at(id)->actor.players.empty()
        );
        ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 0u);
    }
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return heldCount() == 1 &&
                   std::all_of(
                       cold.begin(),
                       cold.end(),
                       [&](auto id) { return hasDurableTick(s, id); }
                   );
        }
    ));
    const auto blocked = s.authority->snapshot();
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 1);
    EXPECT_EQ(
        a.activations.size() + b.activations.size(),
        activations
    );
    for (const auto id : cold)
    {
        const auto* route = blocked->directory->find(id);
        ASSERT_EQ(route->image.logicalTick, 0u);
        ASSERT_EQ(route->inbox.size(), 1u);
        ASSERT_EQ(
            route->inbox.front().operation.kind,
            RoomIngressKind::Tick
        );
        ASSERT_EQ(route->inbox.front().operation.tick, 1u);
        ASSERT_FALSE(route->handoff);
    }

    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    const auto promoted = heldRoom();
    ASSERT_TRUE(promoted == cold[0] || promoted == cold[1]);
    const auto waitingCold = promoted == cold[0] ? cold[1] : cold[0];
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 2);
    EXPECT_EQ(
        a.activationCount(promoted) + b.activationCount(promoted),
        1u
    );
    EXPECT_EQ(
        a.activationCount(waitingCold) +
            b.activationCount(waitingCold),
        0u
    );
    EXPECT_EQ(
        s.coordinator->stats().firstRosterDispatchAdvances,
        before.firstRosterDispatchAdvances + 1
    );
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    ASSERT_TRUE(hasDurableTick(s, ordinary));
    ASSERT_TRUE(hasDurableTick(s, waitingCold));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(ordinary)->image,
        blocked->directory->find(ordinary)->image
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(promoted)->image,
        blocked->directory->find(promoted)->image
    );

    // Another eligible first roster cannot consume a second advance
    // before this known older ordinary cutoff gets its next turn.
    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    EXPECT_EQ(heldRoom(), ordinary);
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 3);
    EXPECT_EQ(
        s.coordinator->stats().firstRosterDispatchAdvances,
        before.firstRosterDispatchAdvances + 1
    );
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances
    );
    EXPECT_EQ(
        a.activationCount(waitingCold) +
            b.activationCount(waitingCold),
        0u
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_TRUE(hasDurableTick(s, waitingCold));
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
    a.holdAllMatching = b.holdAllMatching = false;
    releaseHeld();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       cold.begin(),
                       cold.end(),
                       [&](auto id)
                       {
                           const auto* route = snapshot->directory
                                                   ->find(id);
                           return route->image.logicalTick == 1 &&
                                  route->inbox.empty() &&
                                  snapshot->roomImages.at(id)
                                          ->actor.players.size() == 1;
                       }
                   ) &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id)
                       {
                           return snapshot->directory->find(id)
                                      ->image.logicalTick >
                                  blocked->directory->find(id)
                                      ->image.logicalTick;
                       }
                   );
        }
    ));
    for (const auto id : cold)
        EXPECT_EQ(a.activationCount(id) + b.activationCount(id), 1u);
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
}
