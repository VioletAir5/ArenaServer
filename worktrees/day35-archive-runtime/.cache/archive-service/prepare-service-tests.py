from pathlib import Path
import json,hashlib,subprocess,difflib,ast
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';p=green/'tests/lobby/LobbyServiceTest.cpp';s=p.read_text();anchor='''TEST(
    LobbyServiceTest,''';i=s.index(anchor)
new=r'''/** @brief Uses public policy to archive a small real 20 Hz history. */
void configureArchive(Harness& h)
{
    h.config.archive.emplace();
    h.config.archive->store.directory = h.directory / "lobby" / "archives";
    h.config.archive->archiver.minRecords = 1;
    h.config.archive->archiver.pollInterval = 5ms;
    h.config.archive->archiver.maxDeferral = 20ms;
}

TEST(LobbyServiceTest, SharedArchivePublishesRealRoomHistoryAndReopens)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    const auto alice = h.login("alice", 1, "archive-login-0000001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.service->stats();
            return stats.archiver.publishedGroups > 0 && stats.archive.files > 0;
        }
    ));
    const auto archived = h.service->stats();
    EXPECT_TRUE(archived.archiveEnabled);
    EXPECT_GT(archived.archive.fileBytes, 0);
    EXPECT_FALSE(archived.archiver.failed);
    const auto status = h.roomStatus(1, alice);
    ASSERT_TRUE(status);
    ASSERT_TRUE(status->message().has_room_status_response());
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto closed = h.service->stats();
    EXPECT_EQ(closed.active, 0);
    EXPECT_EQ(closed.archiver.pending, 0);
    EXPECT_EQ(closed.archiver.pendingBytes, 0);
    EXPECT_EQ(closed.archive.pending, 0);
    EXPECT_EQ(closed.archive.pendingBytes, 0);
    EXPECT_TRUE(closed.archive.closed);
    EXPECT_TRUE(closed.authority.journal.closed);
    h.service.reset();
    h.start();
    const auto recovered = h.service->stats();
    EXPECT_FALSE(recovered.failed);
    EXPECT_GE(recovered.roomTicks, archived.roomTicks);
    EXPECT_GE(recovered.archive.files, archived.archive.files);
    const auto current = h.roomStatus(1, alice);
    ASSERT_TRUE(current);
    ASSERT_TRUE(current->message().has_room_status_response());
    EXPECT_EQ(
        current->message().room_status_response().state().snapshot().room_id(),
        status->message().room_status_response().state().snapshot().room_id()
    );
}

TEST(LobbyServiceTest, StopKeepsAuthorityAliveUntilArchiveManifestSyncCompletes)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    struct Release
    {
        ~Release()
        {
            holdLobbySync = false;
            unblockLobbySync();
            std::lock_guard lock(lobbySyncMutex);
            lobbySyncMarker.clear();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        // This first archive namespace key is absent from all earlier
        // WAL frames. Only its actual publication fdatasync can hold.
        lobbySyncMarker = "room-directory/archive/";
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    const auto alice = h.login("alice", 1, "archive-held-00000001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto held = h.service->stats();
    ASSERT_GT(held.archive.files, 0);
    ASSERT_GT(held.archiver.pending, 0);
    ASSERT_GT(held.authority.journal.pending, 0);
    EXPECT_EQ(held.archiver.publishedGroups, 0);
    h.service->stop();
    h.pump(50ms);
    const auto stopping = h.service->stats();
    EXPECT_TRUE(stopping.stopping);
    EXPECT_FALSE(stopping.stopped);
    EXPECT_FALSE(stopping.authority.stopping);
    EXPECT_FALSE(stopping.authority.journal.closed);
    EXPECT_FALSE(stopping.archive.closed);
    EXPECT_GT(stopping.archiver.pending, 0);
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto drained = h.service->stats();
    EXPECT_EQ(drained.active, 0);
    EXPECT_TRUE(drained.archiver.stopped);
    EXPECT_EQ(drained.archiver.pending, 0);
    EXPECT_EQ(drained.archive.pending, 0);
    EXPECT_TRUE(drained.authority.stopped);
    EXPECT_TRUE(drained.authority.journal.closed);
    EXPECT_TRUE(drained.archive.closed);
}

TEST(LobbyServiceTest, MissingPublishedArchiveFailsClosedOnServiceRecovery)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    const auto alice = h.login("alice", 1, "archive-missing-00001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until([&] { return h.service->stats().archiver.publishedGroups > 0; }));
    h.stop();
    std::size_t removed = 0;
    for (const auto& file : std::filesystem::directory_iterator(h.config.archive->store.directory))
        if (file.path().extension() == ".pack")
        {
            ASSERT_TRUE(std::filesystem::remove(file.path()));
            ++removed;
        }
    ASSERT_GT(removed, 0);
    h.service = std::make_unique<LobbyService>(h.io.get_executor(), h.config);
    ASSERT_TRUE(h.until([&] { return h.service->stats().failed; }));
    EXPECT_FALSE(h.service->stats().ready);
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    EXPECT_TRUE(h.service->stats().archive.closed);
    EXPECT_TRUE(h.service->stats().authority.journal.closed);
}

TEST(LobbyServiceTest, ServiceRejectsAnExternallyInjectedArchiveStore)
{
    Harness h(false);
    ReplayArchiveStore::Config external;
    external.directory = h.directory / "external-archives";
    auto store = std::make_shared<ReplayArchiveStore>(h.io.get_executor(), external);
    h.config.authority.archiveStore = store;
    EXPECT_THROW(
        (void)LobbyService(h.io.get_executor(), h.config),
        std::invalid_argument
    );
    h.config.authority.archiveStore.reset();
    store->stop();
    ASSERT_TRUE(h.until([&] { return store->stats().closed; }));
}

'''
s=s[:i]+new+s[i:];p.write_text(s)
p.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/p.relative_to(green))],input=p.read_bytes(),capture_output=True,check=True).stdout)
m=json.loads((cache/'manifest.json').read_text());patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['source_sha256'],relative
 item['green_sha256']=hashlib.sha256((green/relative).read_bytes()).hexdigest()
 patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
ast.parse((green/'tests/lobby/ServiceStackFixture.py').read_text())
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch))
print(json.dumps({'status':'cache-only uncompiled candidate','actual_source_unchanged':True,'new_business_tests':4,'existing_cases_kept':True,'python_candidate_ast':'PASS (not executed)','patch_bytes':(cache/'candidate.patch').stat().st_size,'files':{p:x['green_sha256'] for p,x in m['files'].items()}},indent=2))