from pathlib import Path
import json,hashlib,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-component-baseline';cache.mkdir(exist_ok=True)
oldroot=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-fairness');source=oldroot/'release4dea-resume-20261104-221122/native-baseline.cpp';old=source.read_text();sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();e=json.loads((source.parent/'evidence.json').read_text());assert sha(source)==e['harness_sha256']=='6092326784b34e29b40bebc863d4366f45e45b433321f6cfcacfae356cf5c61e'
(cache/'original-native-baseline.cpp').write_bytes(source.read_bytes());s=old.replace('#include "lobby/RoomCoordinator.h"','#include "lobby/RoomCoordinator.h"\n#include "lobby/ReplayArchiver.h"')
s=s.replace(''' std::unique_ptr<Authority> authority;
 std::unique_ptr<RoomCoordinator> coordinator;''',''' std::shared_ptr<ReplayArchiveStore> archive;
 std::unique_ptr<Authority> authority;
 std::unique_ptr<RoomCoordinator> coordinator;
 std::unique_ptr<ReplayArchiver> archiver;''')
s=s.replace('''worker_b_active\\n";''','''worker_b_active,archive_controller_pending,archive_controller_bytes,archive_published_groups,archive_controller_failed,archive_store_pending,archive_store_bytes,archive_files,archive_file_bytes,archive_poisoned,archive_closed\\n";''')
s=s.replace(''' samples<<phase<<','<<monoNanos()''',''' const auto ar=archiver?archiver->stats():ReplayArchiver::Stats{};
 const auto st=archive?archive->stats():ReplayArchiveStore::Stats{};
 samples<<phase<<','<<monoNanos()''',1)
s=s.replace('''<<wa.activeRoutes<<','<<wb.activeRoutes<<'\\n';samples.flush();''','''<<wa.activeRoutes<<','<<wb.activeRoutes<<','<<ar.pending<<','<<ar.pendingBytes<<','<<ar.publishedGroups<<','<<ar.failed<<','<<st.pending<<','<<st.pendingBytes<<','<<st.files<<','<<st.fileBytes<<','<<st.poisoned<<','<<st.closed<<'\\n';samples.flush();''',1)
anchor=''' authority=std::make_unique<Authority>(io.get_executor(),std::move(c));''';assert s.count(anchor)==1
s=s.replace(anchor,''' ReplayArchiveStore::Config store;store.directory=c.journal.directory/"archives";
 std::filesystem::create_directories(store.directory.parent_path());
 archive=std::make_shared<ReplayArchiveStore>(io.get_executor(),std::move(store));
 c.archiveStore=archive;
'''+anchor,1)
s=s.replace(''' sample("open");''',''' ReplayArchiver::Config policy;policy.now=Authority::Clock::now;
 archiver=std::make_unique<ReplayArchiver>(io.get_executor(),*authority,archive,std::move(policy));
 std::cout<<"SCOPE manual_2s_component_diagnostic=1 automatic_cohort=0 hot_rooms=0 slo_acceptance=0"<<std::endl;
 sample("open");''',1)
s=s.replace('''&&!a->stats().journalPending&&!b->stats().journalPending;}''','''&&!a->stats().journalPending&&!b->stats().journalPending&&(!archiver||!archiver->stats().pending)&&(!archive||!archive->stats().pending);}''',1)
s=s.replace(''' void warmup(){''',''' void requireArchiveHealthy(){if(!archiver||!archive||archiver->stats().failed||archive->stats().poisoned)throw std::runtime_error("archive pipeline failed or unavailable");}
 void warmup(){''',1)
s=s.replace('''while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();''','''while(!allStarted()&&Mono::now()<deadline){requireArchiveHealthy();auto now=Mono::now();''',1)
oldquiet=''' if(!until([&]{return drained();},30s))throw std::runtime_error("warmup physical work did not drain");
 auto stableUntil=Mono::now()+100ms;while(Mono::now()<stableUntil){io.restart();io.run_for(5ms);if(!drained())stableUntil=Mono::now()+100ms;}sample("warmup_done");'''
newquiet=''' // All real owner work, including archiving, must become quiet inside
 // the original 30s drain budget. No extra manual pulse is generated.
 auto drainEnd=Mono::now()+30s;auto stableUntil=Mono::now()+100ms;
 while(Mono::now()<drainEnd){requireArchiveHealthy();io.restart();io.run_for(5ms);if(!drained())stableUntil=Mono::now()+100ms;else if(Mono::now()>=stableUntil)break;}
 if(!drained()||Mono::now()<stableUntil)throw std::runtime_error("warmup physical work/quiet did not drain inside original30s");
 sample("warmup_done");'''
