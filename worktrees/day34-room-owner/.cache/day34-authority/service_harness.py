from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyServiceTest.cpp')
s=p.read_text()
s=s.replace('#include <algorithm>','#include <algorithm>\n#include <array>\n#include <atomic>\n#include <condition_variable>\n#include <mutex>',1)
s=s.replace('#include "rpc/Server.h"','#include "rpc/Server.h"\n#include "room/RoomWorker.h"\n#include "lobby/ReplayArchive.h"',1)
anchor='''namespace service::lobby
{'''
wrapper='''namespace
{
std::atomic<bool> holdLobbySync{false}, lobbySyncHeld{false};
std::mutex lobbySyncMutex;
std::condition_variable lobbySyncChanged;
bool releaseLobbySync{true};
void unblockLobbySync()
{
    std::lock_guard lock(lobbySyncMutex);
    releaseLobbySync = true;
    lobbySyncChanged.notify_all();
}
}
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int descriptor)
{
    std::array<char, 4096> path{};
    const auto link = "/proc/self/fd/" + std::to_string(descriptor);
    const auto count = ::readlink(link.c_str(), path.data(), path.size());
    if (count > 0 && std::string_view(path.data(), static_cast<std::size_t>(count)).ends_with("/lobby/authority.wal") &&
        holdLobbySync.exchange(false))
    {
        std::unique_lock lock(lobbySyncMutex);
        lobbySyncHeld = true;
        lobbySyncChanged.notify_all();
        lobbySyncChanged.wait(lock, [] { return releaseLobbySync; });
    }
    return __real_fdatasync(descriptor);
}

'''
assert anchor in s
s=s.replace(anchor,wrapper+anchor,1)
s=s.replace('''// WAL, Queue, RoomService, clients and actual RPC sockets remain real
// in every case.''','''// WAL, Queue, two RoomWorkers, clients and actual RPC sockets remain
// real in every case.''',1)
s=s.replace('''    std::unique_ptr<LobbyService> service;
    std::uint64_t requestId''','''    std::unique_ptr<LobbyService> service;
    std::array<std::unique_ptr<service::room::RoomWorker>, 2> workers;
    std::uint64_t requestId''',1)
s=s.replace('''        config.authority.journal.directory = directory;''','''        config.authority.journal.directory = directory / "lobby";''',1)
anchor='''        config.retryMax = 20ms;
        if (startNow)'''
new='''        config.retryMax = 20ms;
        config.rooms.token = std::string(48, 'r');
        config.rooms.maxInflight = 32;
        config.rooms.timeout = 1s;
        for (std::size_t index = 0; index != workers.size(); ++index)
        {
            service::room::RoomWorker::Config worker;
            worker.nodeId = index ? "room-b" : "room-a";
            worker.token = config.rooms.token;
            worker.directory = directory / worker.nodeId;
            workers[index] = std::make_unique<service::room::RoomWorker>(io.get_executor(), worker);
            config.rooms.nodes.push_back({worker.nodeId,
                {boost::asio::ip::address_v4::loopback(), workers[index]->port()}});
        }
        if (!until([&] { return workers[0]->stats().ready && workers[1]->stats().ready; }))
            throw std::runtime_error("real Room workers did not become ready");
        if (startNow)'''
assert anchor in s
s=s.replace(anchor,new,1)
anchor='''    ~Harness()
    {
        stop();
        dependencies.release();'''
new='''    ~Harness()
    {
        unblockLobbySync();
        stop();
        for (auto& worker : workers) worker->stop();
        EXPECT_TRUE(until([&] { return workers[0]->stats().stopped && workers[1]->stats().stopped; }));
        for (auto& worker : workers)
        {
            EXPECT_TRUE(worker->stats().journalClosed);
            EXPECT_EQ(worker->stats().activeJobs, 0u);
            EXPECT_EQ(worker->stats().journalPending, 0u);
            EXPECT_EQ(worker->stats().rpcActive, 0u);
            EXPECT_EQ(worker->stats().rpcPeers, 0u);
            worker.reset();
        }
        dependencies.release();'''
assert anchor in s
s=s.replace(anchor,new,1)
s=s.replace('''        EXPECT_EQ(service->stats().storageInflight, 0u);''','''        EXPECT_EQ(service->stats().storageInflight, 0u);
        EXPECT_EQ(service->stats().roomInflight, 0u);
        EXPECT_EQ(service->stats().coordinatorPending, 0u);''',1)
s=s.replace('''h.directory / "authority.wal"''','''h.config.authority.journal.directory / "authority.wal"''')
a=s.index('''        for (const auto& [key, value] : snapshot->values)''',s.index('arena::lobby_meta::Metadata durableMetadata'))
b=s.index('''        reader.stop();''',a)
s=s[:a]+'''        const auto core = decodeCoreCheckpoint(snapshot->values.at("authority/core"));
        EXPECT_TRUE(core);
        if (core)
        {
            EXPECT_TRUE(core->distributedRooms);
            EXPECT_TRUE(core->rooms.actors.empty());
            EXPECT_TRUE(core->rooms.matches.empty());
        }
        const auto archives = assembleReplayArchives(*snapshot);
        EXPECT_TRUE(archives);
'''+s[b:]
p.write_text(s)
print('Service fixture now owns two real Room workers with separate private journals')