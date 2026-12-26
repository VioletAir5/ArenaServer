from pathlib import Path
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
p=r/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text()
s=s.replace('#include <unistd.h>','#include <unistd.h>\n#include <sys/stat.h>')
s=s.replace('std::atomic<bool> holdNextSync', '''std::atomic<bool> holdArchiveRead{false}, archiveReadEntered{false};
std::atomic<ino_t> archiveReadInode{0};
std::mutex archiveReadMutex;
std::condition_variable archiveReadWake;
struct ArchiveReadBarrier
{
    explicit ArchiveReadBarrier(const std::filesystem::path& path)
    {
        struct stat info{};
        if(::stat(path.c_str(),&info)) throw std::runtime_error("archive read target missing");
        archiveReadInode=info.st_ino;archiveReadEntered=false;holdArchiveRead=true;
    }
    void release() {holdArchiveRead=false;archiveReadWake.notify_all();}
    ~ArchiveReadBarrier(){release();}
};
std::atomic<bool> holdNextSync''')
pos=s.index('\nnamespace\n{\nusing namespace std::chrono_literals;')
s=s[:pos]+'''
extern "C" ssize_t __real_pread(int,void*,std::size_t,off_t);
extern "C" ssize_t __wrap_pread(int fd,void* bytes,std::size_t size,off_t offset)
{
    struct stat info{};
    if(holdArchiveRead.load() && ::fstat(fd,&info)==0 && info.st_ino==archiveReadInode.load())
    {
        archiveReadEntered=true;
        std::unique_lock lock(archiveReadMutex);
        archiveReadWake.wait(lock,[]{return !holdArchiveRead.load();});
    }
    return __real_pread(fd,bytes,size,offset);
}
''' + s[pos:]
s=s.replace('    std::unique_ptr<Authority> authority;', '''    std::unique_ptr<Authority> authority;
    std::shared_ptr<ReplayArchiveStore> archives;''')
s=s.replace('''        holdNextSync = false;
        failNextSync = false;''','''        holdArchiveRead=false;archiveReadWake.notify_all();
        holdNextSync = false;
        failNextSync = false;''')
