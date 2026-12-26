from pathlib import Path
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
p=r/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text()
s=s.replace('#include "lobby/ReplayArchive.h"','#include "lobby/ReplayArchive.h"\n#include "lobby/ReplayArchiver.h"')
s=s.replace('std::atomic<bool> holdArchiveRead', '''std::atomic<bool> holdArchiveSync{false}, archiveSyncEntered{false};
std::atomic<ino_t> archiveSyncInode{0};
std::string archiveSyncPrefix;
std::mutex archiveSyncMutex;
std::condition_variable archiveSyncWake;
struct ArchiveSyncBarrier
{
    explicit ArchiveSyncBarrier(const std::filesystem::path& path)
    {
        archiveSyncPrefix=(path/".tmp-").string();
        archiveSyncInode=0;archiveSyncEntered=false;holdArchiveSync=true;
    }
    void release(){holdArchiveSync=false;archiveSyncWake.notify_all();}
    ~ArchiveSyncBarrier(){release();}
};
std::atomic<bool> holdArchiveRead''')
needle='''    if (count > 0 &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/authority.wal"))'''
repl='''    if(count>0 && holdArchiveSync.load() &&
       std::string_view(path.data(),static_cast<std::size_t>(count)).starts_with(archiveSyncPrefix))
    {
        struct stat info{};
        if(::fstat(descriptor,&info)==0)
        {
            archiveSyncInode=info.st_ino;archiveSyncEntered=true;
            std::unique_lock lock(archiveSyncMutex);
            archiveSyncWake.wait(lock,[]{return !holdArchiveSync.load();});
        }
    }
'''+needle
assert needle in s;s=s.replace(needle,repl)
s=s.replace('    std::unique_ptr<Authority> authority;','    std::shared_ptr<Authority> authority;\n    std::unique_ptr<ReplayArchiver> archiver;')
s=s.replace('''        holdArchiveRead = false;''','''        holdArchiveSync=false;archiveSyncWake.notify_all();
        holdArchiveRead = false;''',1)
needle='''        if (authority)
        {
            authority->stop();'''
assert needle in s;s=s.replace(needle,'''        if(archiver)
        {
            archiver->stop();
            EXPECT_TRUE(until([&]{return archiver->stats().stopped;}));
            archiver.reset();
        }
'''+needle,1)
needle='''        enableArchives();
        open();
        const auto id = match();
        ready(id);
        for (unsigned n = 0; n < 4; ++n)
            workerStep(id);'''
