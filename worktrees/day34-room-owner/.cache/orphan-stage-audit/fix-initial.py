from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
start=s.index('std::string initialTransfer(');end=s.index('std::string\nmigrationTransfer(',start);s=s[:start]+s[end:]
start=s.index('                self->stageInitial(',s.index('    void createRoom('));end=s.index('            }\n        );\n    }\n    void stageInitial(',start)
block=s[s.index('                        auto action =',start):s.index('                        self->enqueue(std::move(action));',start)+len('                        self->enqueue(std::move(action));')]
block=block.replace('[id, reservation, owner, cohort, image]','[id, reservation, owner, cohort, image = result->image()]')
s=s[:start]+'''                // No worker cache is needed until Lobby durably owns this image.
                // Expired reservations therefore leave no private Stage behind.
'''+block+'\n'+s[end:]
start=s.index('    void stageInitial(');end=s.index('    void adopt(',start);s=s[:start]+s[end:]
start=s.index('        stageInitial(',s.index('    void adopt('));end=s.index('    void expire(',start)
block=s[s.index('                auto action =',start):s.index('                self->enqueue(std::move(action));',start)+len('                self->enqueue(std::move(action));')]
block=block.replace('self->config.now()', 'config.now()').replace('[id, owner, encoded, bytes]', '[id, owner, encoded = *encoded, bytes]').replace('[self, id](bool applied, Status)', '[self = shared_from_this(), id](bool applied, Status)').replace('self->enqueue(std::move(action));', 'enqueue(std::move(action));')
s=s[:start]+block+'\n    }\n'+s[end:]
s=s.replace('        if (route.ownerEpoch == 1)\n            request.set_transfer_id(initialTransfer(id));\n        else if (','        if (')
p.write_text(s)
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();s=s.replace('if (self->method == "room.execute")','if (self->method == self->owner.holdMethod)');s=s.replace('bool holdNext{false}, holdNextHint{false};','bool holdNext{false}, holdNextHint{false};\n    std::string holdMethod{"room.execute"};')
s+='''
TEST(RoomCoordinator, ExpiredCreateReplyLeavesNoPrivateStageAfterWorkerRestart)
{
    Stack s;
    ReplyProxy pa(s.io, s.a->port()), pb(s.io, s.b->port());
    pa.holdMethod = pb.holdMethod = "room.create";
    pa.holdNext = pb.holdNext = true;
    s.proxyA = pa.port();
    s.proxyB = pb.port();
    s.reload();
    const auto id = s.reserve();
    ASSERT_TRUE(s.until([&] { return bool(pa.held) || bool(pb.held); }));
    ASSERT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    s.elapsed += 11000;
    pa.release();
    pb.release();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    {
        return s.authority->snapshot()->meta.pending_rooms_size() == 0 &&
               s.coordinator->stats().inflight == 0;
    }));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    EXPECT_EQ(s.a->stats().cacheBytes + s.b->stats().cacheBytes, 0);
    s.stopCoordinator();
    s.a->stop();
    s.b->stop();
    ASSERT_TRUE(s.until([&] { return s.a->stats().stopped && s.b->stats().stopped; }));
    s.a.reset();
    s.b.reset();
    s.a = s.openWorker("room-a");
    s.b = s.openWorker("room-b");
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    EXPECT_EQ(s.a->stats().cacheBytes + s.b->stats().cacheBytes, 0);
}
'''
p.write_text(s)
p=Path('services/lobby/README.md');s=p.read_text();s=s.replace('Legacy Lobby checkpoints retain passive room values until a real worker has staged\nan exact converted image and the single Lobby CAS has adopted it. Startup never','Legacy Lobby checkpoints retain passive room values until the single Lobby CAS\nhas adopted an exact converted image. A worker is activated only after that ACK. Startup never')
start=s.index('Initial creation also stages');end=s.index('\n\n',start)
s=s[:start]+'''Initial creation first persists the worker-produced image and route in Lobby WAL.
Only after that ACK does an empty-transfer activation install the private worker
cache. Expired reservations and rejected initial publication never create a private
Stage. Legacy adoption follows the same order. Durable Stage receipts are required
only for migration Transfer.'''+s[end:];p.write_text(s)
print('changed Coordinator source, test and existing README')