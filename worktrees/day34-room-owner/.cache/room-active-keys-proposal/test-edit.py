from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp'); s=p.read_text()
needle='''    s.join(id);
    s.tick(id);
    auto image = s.authority->snapshot()->roomImages.at(id);'''
replacement='''    const auto control = s.authority->snapshot()
                             ->directory->controlRevision();
    s.join(id);
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    s.tick(id);
    auto image = s.authority->snapshot()->roomImages.at(id);'''
assert s.count(needle)==1;s=s.replace(needle,replacement)
test='''TEST(
    RoomCoordinator,
    ClosingIngressDrainsBeforeLastImageRetiresAndRoomIdCanBeReused
)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    const auto operation = s.input(id, 1);
    const auto oldTick = s.authority->snapshot()
                             ->directory->find(id)->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return std::any_of(
                route->inbox.begin(), route->inbox.end(),
                [](const auto& item)
                { return item.operation.kind == RoomIngressKind::Tick; }
            );
        }
    ));
    const auto binding = s.authority->snapshot()
                             ->core.registry.entries.front().binding;
    s.transact(
        [id, binding](auto& work, auto complete)
        {
            if (!work.online->leaveRoom(binding))
                throw std::runtime_error("fixture leave failed");
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(
                RoomRetire{
                    id, route.owner, route.ownerEpoch,
                    route.image.cursor, roomImageFingerprint(id, route.image)
                }
            );
            Stack::capture(complete);
        }
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Closing
    );
    ASSERT_TRUE(s.authority->snapshot()->roomImages.contains(id));
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->inbox.empty() &&
                   route->receipts.at(operation).applied;
        }
    ));
    EXPECT_GT(
        s.authority->snapshot()->directory->find(id)->image.logicalTick,
        oldTick
    );
    s.transact(
        [id](auto& work, auto complete)
        {
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(
                RoomRetire{
                    id, route.owner, route.ownerEpoch,
                    route.image.cursor, roomImageFingerprint(id, route.image)
                }
            );
            Stack::capture(complete);
        }
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Retired
    );
    ASSERT_TRUE(s.authority->snapshot()->roomImages.empty());
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.coordinator->stats().cacheHintPending &&
                   !s.coordinator->stats().cacheHintInflight &&
                   !s.a->stats().activeRoutes &&
                   !s.b->stats().activeRoutes;
        }
    ));
    const auto replacement = s.manual(id.room);
    ASSERT_NE(replacement.incarnation, id.incarnation);
    EXPECT_EQ(s.authority->snapshot()->directory->size(), 2);
    EXPECT_FALSE(s.authority->snapshot()->roomImages.contains(id));
    EXPECT_TRUE(s.authority->snapshot()->roomImages.contains(replacement));
    const auto freshInput = s.input(replacement, 1);
    s.tick(replacement);
    const auto& receipt = s.authority->snapshot()
                              ->directory->find(replacement)
                              ->receipts.at(freshInput);
    EXPECT_TRUE(receipt.applied);
    EXPECT_EQ(
        s.authority->snapshot()->roomImages.at(replacement)
            ->actor.players.front().sequence,
        1
    );
}
'''
needle='TEST(\n    RoomCoordinator,\n    PublicInputReceiptUsesWorkerOutcomeAndOneCommittedSnapshot\n)'
assert s.count(needle)==1;s=s.replace(needle,test+needle);p.write_text(s)