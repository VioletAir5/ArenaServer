from pathlib import Path
import json,hashlib,subprocess,difflib,ast
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';p=green/'services/lobby/src/LobbyService.cpp';s=p.read_text()
# All fatal/exception owner paths must stop the other clients even if
# beginStop previously marked itself applied before a later allocation failed.
s=s.replace('''                catch (...)
                {
                    self->authority.stop();
                }
''','''                catch (...)
                {
                }
                self->stopOwners();
''',1)
a=s.index('''        try
        {
            auth.stop();''',s.index('''    void beginStop()'''))
b=s.index('''    }
    void stop()''',a)
existing=s[a:b]
assert 'storage.stop();' in existing and 'coordinator.stop();' in existing and 'drainArchive();' in existing
s=s[:a]+'''        stopOwners();
'''+s[b:]
anchor='''    void beginStop()
    {'''
helper='''    /** @brief Stops children without bypassing physical archive publication. */
    void stopOwners() noexcept
    {
'''+existing+'''    }
'''
s=s.replace(anchor,helper+anchor,1)
a=s.index('''    catch (...)
    {
        fatal = true;''',s.index('''void LobbyService::State::poll()'''))
b=s.index('''    timer.expires_after(25ms);''',a)
s=s[:a]+'''    catch (...)
    {
        fatal = true;
        stopping = true;
        try
        {
            beginStop();
        }
        catch (...)
        {
        }
        stopOwners();
    }
'''+s[b:]
s=s.replace('''                [self = shared_from_this()] { self->beginStop(); }
''','''                [self = shared_from_this()]
                {
                    try
                    {
                        self->beginStop();
                    }
                    catch (...)
                    {
                        self->fatal = true;
                        self->stopOwners();
                    }
                }
''',1)
assert s.count('authority.stop();')==1 and 'self->authority.stop();' not in s
p.write_text(s);p.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/p.relative_to(green))],input=p.read_bytes(),capture_output=True,check=True).stdout)
m=json.loads((cache/'manifest.json').read_text());patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['source_sha256'],relative
 item['green_sha256']=hashlib.sha256((green/relative).read_bytes()).hexdigest()
 patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch))
review={'status':'UNCOMPILED CACHE CANDIDATE; actual 5 source/test files unchanged','scope':list(m['files']),'default':'programmatic archive=null, production app enabled journal/archives; bounded component defaults','ownership':'Config validated forbids injected Authority.store; openArchive assigns unique shared Store before value Authority construction; Co + unique Archiver borrow stable value Authority; keepAlive retained until all physical archive and journal completion','barrier':'stopOwners->Archiver.stop; drainArchive is sole Authority.stop site guarded by Archiver.stopped; Store.stop only after Authority.stopped; Service.stopped also requires archiver.stopped+store.closed; backgroundGuard/public stop/poll fatal catch reuse stopOwners','readiness':'Archiver.failed or Store.poisoned fences ready immediately; owner poll sets fatal/stopping then same drain; original runtime-version probes unchanged','statistics':'controller pending/bytes/published and Store pending/bytes/files/fileBytes/closed separate; enabled flag; active is orchestration physical loans, not RSS','new_tests':['real public login/join/20Hz archiving -> publish/file bytes -> physical stop -> same-directory startup/recovered room','held first real archive namespace journal fdatasync via existing marker -> Service stop cannot stop Authority early -> release/drain','delete published packs only after complete physical close -> Authority startup fails closed through Service','reject separately injected shared Store ownership'], 'process_acceptance':'existing real process Stack shutdown additionally requires enabled+closed and both physical pending/bytes=0; preserves business/restart denominators/deadlines; records archive terminal counters without claiming positive archival in processes that did no room history','verification':'Only cache Python ast parse + clang14 formatting + static source/hash checks. No configure/build/native/test invocation. No GREEN claim.','integration_requirements':['Root CMake Service link ReplayArchiver','Reader Authority archiveStore/startup candidate must be present','Root live ReplayArchiver implementation must replace stub before archive behavior GREEN','real process acceptance binaries must be built from exact merged source before execution'],'remaining_review':'Constructor/start exceptional ownership should be reviewed jointly with Archiver ctor/stop strong exception guarantee; Service cannot destroy borrowed Authority with accepted Archiver physical work. Existing Service::start post-failure path remains unchanged in this cache slice.'}
(cache/'review.json').write_text(json.dumps(review,indent=2)+'\n')
print(json.dumps({'status':review['status'],'sole_authority_stop_count':p.read_text().count('authority.stop();'),'no_source_mutation':True,'coordinator_code_source_unchanged':True,'service_green_sha256':m['files']['services/lobby/src/LobbyService.cpp']['green_sha256'],'patch_bytes':(cache/'candidate.patch').stat().st_size},indent=2))