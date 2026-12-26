from pathlib import Path
p=Path('tests/room/RoomWorkerTest.cpp');s=p.read_text().replace('#include <chrono>','#include <chrono>\n#include <cerrno>',1)
s=s.replace('std::atomic<bool> holdSync{false}, syncEntered{false};','std::atomic<bool> holdSync{false}, syncEntered{false}, failSync{false};',1)
needle='''            while (holdSync.load())
                ::usleep(500);
        }
    }
    return __real_fdatasync(descriptor);'''
repl='''            while (holdSync.load())
                ::usleep(500);
        }
        if (std::string_view(target, static_cast<std::size_t>(size))
                .find("room-cache-") != std::string_view::npos && failSync.exchange(false))
        {
            errno = EIO;
            return -1;
        }
    }
    return __real_fdatasync(descriptor);'''
assert needle in s;s=s.replace(needle,repl,1)
# Exercise the legacy initial validation proof with the shared initial Activate path.
s=s.replace('h.activation(image, 1, 1, "initial-7-9")','h.activation(image, 1, 1)',1)
pos=s.rfind('} // namespace')
s=s[:pos]+'''TEST(RoomWorker, StartupSyncFailureStaysUnreadyAndReopenRetainsFences)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(h.call("room.activate", h.activation(image)).status(), arena::rpc::OK);
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 16, false);
    failSync.store(true);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_FALSE(failSync.load());
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_TRUE(h.worker->stats().journalClosed);
    EXPECT_EQ(h.worker->stats().journalPending, 0);
    h.close();
    h.start();
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 1, 2)).status(), arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 2, 3)).status(), arena::rpc::OK);
}
TEST(RoomWorker, StartupCleansMultipleBatchesBeforeReadiness)
{
    Harness h("node-a", 8, 512);
    for (std::uint64_t id = 1; id <= 300; ++id)
    {
        const auto image = h.create(id, id);
        ASSERT_EQ(h.call("room.activate", h.activation(image, 1, id)).status(), arena::rpc::OK);
    }
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 512);
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    const auto retained = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 512);
    EXPECT_EQ(h.worker->stats().cacheBytes, retained);
    const auto image = h.create(300, 300);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 1, 301)).status(), arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.activate", h.activation(image, 2, 302)).status(), arena::rpc::OK);
}
''' +s[pos:];p.write_text(s)