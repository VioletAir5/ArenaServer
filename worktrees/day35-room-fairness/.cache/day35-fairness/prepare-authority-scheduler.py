from pathlib import Path
import hashlib,json,difflib
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
out=root/".cache/day35-fairness/authority-scheduler-proposal"
out.mkdir(parents=True,exist_ok=True)
files=["services/lobby/src/LobbyAuthority.cpp","services/lobby/include/lobby/LobbyAuthority.h","tests/lobby/LobbyAuthorityTest.cpp"]
manifest={}
for name in files:
    data=(root/name).read_bytes()
    (out/Path(name).name).write_bytes(data)
    manifest[name]={"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)}
test=(root/files[2]).read_text()
marker='TEST_F(\n    LobbyAuthorityTest,\n    PureValueCutoffsAreBoundedFairAndDoNotDuplicatePendingTicks\n)'
addition=r'''
TEST_F(
    LobbyAuthorityTest,
    OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl
)
{
    open();
    std::vector<RoomIdentity> ids;
    for (std::uint64_t first = 1; first <= 257; first += 128)
    {
        const auto last = std::min<std::uint64_t>(257, first + 127);
        std::vector<arena::lobby_meta::PendingRoom> reservations;
        call(
            [first, last, &reservations](auto& work, auto capture)
            {
                for (auto room = first; room <= last; ++room)
                {
                    auto* pending = work.meta.add_pending_rooms();
                    pending->set_room_id(room);
                    pending->set_incarnation(
                        work.meta.incarnation_high_water() + 1
                    );
                    work.meta.set_incarnation_high_water(
                        pending->incarnation()
                    );
                    pending->set_created_unix_ms(
                        static_cast<std::uint64_t>(work.wallNow) * 1000
                    );
                    pending->set_deadline_nanos(
                        10'000'000'000LL
                    );
                    reservations.push_back(*pending);
                }
                capture(pong());
            }
        );
        std::vector<RoomCreate> creates;
        for (const auto& reservation : reservations)
        {
            const RoomIdentity id{
                reservation.room_id(), reservation.incarnation()
            };
            auto image = service::room::RoomRuntime::create(
                RoomId{id.room}, id.incarnation, workerPolicy()
            );
            ASSERT_TRUE(image);
            creates.push_back(
                RoomCreate{id, "worker-a", workerImage(*image, 0)}
            );
            ids.push_back(id);
        }
        call(
            [creates](auto& work, auto capture)
            {
                for (const auto& create : creates)
                    work.roomChanges.push_back(create);
                work.meta.clear_pending_rooms();
                capture(pong());
            }
        );
    }
    const auto admitted = [&](const auto& snapshot)
    {
        return std::count_if(
            ids.begin(), ids.end(),
            [&](auto id)
            {
                return snapshot->directory->find(id)->admittedTick == 1;
            }
        );
    };
    const auto before = authority->snapshot();
    milliseconds = 777;
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    auto control = submit(
        [](auto&, auto capture) { capture(pong(123)); }
    );
    unblockSync();
    auto controlled = await(control);
    ASSERT_TRUE(controlled);
    EXPECT_GT(admitted(controlled->committed), 0);
    EXPECT_LT(admitted(controlled->committed), 257);
    ASSERT_TRUE(
        until([&] { return admitted(authority->snapshot()) == 257; })
    );
    const auto complete = authority->snapshot();
    EXPECT_GE(complete->revision - before->revision, 4u);
    for (const auto id : ids)
    {
        const auto* route = complete->directory->find(id);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
        auto cutoff = service::room::wire::decodeCutoff(
            route->inbox.front().operation.payload
        );
        ASSERT_TRUE(cutoff);
        EXPECT_EQ(cutoff->nowNanos, 777'000'000);
        EXPECT_EQ(complete->roomImages.at(id)->logicalCutoff, 0u);
    }
    // A still-pending durable cutoff already satisfies another pulse.
    authority->requestTick();
    call([](auto&, auto capture) { capture(pong()); });
    close();
    open();
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id);
        EXPECT_EQ(route->admittedTick, 1u);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
    }
}

'''
assert test.count(marker)==1
red=test.replace(marker,addition+marker)
(out/"LobbyAuthorityTest-red.cpp").write_text(red)
(out/"red.patch").write_text("".join(difflib.unified_diff(test.splitlines(True),red.splitlines(True),fromfile="a/"+files[2],tofile="b/"+files[2])))
(out/"manifest.json").write_text(json.dumps({"files":manifest,"redTest":"OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl","publicSeams":["LobbyAuthority.requestTick","LobbyAuthority.submit","LobbyAuthority.snapshot","real fdatasync hold/reopen"]},indent=2)+"\n")
print(json.dumps({"cache":str(out),"files":manifest,"redBytes":len(red)}))
