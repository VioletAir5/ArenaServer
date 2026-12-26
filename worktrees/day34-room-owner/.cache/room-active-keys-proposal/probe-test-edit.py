from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text()
needle='''                            if (self->method == "room.freeze" ||'''
replacement='''                            if (self->method == "health.ready")
                            {
                                ++self->owner.probes;
                                if (self->owner.holdNextProbe)
                                {
                                    self->owner.holdNextProbe = false;
                                    self->owner.held = self;
                                    return;
                                }
                            }
                            if (self->method == "room.freeze" ||'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
needle='''    bool holdNext{false}, holdNextHint{false};
    std::string holdMethod{"room.execute"};
    std::size_t executions{0}, hints{0};'''
replace='''    bool holdNext{false}, holdNextHint{false}, holdNextProbe{false};
    std::string holdMethod{"room.execute"};
    std::size_t executions{0}, hints{0}, probes{0};'''
assert s.count(needle)==1;s=s.replace(needle,replace)
test='''TEST(
    RoomCoordinator,
    ReloadFencesReadinessAndOldHealthCannotQualifyNewRoute
)
{
    Stack s;
    const auto id = s.manual();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return a.probes && b.probes &&
                   s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    a.holdNextProbe = b.holdNextProbe = true;
    ASSERT_TRUE(s.until([&] { return a.held && b.held; }));
    ASSERT_TRUE(s.coordinator->stats().ready);
    const auto previous = s.authority->snapshot()
                              ->directory->find(id)->image;
    const auto executions = a.executions + b.executions;
    s.reload();
    EXPECT_FALSE(s.coordinator->stats().ready);
    EXPECT_EQ(s.coordinator->stats().healthyWorkers, 0);
    a.holdNextProbe = b.holdNextProbe = true;
    a.release();
    b.release();
    const auto input = s.input(id, 1);
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return a.held && b.held; }));
    EXPECT_FALSE(s.coordinator->stats().ready);
    EXPECT_EQ(s.coordinator->stats().healthyWorkers, 0);
    EXPECT_EQ(a.executions + b.executions, executions);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        previous
    );
    EXPECT_FALSE(s.authority->snapshot()->directory->find(id)
                     ->receipts.at(input).applied);
    a.release();
    b.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2 &&
                   s.authority->snapshot()->directory->find(id)
                       ->receipts.at(input).applied;
        }
    ));
    EXPECT_GT(a.executions + b.executions, executions);
    s.stopCoordinator();
}
'''
needle='} // namespace\n';assert s.count(needle)==1;s=s.replace(needle,test+needle);p.write_text(s)