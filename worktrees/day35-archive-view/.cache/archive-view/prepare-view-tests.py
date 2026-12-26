from pathlib import Path
c=Path(__file__).resolve().parent
r=c.parents[1]
s=(r/'tests/lobby/ReplayArchiveViewTest.cpp').read_text()
s=s.replace('#include <fcntl.h>','#include <fcntl.h>\n#include <dlfcn.h>\n#include <execinfo.h>\n#include <sys/syscall.h>\n#include <cstring>')
s=s.replace('std::atomic<bool> holdRead', '''std::atomic<pid_t> allocationThread{0};
std::atomic<bool> allocationArmed{false}, allocationFailed{false};
std::atomic<unsigned> allocationConsumed{0}, fallbackAllocations{0};
std::atomic<bool> holdRead''')
s=s.replace('void addRoom(RoomIdentity id, unsigned ticks = 3)','void addRoom(RoomIdentity id, unsigned ticks = 3, unsigned initialTick = 0)')
s=s.replace('''        commit({RoomCreate{id, "room-a", image(model)}});
        for''','''        std::vector<AtomicJournal::Mutation> legacy;
        if(!initialTick) commit({RoomCreate{id, "room-a", image(model)}});
        for''')
s=s.replace('''            std::vector<RoomDirectoryCommand> commands;
            std::vector<RoomAppliedReply> replies;''','''            if(n<=initialTick)
            {
                auto encoded=service::lobby::encodeReplayLog(
                    {previous.policy.actor, previous.actor, {*stepped->replay}});
                if(!encoded) throw std::runtime_error("legacy fixture encoding failed");
                legacy.push_back({"replay/"+std::to_string(id.room)+"/"+
                    std::to_string(id.incarnation)+"/"+std::to_string(n),*encoded});
                model.image=std::move(stepped->image);
                if(n==initialTick)
                {
                    if(!raw(std::move(legacy))) throw std::runtime_error("legacy WAL failed");
                    auto loaded=migration->load(*journal);
                    if(!loaded) throw std::runtime_error("legacy boundary load failed");
                    committed=*loaded;
                    commit({RoomCreate{id,"room-a",image(model)}});
                }
                continue;
            }
            std::vector<RoomDirectoryCommand> commands;
            std::vector<RoomAppliedReply> replies;''')
