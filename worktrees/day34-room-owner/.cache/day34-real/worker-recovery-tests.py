from pathlib import Path
p=Path('tests/room/RoomWorkerTest.cpp');s=p.read_text()
s=s.replace('void start(std::size_t maxInflight = 8, std::size_t maxRooms = 16)','void start(std::size_t maxInflight = 8, std::size_t maxRooms = 16, bool waitReady = true)')
needle='''            32
        );
    }
    template <class Predicate>'''
assert needle in s;s=s.replace(needle,'''            32
        );
        if (waitReady)
            EXPECT_TRUE(until([&] { return worker->stats().ready; }));
    }
    template <class Predicate>''')
pos=s.rfind('} // namespace')
s=s[:pos]+'''TEST(RoomWorker, RestartReleasesDeadInstanceImagesAndPreservesEpochFences)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(h.call("room.activate", h.activation(image, 2, 4)).status(), arena::rpc::OK);
    ASSERT_EQ(h.call("room.stage", h.staging(image, 3, "migration-next")).status(), arena::rpc::OK);
    const auto oldRequest = h.execution(image, 2);
    const auto retained = h.worker->stats().cacheBytes;
    h.close();
    h.start();
    EXPECT_LT(h.worker->stats().cacheBytes, retained);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_EQ(h.worker->stats().stages, 1);
    EXPECT_EQ(h.call("room.execute", oldRequest).status(), arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 2, 4)).status(), arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.stage", h.staging(image, 3, "migration-next")).status(), arena::rpc::CONFLICT);
    ASSERT_EQ(h.call("room.activate", h.activation(image, 4, 5)).status(), arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages, 0);
    EXPECT_EQ(h.call("room.execute", h.execution(image, 4)).status(), arena::rpc::OK);
}
TEST(RoomWorker, StartupFenceCleanupWaitsForRealSyncAndStopDrainsItsLoan)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(h.call("room.activate", h.activation(image)).status(), arena::rpc::OK);
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    SyncRelease release;
    syncEntered.store(false);
    holdSync.store(true);
    h.start(8, 16, false);
    ASSERT_TRUE(h.until([] { return syncEntered.load(); }, 1s));
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_GT(h.worker->stats().journalPending, 0);
    EXPECT_EQ(h.call("room.create", [&] {
        pb::CreateRequest request;
        request.set_version(1);
        request.set_worker_id(h.worker->stats().workerId);
        request.set_room_id(8);
        request.set_incarnation(10);
        *request.mutable_policy() = unwrap(wire::packPolicy(RuntimePolicy{}));
        return request;
    }()).status(), arena::rpc::UNAVAILABLE);
    h.worker->stop();
    EXPECT_FALSE(h.worker->stats().stopped);
    holdSync.store(false);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_FALSE(h.worker->stats().ready);
    h.close();
    h.start();
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 1, 2)).status(), arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 2, 3)).status(), arena::rpc::OK);
}
''' + s[pos:]
p.write_text(s)