assert s.count(oldquiet)==1;s=s.replace(oldquiet,newquiet,1)
s=s.replace('''io.run_for(5ms);sample("measurement");}''','''io.run_for(5ms);requireArchiveHealthy();sample("measurement");}''',1)
a=s.index(''' bool close(){''');b=s.index(''' ~Harness(){''',a)
newclose=''' bool close(){
 if(physicallyClosed)return true;
 // Keep the original combined shutdown allowance (two30s phases),
 // now shared by the four ordered dependency barriers.
 const auto end=Mono::now()+60s;
 auto wait=[&](auto predicate){auto remaining=std::chrono::duration_cast<std::chrono::milliseconds>(end-Mono::now());return remaining>0ms&&until(predicate,std::min(30s,std::chrono::duration_cast<std::chrono::seconds>(remaining)));};
 if(coordinator){coordinator->stop();if(!wait([&]{return coordinator->stats().stopped;}))return false;}
 if(archiver){archiver->stop();if(!wait([&]{return archiver->stats().stopped;}))return false;}
 if(authority)authority->stop();if(a)a->stop();if(b)b->stop();
 if(!wait([&]{return (!authority||authority->stats().stopped)&&(!a||a->stats().stopped)&&(!b||b->stats().stopped);}))return false;
 if(archive){archive->stop();if(!wait([&]{return archive->stats().closed;}))return false;}
 sample("physical_closed");
 const auto ar=archiver?archiver->stats():ReplayArchiver::Stats{};const auto st=archive?archive->stats():ReplayArchiveStore::Stats{};
 std::cout<<"ARCHIVE_CLOSED controller_pending="<<ar.pending<<" controller_bytes="<<ar.pendingBytes<<" controller_stopped="<<ar.stopped<<" published_groups="<<ar.publishedGroups<<" store_pending="<<st.pending<<" store_bytes="<<st.pendingBytes<<" files="<<st.files<<" file_bytes="<<st.fileBytes<<" closed="<<st.closed<<std::endl;
 archiver.reset();coordinator.reset();authority.reset();archive.reset();a.reset();b.reset();io.restart();io.poll();physicallyClosed=true;return true;
 }
'''
s=s[:a]+newclose+s[b:]
# A failed physical barrier cannot fall through to ordinary destruction
# of the borrowed Authority. It is explicitly a failed, ungraceful run.
s=s.replace('''closed=h.close();peakFD=h.peakFD;peakRSS=h.peakRSS;}''','''closed=h.close();peakFD=h.peakFD;peakRSS=h.peakRSS;if(!closed){std::cout<<"CLOSE_FAILURE graceful=0 closed=0 reason=physical_barrier_guard p99_ms=unavailable"<<std::endl;std::_Exit(3);}}''',1)
s=s.replace('#include <chrono>','#include <chrono>\n#include <cstdlib>',1)
# Measurement statements must remain byte-identical to the trusted source,
# apart from observing archive failure in its existing IO loop.
oldmeasure=old[old.index(' Metrics measure(){'):old.index(' bool close(){')]
newmeasure=s[s.index(' Metrics measure(){'):s.index(' bool close(){')]
assert oldmeasure==newmeasure.replace('requireArchiveHealthy();sample("measurement");','sample("measurement");')
assert 'maxKeys=' not in s and 'maxStateBytes=' not in s and 'maxRecordBytes=' not in s and 'maxBytes=' not in s
assert 'constexpr std::size_t Ticks=40;' in s and 'auto deadline=Mono::now()+45s;' in s and 'c.autoTicks=false;' in s
(cache/'native-stage3-manual2s.cpp').write_text(s)
(cache/'runtime-wiring.patch').write_text(''.join(difflib.unified_diff(old.splitlines(True),s.splitlines(True),fromfile=str(source),tofile='cache/native-stage3-manual2s.cpp')))
manifest={'status':'CACHE ONLY; not compiled or run; Root must approve final merged source snapshot before use','origin':{'helper':str(source),'sha256':sha(source),'evidence':str(source.parent/'evidence.json'),'commit':e['base_commit'],'actual_prior_result':e['component_result']},'candidate_sha256':sha(cache/'native-stage3-manual2s.cpp'),'scope':'single IO real Authority+Co16+2Workers+same shared Store+independent ReplayArchiver; synthetic trusted registry setup, no Gateway/Auth/PG business acceptance','measurement':{'rooms':1000,'hot_rooms':0,'autoTicks':False,'period_ms':50,'manual_pulses':40,'seconds':2,'all_expected_due':40000,'warm_all1000_seconds':45,'drain_and_quiet_seconds_max':30,'quiet_ms':100,'p99':None,'official_10s_60s_hot_contract_unchanged':True},'limits':'Authority live WAL/key/state/record defaults unchanged; archive Store+Archiver bounded defaults unchanged; existing room capacity1024 andCoInflight16 retained','dependencies':['services/lobby/include/lobby/LobbyAuthority.h archiveStore Config','ReplayArchiveStore','ReplayArchiver borrowingAuthority ctor','RoomCoordinator','two RoomWorker real WALs','normal Release generatedProto and complete linked .a/DSO closure'],'shutdown':'stopCo->stopArchiver/waitstopped->stopAuthority+Workers/waitstopped->stopStore/waitclosed; original total60s max, phase cap30s; no early valueAuthority destruction','risks':['manual requestTick coalesces pending targets: this tests end-to-end progression and all40000 due debt, not automatic20Hz cohort or exact canonical ACK latency','No exact canonical ACK histogram is added; P99 remains unavailable even if all40000 observed. Integration lane owns future histogram.','Controller retained payload and Store retained payload are layered physical loans; do not sum as precise RSS.','Quiet barrier is tightened within original30s, never prolonged to hide tick debt; no manual pulse during drain.','Output state must be fresh/private; shared Store enables real startup archive validation but this helper bootstrap is not a separate restart/recovery acceptance.','If physical barrier fails, helper explicitly emits CLOSE_FAILURE and _Exit3 rather than destroy borrowed Authority with work outstanding; this is ungraceful FAILURE, never0leak/closed/pass, and requires Root review before running.','Future runner must reject old4dea libraries and unapproved dirty source; initial complete CMake Release closure required.'],'no_execution':True}
(cache/'plan.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps({'status':manifest['status'],'origin_sha256':sha(source),'candidate_sha256':manifest['candidate_sha256'],'measurement_body_preserved':True,'runtime_patch_bytes':(cache/'runtime-wiring.patch').stat().st_size},indent=2))