assert needle in s;s=s.replace(needle,'''        const auto id=archiveSource();''',1)
pos=s.index('    struct ArchivedRoom')
helper='''    RoomIdentity archiveSource()
    {
        enableArchives();open();const auto id=match();ready(id);
        for(unsigned n=0;n<4;++n)workerStep(id);
        return id;
    }
    ReplayArchiver::Config archiverConfig()
    {
        ReplayArchiver::Config value;
        value.minRecords=1;value.pollInterval=5ms;value.maxDeferral=50ms;
        value.retryBase=5ms;value.retryMax=20ms;value.maxAttempts=3;
        value.publishTimeout=100ms;value.maxElapsed=200ms;
        return value;
    }
    void startArchiver(ReplayArchiver::Config value)
    {archiver=std::make_unique<ReplayArchiver>(context.get_executor(),authority,archives,std::move(value));}
    void closeArchiver()
    {
        archiver->stop();
        if(!until([&]{return archiver->stats().stopped;}))throw std::runtime_error("archiver drain failed");
        if(archiver->stats().pending || archiver->stats().pendingBytes)
            throw std::runtime_error("archiver retained physical credit");
        archiver.reset();
    }
    std::vector<ReplayArchive> offlineArchives()
    {
        close();AtomicJournal journal(context.get_executor(),config.journal);
        ReplayArchiveViewReader reader(*archives);
        auto view=std::make_shared<std::optional<ReplayArchiveViewReader::ViewResult>>();
        if(!reader.validate(*journal.snapshot(),[view](auto result){view->emplace(std::move(result));}) ||
           !until([&]{return view->has_value();}) || !**view)
            throw std::runtime_error("offline View validation failed");
        auto result=std::make_shared<std::optional<ReplayArchiveViewReader::AssembleResult>>();
        if(!reader.assemble(journal.snapshot(),***view,config.archiveReplayLimits,
            [result](auto value){result->emplace(std::move(value));}) ||
           !until([&]{return result->has_value();}) || !**result)
            throw std::runtime_error("offline archive replay failed");
        reader.stop();
        if(!until([&]{return reader.stats().closed && archives->stats().pending==0;}))
            throw std::runtime_error("offline reader drain failed");
        journal.stop();if(!until([&]{return journal.stats().closed;}))throw std::runtime_error("offline WAL drain failed");
        return std::move(***result);
    }
    void holdWal()
    {
        std::lock_guard lock(syncMutex);releaseSync=false;syncHeld=false;holdNextSync=true;
    }
'''
s=s[:pos]+helper+s[pos:]
extra='''
TEST_F(LobbyAuthorityTest, AutomaticArchiverPublishesRealStoreWalAndPreservesExportBytes)
{
    const auto id=archiveSource();
    auto before=offlineArchives();ASSERT_EQ(before.size(),1);open();
    startArchiver(archiverConfig());
    ASSERT_TRUE(until([&]{return authority->snapshot()->directory->archive(id)!=nullptr;}));
    EXPECT_GT(archiver->stats().publishedGroups,0);
    EXPECT_EQ(archives->stats().written,1);
    closeArchiver();
    auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    auto after=offlineArchives();ASSERT_EQ(after.size(),1);
    const auto beforeFile=directory/"before.arena",afterFile=directory/"after.arena";
    ASSERT_TRUE(service::room::writeReplayFile(beforeFile,before[0].log));
    ASSERT_TRUE(service::room::writeReplayFile(afterFile,after[0].log));
    EXPECT_EQ(bytes(beforeFile),bytes(afterFile));
    EXPECT_EQ(before[0].finalSnapshot,after[0].finalSnapshot);
    open();EXPECT_TRUE(authority->stats().ready);
}
TEST_F(LobbyAuthorityTest, ArchiverStopDuringPackSyncKeepsCanonicalKeysAndPhysicalCredit)
{
    const auto id=archiveSource();const auto before=authority->snapshot();
    ArchiveSyncBarrier barrier(directory/"archives");startArchiver(archiverConfig());
    ASSERT_TRUE(until([]{return archiveSyncEntered.load();}));
    ASSERT_NE(archiveSyncInode.load(),0);EXPECT_EQ(authority->snapshot(),before);
    EXPECT_FALSE(before->directory->archive(id));
    EXPECT_GT(archiver->stats().pendingBytes,0);EXPECT_GT(archives->stats().pendingBytes,0);
    archiver->stop();context.restart();context.poll();EXPECT_FALSE(archiver->stats().stopped);
    EXPECT_EQ(authority->snapshot(),before);
    barrier.release();ASSERT_TRUE(until([&]{return archiver->stats().stopped;}));
    EXPECT_EQ(archiver->stats().pending,0);EXPECT_EQ(archiver->stats().pendingBytes,0);
    EXPECT_EQ(authority->snapshot(),before);
    auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());EXPECT_GT(archives->stats().fileBytes,0);
}
TEST_F(LobbyAuthorityTest, ArchiverStopAfterCanonicalAdmissionWaitsForRealWalAck)
{
    const auto id=archiveSource();const auto before=authority->snapshot();
    holdWal();startArchiver(archiverConfig());
    ASSERT_TRUE(until([]{return syncHeld.load();}));
    EXPECT_EQ(authority->snapshot(),before);EXPECT_FALSE(before->directory->archive(id));
    EXPECT_EQ(archives->stats().written,1);EXPECT_GT(archiver->stats().pendingBytes,0);
    archiver->stop();context.restart();context.poll();EXPECT_FALSE(archiver->stats().stopped);
    auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());
    unblockSync();ASSERT_TRUE(until([&]{return archiver->stats().stopped;}));
    EXPECT_TRUE(authority->snapshot()->directory->archive(id));
    EXPECT_EQ(archiver->stats().pending,0);EXPECT_EQ(archiver->stats().pendingBytes,0);
}
TEST_F(LobbyAuthorityTest, ArchiverCapacityRetriesAreFiniteAndReleaseUnpublishedReceipt)
{
    config.maxPending=1;const auto id=archiveSource();const auto before=authority->snapshot();
    holdWal();auto blocker=submit([](auto& work,auto capture){work.meta.set_reserved_epoch(work.meta.reserved_epoch()+1);capture(pong());});
    ASSERT_TRUE(until([]{return syncHeld.load();}));
    const auto policy=archiverConfig();startArchiver(policy);
    ASSERT_TRUE(until([&]{return archiver->stats().failed;}));
    EXPECT_GT(archiver->stats().rejected,0);EXPECT_LE(archiver->stats().retries,policy.maxAttempts);
    EXPECT_EQ(archives->stats().written,1);EXPECT_EQ(authority->snapshot(),before);
    closeArchiver();
    auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());EXPECT_FALSE(authority->snapshot()->directory->archive(id));
    unblockSync();ASSERT_TRUE(await(blocker));
}
TEST_F(LobbyAuthorityTest, ArchiverTransientCapacityReusesOneDurablePackAndEventuallyPublishes)
{
    config.maxPending=1;const auto id=archiveSource();
    holdWal();auto blocker=submit([](auto& work,auto capture){work.meta.set_reserved_epoch(work.meta.reserved_epoch()+1);capture(pong());});
    ASSERT_TRUE(until([]{return syncHeld.load();}));
    auto policy=archiverConfig();policy.maxAttempts=8;policy.maxElapsed=1s;startArchiver(policy);
    ASSERT_TRUE(until([&]{return archiver->stats().retries>0;}));
    unblockSync();ASSERT_TRUE(await(blocker));
    ASSERT_TRUE(until([&]{return authority->snapshot()->directory->archive(id)!=nullptr;}));
    EXPECT_EQ(archives->stats().written,1);EXPECT_FALSE(archiver->stats().failed);closeArchiver();
}
TEST_F(LobbyAuthorityTest, ArchiverUnknownWalOutcomeKeepsTheDurablePackForReconciliation)
{
    const auto id=archiveSource();const auto before=authority->snapshot();
    failNextSync=true;startArchiver(archiverConfig());
    ASSERT_TRUE(until([&]{return archiver->stats().failed;}));
    closeArchiver();EXPECT_EQ(authority->snapshot(),before);
    EXPECT_FALSE(before->directory->archive(id));EXPECT_EQ(archives->stats().written,1);
    EXPECT_GT(archives->stats().fileBytes,0);close();open();
    EXPECT_TRUE(authority->stats().ready);
    // Recovery may observe either WAL outcome; every accepted result retains
    // a complete file chain and the real inner input/checksum history.
    auto result=offlineArchives();ASSERT_EQ(result.size(),1);
    EXPECT_EQ(result[0].finalSnapshot,before->roomImages.at(id)->actor);
}
'''
s+='\n'+extra
p.write_text(s)