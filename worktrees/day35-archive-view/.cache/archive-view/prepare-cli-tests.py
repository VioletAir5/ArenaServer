from pathlib import Path
c=Path(__file__).resolve().parent
s=(c/'ReplayArchiveViewTest.candidate.cpp').read_text()
s=s.replace('#include <sys/syscall.h>', '#include <sys/syscall.h>\n#include <sys/wait.h>\n#include <spawn.h>\n#include <cerrno>')
s=s.replace('namespace\n{\nusing namespace service::lobby;', 'extern char** environ;\nnamespace\n{\nusing namespace service::lobby;',1)
pos=s.index('    std::string fileBytes(')
helpers=r'''
    void closeStorage()
    {
        reader->stop();
        if(!until([&]{return reader->stats().closed;})) throw std::runtime_error("reader drain failed");
        reader.reset(); migration.reset(); committed.reset();
        store->stop();
        if(!until([&]{return store->stats().closed;})) throw std::runtime_error("archive drain failed");
        store.reset();journal->stop();
        if(!until([&]{return journal->stats().closed;})) throw std::runtime_error("journal drain failed");
        journal.reset();io.restart();io.poll();
    }
    void reopenStorage()
    {
        store=std::make_unique<Store>(io.get_executor(),Store::Config{.directory=directory/"archive"});
        reader=std::make_unique<Reader>(*store);
        journal=std::make_unique<AtomicJournal>(io.get_executor(),AtomicJournal::Config{.directory=directory/"journal"});
        migration=std::make_unique<RoomMigration>(RoomDirectoryLimits{},"same-boot",store.get());
        auto loaded=migration->load(*journal);
        if(!loaded) throw std::runtime_error("export reopen failed");
        committed=*loaded;
    }
    struct CliResult { int status;std::string output; };
    CliResult cli(std::vector<std::string> options)
    {
        // Every Store is physically closed before posix_spawn; the child
        // acquires its own real journal/archive locks, with no test mocks.
        if(store || journal || reader) throw std::runtime_error("CLI fixture still owns stores");
        std::vector<std::string> values{ARENA_REPLAY_EXPORT_PATH,"--state-dir",(directory/"journal").string()};
        for(auto& option:options) values.push_back(std::move(option));
        std::vector<char*> arguments;
        for(auto& value:values) arguments.push_back(value.data());
        arguments.push_back(nullptr);
        const auto log=directory/"cli.log";
        const auto fd=::open(log.c_str(),O_CREAT|O_TRUNC|O_WRONLY|O_CLOEXEC,0600);
        if(fd<0) throw std::runtime_error("CLI capture open failed");
        posix_spawn_file_actions_t actions;
        if(::posix_spawn_file_actions_init(&actions)) {::close(fd);throw std::runtime_error("spawn actions failed");}
        const auto out=::posix_spawn_file_actions_adddup2(&actions,fd,STDOUT_FILENO);
        const auto err=::posix_spawn_file_actions_adddup2(&actions,fd,STDERR_FILENO);
        pid_t child=-1;
        const auto spawned=(out || err)?EINVAL:
            ::posix_spawn(&child,ARENA_REPLAY_EXPORT_PATH,&actions,nullptr,arguments.data(),environ);
        ::posix_spawn_file_actions_destroy(&actions);::close(fd);
        if(spawned) throw std::runtime_error("actual replay export spawn failed");
        int status=0;pid_t result;
        do {result=::waitpid(child,&status,0);} while(result<0 && errno==EINTR);
        if(result!=child || !WIFEXITED(status)) throw std::runtime_error("actual replay export did not exit normally");
        std::ifstream file(log,std::ios::binary);
        return {WEXITSTATUS(status),std::string(std::istreambuf_iterator<char>(file),{})};
    }
    std::string readBytes(const std::filesystem::path& path)
    {
        std::ifstream file(path,std::ios::binary);
        if(!file) throw std::runtime_error("export output missing");
        return std::string(std::istreambuf_iterator<char>(file),{});
    }
'''
s=s[:pos]+helpers+s[pos:]
pos=s.index('TEST_F(\n    ReplayArchiveViewTest,\n    AllocationFailureFallback')
extra=r'''
TEST_F(ReplayArchiveViewTest, ActualCliExportsIdenticalBytesBeforeAndAfterRealWalPruning)
{
    addRoom({7,19});
    closeStorage();
    const auto before=cli({"--output-dir",(directory/"before-export").string()});
    ASSERT_EQ(before.status,0)<<before.output;
    reopenStorage();
    prune({group({7,19},1,2)});
    closeStorage();
    const auto after=cli({"--output-dir",(directory/"after-export").string(),
        "--archive-dir",(directory/"archive").string(),
        "--max-state-bytes","268435456","--max-keys","1000000",
        "--max-total-ticks","2000000","--max-total-bytes","268435456",
        "--archive-max-files","4096","--archive-max-bytes","1073741824"});
    ASSERT_EQ(after.status,0)<<after.output;
    EXPECT_NE(after.output.find("\"max_total_ticks\":\"2000000\""),std::string::npos);
    const auto name="room-7-incarnation-19.arena";
    EXPECT_EQ(readBytes(directory/"before-export"/name),readBytes(directory/"after-export"/name));
    const auto replay=readReplayFile(directory/"after-export"/name);
    ASSERT_TRUE(replay);EXPECT_EQ(replay->ticks.size(),3);
}
TEST_F(ReplayArchiveViewTest, ActualCliWithoutArchiveCapabilityFailsClosedBeforeCreatingOutput)
{
    addRoom({7,19});prune({group({7,19},1,2)});closeStorage();
    const auto result=cli({"--output-dir",(directory/"blocked").string()});
    EXPECT_EQ(result.status,2);EXPECT_NE(result.output.find("--archive-dir"),std::string::npos);
    EXPECT_FALSE(std::filesystem::exists(directory/"blocked"));
}
TEST_F(ReplayArchiveViewTest, ActualCliRejectsMissingPackWithoutPublishingPartialOutput)
{
    addRoom({7,19});auto receipt=prune({group({7,19},1,2)});
    const auto path=directory/"archive"/(receipt->pack().digest+".pack");
    closeStorage();ASSERT_TRUE(std::filesystem::remove(path));
    const auto result=cli({"--output-dir",(directory/"missing").string(),"--archive-dir",(directory/"archive").string()});
    EXPECT_EQ(result.status,2);EXPECT_FALSE(std::filesystem::exists(directory/"missing"));
}
TEST_F(ReplayArchiveViewTest, ActualCliKeepsPerFileLimitSeparateFromAggregateOutput)
{
    addRoom({7,19});addRoom({8,20});closeStorage();
    const auto good=cli({"--output-dir",(directory/"aggregate-ok").string(),
        "--max-total-ticks","6","--max-file-ticks","3"});
    EXPECT_EQ(good.status,0)<<good.output;
    const auto total=cli({"--output-dir",(directory/"aggregate-fail").string(),
        "--max-total-ticks","5","--max-file-ticks","3"});
    EXPECT_EQ(total.status,2);EXPECT_FALSE(std::filesystem::exists(directory/"aggregate-fail"));
    const auto file=cli({"--output-dir",(directory/"file-fail").string(),
        "--max-total-ticks","6","--max-file-ticks","2"});
    EXPECT_EQ(file.status,2);EXPECT_FALSE(std::filesystem::exists(directory/"file-fail"));
    const auto invalid=cli({"--output-dir",(directory/"invalid").string(),
        "--max-total-ticks","2000001"});
    EXPECT_EQ(invalid.status,2);EXPECT_FALSE(std::filesystem::exists(directory/"invalid"));
}
'''
s=s[:pos]+extra+s[pos:]
(c/'ReplayArchiveViewTest.candidate.cpp').write_text(s)