s=s.replace('''        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);''','''        if(archives)
        {
            archives->stop();
            EXPECT_TRUE(until([&]{return archives->stats().closed;}));
            config.archiveStore.reset();archives.reset();
            context.restart();context.poll();
        }
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);''')
pos=s.index('    SessionBinding binding(')
helper='''    void enableArchives()
    {
        archives=std::make_shared<ReplayArchiveStore>(context.get_executor(),
            ReplayArchiveStore::Config{.directory=directory/"archives"});
        config.archiveStore=archives;
        config.archiveViewLimits.maxSourceRecords=2000000;
        config.archiveReplayLimits.maxTotalTicks=2000000;
        config.archiveReplayLimits.maxTotalBytes=256ULL*1024*1024;
    }
    struct ArchivedRoom
    {
        RoomIdentity id;
        std::shared_ptr<const ReplayArchiveStore::Receipt> receipt;
        std::shared_ptr<const Authority::Snapshot> committed;
    };
    ArchivedRoom archiveHistory()
    {
        enableArchives();open();
        const auto id=match();ready(id);
        for(unsigned n=0;n<4;++n)workerStep(id);
        auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});
        if(!selected || selected->groups.size()!=1 || selected->groups[0].records.empty())
            throw std::runtime_error("real ACK archive source missing");
        const auto prior=selected->priorHeads.front();
        auto written=std::make_shared<std::optional<ReplayArchiveStore::WriteResult>>();
        if(!archives->write(std::move(selected->groups),[written](auto result){written->emplace(std::move(result));}) ||
           !until([&]{return written->has_value();}) || !**written)
            throw std::runtime_error("real archive persistence failed");
        const auto receipt=***written;
        auto published=call([id,prior,receipt](auto& work,auto capture){
            work.roomChanges.push_back(RoomArchivePublish{id,prior,receipt,0});
            capture(pong());
        });
        if(!published.committed->directory->archive(id))
            throw std::runtime_error("real archive WAL publication missing");
        return {id,receipt,published.committed};
    }
'''
s=s[:pos]+helper+s[pos:]
extra='''
TEST_F(LobbyAuthorityTest, RealArchiveHeadReopensOnlyAfterStoreBackedStartupValidation)
{
    auto history=archiveHistory();
    const auto before=history.committed;
    close();open();
    const auto recovered=authority->snapshot();ASSERT_TRUE(recovered);
    EXPECT_EQ(recovered->revision,before->revision);
    EXPECT_EQ(recovered->roomImages.at(history.id)->actor,before->roomImages.at(history.id)->actor);
    EXPECT_EQ(encodeCoreCheckpoint(recovered->core),encodeCoreCheckpoint(before->core));
    EXPECT_EQ(recovered->meta.SerializeAsString(),before->meta.SerializeAsString());
    EXPECT_EQ(*recovered->directory->archive(history.id),*before->directory->archive(history.id));
    EXPECT_GE(archives->stats().read,2);
    EXPECT_TRUE(authority->stats().ready);EXPECT_FALSE(authority->stats().failed);
}
TEST_F(LobbyAuthorityTest, ArchivedStartupWithoutSharedStoreFailsBeforePublishingAnySnapshot)
{
    archiveHistory();close();config.archiveStore.reset();
    authority=std::make_unique<Authority>(context.get_executor(),config);
    ASSERT_TRUE(until([&]{return authority->stats().initialized;}));
    EXPECT_FALSE(authority->stats().ready);EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&]{return authority->stats().stopped;}));
}
TEST_F(LobbyAuthorityTest, MissingArchivedFileFailsStartupDespiteValidWalAndHead)
{
    auto history=archiveHistory();close();
    ASSERT_TRUE(std::filesystem::remove(directory/"archives"/(history.receipt->pack().digest+".pack")));
    authority=std::make_unique<Authority>(context.get_executor(),config);
    ASSERT_TRUE(until([&]{return authority->stats().initialized;}));
    EXPECT_FALSE(authority->stats().ready);EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&]{return authority->stats().stopped;}));
}
TEST_F(LobbyAuthorityTest, CorruptArchivedFileFailsStartupDespiteValidWalAndHead)
{
    auto history=archiveHistory();close();
    std::fstream file(directory/"archives"/(history.receipt->pack().digest+".pack"),std::ios::in|std::ios::out|std::ios::binary);
    ASSERT_TRUE(file);char first=0;file.read(&first,1);first^=1;file.seekp(0);file.write(&first,1);file.close();
    authority=std::make_unique<Authority>(context.get_executor(),config);
    ASSERT_TRUE(until([&]{return authority->stats().initialized;}));
    EXPECT_FALSE(authority->stats().ready);EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&]{return authority->stats().stopped;}));
}
TEST_F(LobbyAuthorityTest, StopDuringArchivedStartupRetainsTheRealReadLoanAndUnpublishedState)
{
    auto history=archiveHistory();close();
    ArchiveReadBarrier barrier(directory/"archives"/(history.receipt->pack().digest+".pack"));
    authority=std::make_unique<Authority>(context.get_executor(),config);
    ASSERT_TRUE(until([]{return archiveReadEntered.load();}));
    EXPECT_FALSE(authority->stats().initialized);EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());EXPECT_GT(archives->stats().pendingBytes,0);
    authority->stop();context.restart();context.poll();
    EXPECT_FALSE(authority->stats().stopped);
    EXPECT_FALSE(authority->snapshot());EXPECT_GT(archives->stats().pendingBytes,0);
    barrier.release();
    ASSERT_TRUE(until([&]{return authority->stats().stopped;}));
    EXPECT_FALSE(authority->stats().failed);EXPECT_FALSE(authority->snapshot());
    EXPECT_EQ(archives->stats().pending,0);EXPECT_EQ(archives->stats().pendingBytes,0);
    EXPECT_TRUE(archives->stats().accepting);
    EXPECT_TRUE(authority->stats().journal.closed);
}
TEST_F(LobbyAuthorityTest, ArchiveSelectionRequiresReadyAckPublishedAuthorityAndHonorsStop)
{
    EXPECT_FALSE(Authority(context.get_executor(),config).selectArchives(RoomMigration::ArchiveBudget{}));
    auto history=archiveHistory();
    auto selected=authority->selectArchives(RoomMigration::ArchiveBudget{});ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    authority->stop();
    const auto stopped=authority->selectArchives(RoomMigration::ArchiveBudget{});
    ASSERT_FALSE(stopped);EXPECT_EQ(stopped.error(),RoomDirectoryError::NotDurable);
}
'''
# Do not create a second untracked Authority on this fixture's journal: the
# pre-ready gate uses the same wrapper before its first executor pump.
extra=extra.replace('    EXPECT_FALSE(Authority(context.get_executor(),config).selectArchives(RoomMigration::ArchiveBudget{}));\n','')
s+='\n'+extra
p.write_text(s)
(c/'LobbyAuthorityTest.RED.cpp').write_text(s)