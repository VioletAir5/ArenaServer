from pathlib import Path
import json,hashlib,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';p=green/'services/lobby/src/LobbyService.cpp';before=p.read_text();s=before
old='''    {
        if (archive)
            archiver = std::make_unique<ReplayArchiver>(
                strand,
                authority,
                archive,
                archivePolicy(config)
            );
    }
    ~State()''';assert s.count(old)==1;s=s.replace(old,'''    {
    }
    ~State()''',1)
old='''                [self = shared_from_this()] { self->poll(); }
''';assert s.count(old)==1
s=s.replace(old,'''                [self = shared_from_this()]
                {
                    try
                    {
                        // No borrowed Authority exists until this posted
                        // owner has a strong Service State lifetime.
                        if (self->archive && !self->stopping.load())
                        {
                            self->archiver = std::make_unique<ReplayArchiver>(
                                self->strand,
                                self->authority,
                                self->archive,
                                archivePolicy(self->config)
                            );
                            self->archiveObserver.store(
                                self->archiver.get(), std::memory_order_release
                            );
                        }
                    }
                    catch (...)
                    {
                        self->fatal = true;
                        self->stopping = true;
                        self->stopOwners();
                    }
                    self->poll();
                }
''',1)
s=s.replace('''        catch (...)
        {
            keepAlive.reset();
            throw;
        }
''','''        catch (...)
        {
            // The initial post accepted nothing; Archiver has not been
            // constructed and cannot retain a borrowed Authority.
            keepAlive.reset();
            throw;
        }
''',1)
old='''    std::unique_ptr<ReplayArchiver> archiver;
''';assert s.count(old)==1
s=s.replace(old,old+'''    /// Published once after construction. Stats acquires this pointer
    /// while retaining State; the owner never resets Archiver early.
    std::atomic<const ReplayArchiver*> archiveObserver{nullptr};
''',1)
a=s.index('''LobbyService::Stats LobbyService::stats() const noexcept''');b=s.index('''} // namespace service::lobby''',a);stats=s[a:b];stats=stats.replace('''{
    const auto authVersion''','''{
    const auto state = m_state;
    const auto observedArchiver = state->archiveObserver.load(std::memory_order_acquire);
    const auto authVersion''',1).replace('m_state->','state->')
stats=stats.replace('''    if (state->archiver)
        result.archiver = state->archiver->stats();
    else
        result.archiver.stopped = true;''','''    if (observedArchiver)
        result.archiver = observedArchiver->stats();
    else
        result.archiver.stopped = !result.archiveEnabled || state->stopped.load();''')
old='''        result.ready = !result.failed && !result.stopping &&''';assert old in stats
stats=stats.replace(old,'''        result.ready = (!result.archiveEnabled || observedArchiver) &&
                       !result.failed && !result.stopping &&''',1)
assert 'state->archiver' not in stats and 'm_state->' not in stats;s=s[:a]+stats+s[b:];p.write_text(s)
p=green/'services/lobby/include/lobby/LobbyService.h';s=p.read_text();s=s.replace('''    /** @brief Starts asynchronous recovery and real dependency
     * probes. */''','''    /** @brief Starts asynchronous recovery and real dependency
     * probes. Invalid archive controller policy reports failed on the
     * owner; Store construction and base configuration may throw. */''',1);p.write_text(s)
