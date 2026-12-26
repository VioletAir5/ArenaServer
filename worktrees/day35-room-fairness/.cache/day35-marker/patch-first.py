from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
p=root/'tests/lobby/RoomCoordinatorTest.cpp'
s=p.read_text()
old='''                            self->method = parsed.method();
                            self->back.async_connect('''
new='''                            self->method = parsed.method();
                            if (self->method == "room.activate")
                            {
                                arena::room::ActivateRequest activation;
                                if (!activation.ParseFromString(parsed.payload()))
                                {
                                    ADD_FAILURE() << "invalid forwarded activation";
                                    self->close();
                                    return;
                                }
                                self->owner.activations.push_back(std::move(activation));
                            }
                            self->back.async_connect('''
assert s.count(old)==1
s=s.replace(old,new)
old='''    std::size_t executions{0}, hints{0}, probes{0};
    ReplyProxy('''
new='''    std::size_t executions{0}, hints{0}, probes{0};
    /// Requests observed before forwarding, including failed attempts.
    std::vector<arena::room::ActivateRequest> activations;
    /** @brief Counts actual activation attempts for one room lifetime. */
    std::size_t activationCount(RoomIdentity id) const
    {
        return std::count_if(activations.begin(), activations.end(), [&](const auto& request)
        { return request.image().room_id() == id.room && request.image().incarnation() == id.incarnation; });
    }
    ReplyProxy('''
assert s.count(old)==1
s=s.replace(old,new)
old='''TEST(
    RoomCoordinator,
    ManualCreationRemainsPinnedUntilJoinThenRealCutoffPublishes
)'''
new='''TEST(RoomCoordinator, StableOwnerUsesOneActivationAcrossCanonicalTicks)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().ready && s.coordinator->stats().healthyWorkers == 2; }));
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 1U);
    for (std::uint64_t sequence = 1; sequence != 5; ++sequence)
    {
        const auto key = s.input(id, sequence);
        s.tick(id);
        const auto snapshot = s.authority->snapshot();
        const auto* route = snapshot->directory->find(id);
        ASSERT_TRUE(route->receipts.at(key).applied);
        EXPECT_EQ(route->owner, before.owner);
        EXPECT_EQ(route->ownerEpoch, before.ownerEpoch);
        EXPECT_EQ(snapshot->roomImages.at(id)->actor.players.front().sequence, sequence);
    }
    EXPECT_EQ(a.activationCount(id) + b.activationCount(id), 1U);
    EXPECT_GT(s.authority->snapshot()->directory->find(id)->image.cursor, before.image.cursor);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    ManualCreationRemainsPinnedUntilJoinThenRealCutoffPublishes
)'''
assert s.count(old)==1
p.write_text(s.replace(old,new))
print('Added real activation-request trace and stable-owner regression; product unchanged')