s=s.replace('MissingCorruptAndTruncatedFilesNeverIssueAView','TruncatedFileNeverIssuesAView')
extra=r'''
TEST_F(ReplayArchiveViewTest, MissingFileNeverIssuesAView)
{
    addRoom({7,19});
    auto receipt=prune({group({7,19},1,2)});
    ASSERT_TRUE(std::filesystem::remove(directory/"archive"/(receipt->pack().digest+".pack")));
    auto result=validate();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error().code,ReplayArchiveErrorCode::Io);
}
TEST_F(ReplayArchiveViewTest, SameSizeCorruptionNeverIssuesAView)
{
    addRoom({7,19});
    auto receipt=prune({group({7,19},1,2)});
    std::fstream file(directory/"archive"/(receipt->pack().digest+".pack"),
        std::ios::in|std::ios::out|std::ios::binary);
    ASSERT_TRUE(file);
    char byte=0;file.read(&byte,1);byte^=1;file.seekp(0);file.write(&byte,1);file.close();
    auto result=validate();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error().code,ReplayArchiveErrorCode::Invalid);
}
TEST_F(ReplayArchiveViewTest, WrongGroupAndExactSourceTotalsFailClosed)
{
    addRoom({7,19});
    prune({group({7,19},1,2)});
    const auto original=journal->snapshot()->values.at(headKey({7,19}));
    arena::lobby_state::DirectoryArchiveHead head;
    ASSERT_TRUE(head.ParseFromString(original));
    head.set_pack_group(63);
    ASSERT_TRUE(raw({{headKey({7,19}),head.SerializeAsString()}}));
    EXPECT_FALSE(validate());
    ASSERT_TRUE(head.ParseFromString(original));
    head.set_source_bytes(head.source_bytes()+1);
    ASSERT_TRUE(raw({{headKey({7,19}),head.SerializeAsString()}}));
    auto wrong=validate();
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error().code,ReplayArchiveErrorCode::Invalid);
}
TEST_F(ReplayArchiveViewTest, SourcePackGroupAndMetadataBudgetsAreIndependent)
{
    addRoom({7,19},4);
    addRoom({8,20},4);
    prune({group({7,19},1,1),group({8,20},1,1)});
    prune({group({7,19},2,3),group({8,20},2,3)});
    const auto check=[&](Reader::Limits limits) {
        reader=std::make_unique<Reader>(*store,limits);
        auto result=validate();
        EXPECT_FALSE(result);
        if(!result) EXPECT_EQ(result.error().code,ReplayArchiveErrorCode::Capacity);
        EXPECT_EQ(reader->stats().pending,0);
    };
    check(Reader::Limits{.maxHeads=1});
    check(Reader::Limits{.maxPacks=1});
    check(Reader::Limits{.maxGroups=1});
    check(Reader::Limits{.maxSourceRecords=1});
    check(Reader::Limits{.maxSourceBytes=1});
    check(Reader::Limits{.maxMetadataBytes=1024});
    reader=std::make_unique<Reader>(*store);
    EXPECT_TRUE(validate());
}
TEST_F(ReplayArchiveViewTest, SnapshotOnlyAggregateAndPerFileBudgetsRemainIndependent)
{
    addRoom({7,19});addRoom({8,20});
    auto limits=ReplayArchiveReadLimits{};
    limits.maxTotalTicks=6; limits.perFile.maxTicks=3;
    auto result=assembleReplayArchivesWithLimits(*journal->snapshot(),limits);
    ASSERT_TRUE(result);ASSERT_EQ(result->size(),2);
    const auto bytes=result->at(0).fileBytes+result->at(1).fileBytes;
    const auto largest=std::max(result->at(0).fileBytes,result->at(1).fileBytes);
    limits.maxTotalBytes=bytes;limits.perFile.maxFileBytes=largest;
    EXPECT_TRUE(assembleReplayArchivesWithLimits(*journal->snapshot(),limits));
    limits.maxTotalTicks=5;
    EXPECT_FALSE(assembleReplayArchivesWithLimits(*journal->snapshot(),limits));
    limits.maxTotalTicks=6;limits.perFile.maxTicks=2;
    EXPECT_FALSE(assembleReplayArchivesWithLimits(*journal->snapshot(),limits));
    limits.perFile.maxTicks=3;limits.maxTotalBytes=bytes-1;
    EXPECT_FALSE(inspectReplayArchivesWithLimits(*journal->snapshot(),limits));
    limits.maxTotalBytes=bytes;limits.perFile.maxFileBytes=largest-1;
    EXPECT_FALSE(inspectReplayArchivesWithLimits(*journal->snapshot(),limits));
    service::room::ReplayFileLimits old;
    old.maxTicks=3;
    EXPECT_FALSE(assembleReplayArchives(*journal->snapshot(),old));
}
TEST_F(ReplayArchiveViewTest, ArchiveAggregateAndPerFileBudgetsRemainIndependent)
{
    addRoom({7,19});addRoom({8,20});
    prune({group({7,19},1,2),group({8,20},1,2)});
    auto view=validate();ASSERT_TRUE(view);
    ReplayArchiveReadLimits limits;
    limits.maxTotalTicks=6;limits.perFile.maxTicks=3;
    EXPECT_TRUE(assemble(*view,limits));
    limits.maxTotalTicks=5;EXPECT_FALSE(assemble(*view,limits));
    limits.maxTotalTicks=6;limits.perFile.maxTicks=2;EXPECT_FALSE(assemble(*view,limits));
}
TEST_F(ReplayArchiveViewTest, RealLegacyPrefixJoinsNonzeroArchiveAnchorAndLiveTail)
{
    addRoom({7,19},5,2);
    auto before=assembleReplayArchives(*journal->snapshot());ASSERT_TRUE(before);
    prune({group({7,19},3,4)});
    auto view=validate();ASSERT_TRUE(view);
    auto after=assemble(*view);ASSERT_TRUE(after);
    ASSERT_EQ(after->size(),1);EXPECT_EQ(after->front().log.ticks.size(),5);
    EXPECT_EQ(fileBytes(before->front().log,"legacy-before"),fileBytes(after->front().log,"legacy-after"));
    ASSERT_TRUE(raw({{"replay/7/19/1",std::nullopt},{"replay/7/19/2",std::nullopt}}));
    EXPECT_TRUE((*view)->matches(*journal->snapshot()));
    auto missing=assemble(*view);ASSERT_FALSE(missing);
    EXPECT_EQ(missing.error().code,ReplayArchiveErrorCode::Invalid);
}
TEST_F(ReplayArchiveViewTest, InlineCompletionRetainsBusyThroughReentryAndContainsCallbackException)
{
    unsigned calls=0;
    ASSERT_TRUE(reader->validate(*journal->snapshot(),[&](auto result){
        ASSERT_TRUE(result);++calls;
        const auto nested=reader->validate(*journal->snapshot(),[](auto){});
        EXPECT_FALSE(nested);
        if(!nested) EXPECT_EQ(nested.error(),ReplayArchiveErrorCode::Capacity);
        throw std::runtime_error("intentional user callback failure");
    }));
    EXPECT_EQ(calls,1);EXPECT_EQ(reader->stats().pending,0);
    EXPECT_EQ(reader->stats().callbackFailures,1);
    EXPECT_TRUE(validate());
}
TEST_F(ReplayArchiveViewTest, ForeignReaderCannotUseValidatedCapability)
{
    addRoom({7,19});prune({group({7,19},1,2)});
    auto view=validate();ASSERT_TRUE(view);
    reader=std::make_unique<Reader>(*store);
    EXPECT_FALSE(assemble(*view));
}
TEST_F(ReplayArchiveViewTest, AllocationFailureFallbackDoesNotAllocateOrLoseAcceptedCompletion)
{
    // Only copyHeads' real allocation on this caller can arm persistent
    // allocation rejection. The callback disables it before observing results.
    void* frames[32];::backtrace(frames,32);
    auto result=std::make_shared<std::optional<Reader::ViewResult>>();
    unsigned calls=0;
    allocationThread=static_cast<pid_t>(::syscall(SYS_gettid));
    allocationConsumed=0;fallbackAllocations=0;allocationFailed=false;
    allocationArmed=true;
    const auto admission=reader->validate(*journal->snapshot(),[&](auto value){
        allocationArmed=false;
        ++calls;*result=std::move(value);
    });
    allocationArmed=false;
    ASSERT_TRUE(admission);
    ASSERT_EQ(allocationConsumed.load(),1);
    EXPECT_EQ(fallbackAllocations.load(),0);
    ASSERT_EQ(calls,1);ASSERT_TRUE(result->has_value());ASSERT_FALSE(**result);
    EXPECT_EQ((**result).error().code,ReplayArchiveErrorCode::Capacity);
    EXPECT_TRUE((**result).error().reason.empty());
    EXPECT_EQ(reader->stats().pending,0);
    EXPECT_TRUE(validate());
}
'''
s=s.replace('} // namespace\nextern "C" ssize_t __real_pread',extra+'\n} // namespace\nextern "C" ssize_t __real_pread')
s+=r'''
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t size)
{
    if(allocationArmed.load() && allocationThread.load()==static_cast<pid_t>(::syscall(SYS_gettid)))
    {
        if(allocationFailed.load())
        {++fallbackAllocations;throw std::bad_alloc();}
        void* frames[32];const auto count=::backtrace(frames,32);
        for(int index=0;index<count;++index)
        {
            Dl_info info{};
            if(::dladdr(frames[index],&info) && info.dli_sname &&
               std::strstr(info.dli_sname,"copyHeads"))
            {++allocationConsumed;allocationFailed=true;throw std::bad_alloc();}
        }
    }
    return __real__Znwm(size);
}
'''
(c/'ReplayArchiveViewTest.candidate.cpp').write_text(s)