p=green/'tests/lobby/LobbyServiceTest.cpp';s=p.read_text();anchor='''TEST(LobbyServiceTest, ServiceRejectsAnExternallyInjectedArchiveStore)''';assert s.count(anchor)==1
new=r'''TEST(LobbyServiceTest, InvalidArchivePolicyFailsClosedOnOwnerAndDrains)
{
    Harness h(false);
    configureArchive(h);
    h.config.archive->archiver.minRecords = 0;
    // File-store construction succeeds; the deferred controller policy
    // is rejected asynchronously under the Service State keep-alive.
    ASSERT_NO_THROW(
        h.service = std::make_unique<LobbyService>(h.io.get_executor(), h.config)
    );
    EXPECT_FALSE(h.service->stats().ready);
    ASSERT_TRUE(h.until([&] { return h.service->stats().failed; }));
    EXPECT_FALSE(h.service->stats().ready);
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    EXPECT_EQ(h.service->stats().active, 0);
    EXPECT_TRUE(h.service->stats().archive.closed);
    EXPECT_TRUE(h.service->stats().authority.journal.closed);
}

TEST(LobbyServiceTest, StopBeforeArchiveConstructionDrainsWithoutBorrowing)
{
    Harness h(false);
    configureArchive(h);
    h.service = std::make_unique<LobbyService>(h.io.get_executor(), h.config);
    // No owner callback has run since construction queued start().
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto stopped = h.service->stats();
    EXPECT_FALSE(stopped.ready);
    EXPECT_FALSE(stopped.failed);
    EXPECT_TRUE(stopped.archiver.stopped);
    EXPECT_EQ(stopped.archiver.pending, 0);
    EXPECT_EQ(stopped.archiver.writtenPacks, 0);
    EXPECT_EQ(stopped.active, 0);
    EXPECT_TRUE(stopped.authority.journal.closed);
    EXPECT_TRUE(stopped.archive.closed);
}

'''
s=s.replace(anchor,new+anchor,1);p.write_text(s)
m=json.loads((cache/'manifest.json').read_text());patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['source_sha256'],relative
 q=green/relative
 if relative.endswith(('.cpp','.h')):q.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/relative)],input=q.read_bytes(),capture_output=True,check=True).stdout)
 item['green_sha256']=hashlib.sha256(q.read_bytes()).hexdigest()
 patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),q.read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch));(cache/'deferred-init.patch').write_text(''.join(difflib.unified_diff(before.splitlines(True),(green/'services/lobby/src/LobbyService.cpp').read_text().splitlines(True),fromfile='before-cache/LobbyService.cpp',tofile='after-cache/LobbyService.cpp')))
r=json.loads((cache/'review.json').read_text());r['ownership']='Store before value Authority in State ctor; Archiver deferred to successful owner post with keepAlive+self capture; unique_ptr assignment after ctor; one-time atomic const-pointer publication; Stats holds State strong ref, never reads owner-only unique_ptr or resets it';r['new_tests']+=['invalid deferred controller policy asynchronously fails closed under State keepAlive then all owners drain','stop before first owner start skips creating borrowed Archiver and closes Authority then Store'];r['initialization_failure_contract']='Base config/Store construction and initial start-post failure remain synchronous. Invalid optional controller policy is asynchronous failed/unready/stopping; consistent with Service listener contract requiring initialized/ready before use. Initial post failure cannot have created Archiver. Controller create failure uses stopOwners and poll with State retained.';r['stop_null_guards']={'stop_before_start':'owner start sees stopping and skips Archiver; drainArchive !archiver immediately permits Authority stop; Store waits Authority.stopped','controller_create_failure':'unique_ptr remains null; no observer published; failed+stopping set, stopOwners/drain/poll retained','normal_or_background_failure':'unique_ptr nonnull ->stop +stopped guard; only then Authority.stop; Store after Authority.stopped','any_thread_stats':'acquire observer after State strong ref; nullptr is safe and enabled/not-published cannot become ready; no early reset','normal_disabled_mode':'archive/archiver null; original Authority drain; Stats marks absent archive logically closed'};r.pop('remaining_review',None);r['remaining_verification']='Cache only; all six new tests and constructor callback paths require actual focused compile/runtime after Root releases source/CPU; this lane does not claim allocation-fault or race-instrumented verification.';(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n')
print(json.dumps({'status':'cache only, actual source unchanged','new_service_tests':6,'service_sha256':m['files']['services/lobby/src/LobbyService.cpp']['green_sha256'],'test_sha256':m['files']['tests/lobby/LobbyServiceTest.cpp']['green_sha256'],'files_changed_in_cache':3,'deferred_diff_bytes':(cache/'deferred-init.patch').stat().st_size},indent=2))