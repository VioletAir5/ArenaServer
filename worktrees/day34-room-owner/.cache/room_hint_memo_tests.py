from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();s=s.replace('''                                ++self->owner.hints;
                            arena::rpc::Response parsed;''','''                            {
                                ++self->owner.hints;
                                if(self->owner.holdNextHint)
                                {
                                    self->owner.holdNextHint=false;
                                    self->owner.held=self;
                                    return;
                                }
                            }
                            arena::rpc::Response parsed;''')
s=s.replace('    bool holdNext{false};','    bool holdNext{false}, holdNextHint{false};')
a=s.index('    const auto cpuBefore = std::clock();',s.index('RetiredHistoryIdleDiagnostic'));s=s[:a]+'''    ASSERT_TRUE(s.until([&]{const auto stats=s.coordinator->stats();return !stats.cacheHintPending && !stats.cacheHintInflight;}));
    const auto reconciliations=s.coordinator->stats().cacheReconciliations;
'''+s[a:];needle='''    EXPECT_EQ(proxy.hints, rooms);
    s.stopCoordinator();''';assert needle in s;s=s.replace(needle,'''    EXPECT_EQ(proxy.hints, rooms);
    EXPECT_EQ(s.coordinator->stats().cacheReconciliations,reconciliations);
    s.stopCoordinator();''');idx=s.rindex('} // namespace')
s=s[:idx]+'''TEST(RoomCoordinator, ControlRevisionIgnoresTickReceiptAndCoreWritesButRetirementReconciles)
{
    Stack s;const auto id=s.manual();
    auto before=s.authority->snapshot();
    const bool sourceA=*RoomClient::nodeOf(before->directory->find(id)->owner)=="room-a";
    ReplyProxy proxy(s.io,sourceA?s.a->port():s.b->port());
    if(sourceA)s.proxyA=proxy.port();else s.proxyB=proxy.port();s.reload();
    const auto control=before->directory->controlRevision();
    const auto operation=s.input(id,1);
    EXPECT_EQ(s.authority->snapshot()->directory->controlRevision(),control);
    s.tick(id);
    ASSERT_TRUE(s.until([&]{return s.authority->snapshot()->directory->find(id)->receipts.at(operation).applied;}));
    EXPECT_EQ(s.authority->snapshot()->directory->controlRevision(),control);
    EXPECT_GT(s.authority->snapshot()->revision,control);
    s.transact([](auto& work,auto complete){work.meta.set_reserved_epoch(work.meta.reserved_epoch()+1);Stack::capture(complete);});
    EXPECT_EQ(s.authority->snapshot()->directory->controlRevision(),control);
    s.elapsed+=11000;
    s.transact([id](auto& work,auto complete){work.roomChanges.push_back(RoomPruneReceipts{id});Stack::capture(complete);});
    EXPECT_EQ(s.authority->snapshot()->directory->controlRevision(),control);
    ASSERT_TRUE(s.authority->snapshot()->directory->find(id)->receipts.empty());
    const auto binding=s.authority->snapshot()->core.registry.entries.front().binding;
    const auto previousReconciliations=s.coordinator->stats().cacheReconciliations;
    s.transact([id,binding](auto& work,auto complete){
        if(!work.online->leaveRoom(binding))throw std::runtime_error("fixture leave failed");
        const auto& route=*work.base->directory->find(id);
        work.roomChanges.push_back(RoomRetire{id,route.owner,route.ownerEpoch,route.image.cursor,roomImageFingerprint(id,route.image)});
        Stack::capture(complete);
    });
    const auto retired=s.authority->snapshot();
    EXPECT_EQ(retired->directory->controlRevision(),retired->revision);
    EXPECT_GT(retired->directory->controlRevision(),control);
    ASSERT_TRUE(s.until([&]{return proxy.hints==1 && !s.coordinator->stats().cacheHintInflight;}));
    EXPECT_EQ(s.coordinator->stats().cacheReconciliations,previousReconciliations+1);
    EXPECT_EQ((sourceA?s.a:s.b)->stats().activeRoutes,0);
    s.stopCoordinator();
}
TEST(RoomCoordinator, FrozenHintReplyCannotResolveNewCommittedRetirementIntent)
{
    Stack s;const auto id=s.manual();const auto before=*s.authority->snapshot()->directory->find(id);
    const bool sourceA=*RoomClient::nodeOf(before.owner)=="room-a";
    ReplyProxy source(s.io,sourceA?s.a->port():s.b->port());
    if(sourceA)s.proxyA=source.port();else s.proxyB=source.port();s.reload();
    source.holdNextHint=true;
    auto prepared=std::make_shared<std::optional<std::expected<RoomHandoff,arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(id,before.ownerEpoch,1,sourceA?"room-b":"room-a",s.now()+1s,[prepared](auto result){*prepared=std::move(result);}));
    ASSERT_TRUE(s.until([&]{return source.held && s.authority->snapshot()->directory->find(id)->ownerEpoch==2;},300ms));
    ASSERT_TRUE(prepared->has_value());ASSERT_TRUE(**prepared);
    EXPECT_EQ(source.hints,1);
    source.release();
    ASSERT_TRUE(s.until([&]{return source.hints==2 && !s.coordinator->stats().cacheHintInflight;},300ms));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->ownerEpoch,2);
    EXPECT_EQ((sourceA?s.a:s.b)->stats().activeRoutes,0);
    s.stopCoordinator();
}
'''+s[idx:];p.write_text(s)