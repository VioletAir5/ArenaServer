from pathlib import Path
import hashlib,json,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/collector-real-bridge'
out.mkdir(parents=True,exist_ok=True)
origin=root/'.cache/co-optimized-release/optimized-11d8f0d-fixed/native-release66-co128-manual2s.cpp'
base=origin.read_text()
assert hashlib.sha256(origin.read_bytes()).hexdigest()=='4dc9bf310336ca565ff88d98a76a8f33528ac33ea31f820175ae07c963d03be3'
prefix=base[:base.index('struct Metrics')].replace('constexpr std::size_t Rooms=1000;','constexpr std::size_t Rooms=2;')
prefix='#include "DueCohortCollector.candidate.h"\n#include <array>\n'+prefix
observer=r'''
using Collector=arena::benchmark::DueCohortCollector<Rooms,20>;
struct BridgeObserver
{
 std::array<std::uint64_t,Collector::bitmapWords> bitmap{};
 AckLatencyHistogram histogram;
 std::optional<Collector> cohort;
 Authority* instance=nullptr;
 Mono::time_point warmStart{},start{},end{};
 std::uint64_t callbacks=0,lateSelected=0;
 bool invalid=false,armed=false;
 void bind(Authority* authority,const std::array<RoomIdentity,Rooms>& ids,Mono::time_point now)
 {
  if(cohort) throw std::logic_error("bridge cannot rebind its observed Authority");
  instance=authority;warmStart=now;start=warmStart+10s;end=start+1s;
  cohort.emplace(authority,ids,bitmap,histogram,warmStart);
 }
 void observe(const Authority::AutoAckObservation& event) noexcept
 {
  if(!cohort || callbacks==UINT64_MAX){invalid=true;return;}
  ++callbacks;
  const auto before=cohort->seen();
  cohort->observe(instance,event);
  if(cohort->seen()>before && event.acknowledged>=end) ++lateSelected;
 }
};
'''
fields=base[base.index('struct Harness{'):base.index(' void open(){')]
fields=fields.replace(' bool physicallyClosed=false;',' bool physicallyClosed=false;\n Authority::Stats finalAuthority;\n bool bootstrapOwnersDrained=false,workerIdentityPreserved=false;')
owners=r'''
 void openOwners(bool automatic,BridgeObserver* observer=nullptr){
 Authority::Config c;std::ifstream boot("/proc/sys/kernel/random/boot_id");std::getline(boot,c.bootId);
 c.journal.directory=output/"state"/"lobby";c.autoTicks=automatic;
 c.rooms.maxRooms=1024;c.registry.maxRooms=1024;c.registry.maxPlayers=1024;c.directoryLimits.maxRooms=1024;
 c.now=Authority::Clock::now;c.wallNow=wallNow;
 ReplayArchiveStore::Config store;store.directory=c.journal.directory/"archives";
 std::filesystem::create_directories(store.directory.parent_path());
 archive=std::make_shared<ReplayArchiveStore>(io.get_executor(),std::move(store));
 c.archiveStore=archive;
 const auto warmStart=Mono::now();
 if(observer)c.onAutoAck=[observer](const auto& event) noexcept {observer->observe(event);};
 authority=std::make_unique<Authority>(io.get_executor(),std::move(c));
 // Bind the new instance before the first io pump. The observer outlives drain.
 if(observer)observer->bind(authority.get(),{id(0),id(1)},warmStart);
 if(!until([&]{return authority->stats().ready;}))throw std::runtime_error("authority startup failed");
 RoomCoordinator::Config co;co.client.token=std::string(48,'R');
 co.client.nodes={{"room-a",{boost::asio::ip::address_v4::loopback(),a->port()}},
                  {"room-b",{boost::asio::ip::address_v4::loopback(),b->port()}}};
 co.maxInflight=128;co.now=Authority::Clock::now;co.wallNow=wallNow;
 coordinator=std::make_unique<RoomCoordinator>(io.get_executor(),*authority,std::move(co));
 if(!until([&]{return coordinator->stats().ready&&coordinator->stats().healthyWorkers==2;}))
  throw std::runtime_error("actual worker probes failed");
 ReplayArchiver::Config policy;policy.now=Authority::Clock::now;
 archiver=std::make_unique<ReplayArchiver>(io.get_executor(),*authority,archive,std::move(policy));
 sample(automatic?"auto_open":"bootstrap_open");
 }
 void open(){
 auto worker=[&](std::string node){service::room::RoomWorker::Config c;c.nodeId=node;
 c.token=std::string(48,'R');c.directory=output/"state"/node;c.maxRooms=1024;
 return std::make_unique<service::room::RoomWorker>(io.get_executor(),std::move(c));};
 a=worker("room-a");b=worker("room-b");openOwners(false);
 }
'''
bootstrap=base[base.index(' static void capture('):base.index(' bool allStarted()')]
bootstrap=bootstrap.replace('not exactly1000 durable joined rooms','not exact bridge durable joined rooms')
bootstrap=bootstrap.replace('tick ran before all1000 created and joined','tick ran before both bridge rooms created and joined')
bridge=r'''
 bool drainOwners(Mono::time_point end){
 auto wait=[&](auto predicate){auto remaining=std::chrono::duration_cast<std::chrono::milliseconds>(end-Mono::now());
 return remaining>0ms&&until(predicate,std::min(30000ms,remaining));};
 if(coordinator){coordinator->stop();if(!wait([&]{return coordinator->stats().stopped;}))return false;}
 if(archiver){archiver->stop();if(!wait([&]{return archiver->stats().stopped;}))return false;}
 if(authority){authority->stop();if(!wait([&]{return authority->stats().stopped;}))return false;}
 if(archive){archive->stop();if(!wait([&]{return archive->stats().closed;}))return false;}
 const auto au=authority?authority->stats():Authority::Stats{};
 const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};
 const auto ar=archiver?archiver->stats():ReplayArchiver::Stats{};
 const auto st=archive?archive->stats():ReplayArchiveStore::Stats{};
 const bool drained=(!authority||(au.stopped&&!au.pending&&!au.roomPending&&!au.writeInFlight&&au.journal.closed))&&
 (!coordinator||(co.stopped&&!co.inflight&&!co.rpcInflight&&!co.walInflight&&!co.cacheHintInflight))&&
 (!archiver||(ar.stopped&&!ar.pending&&!ar.pendingBytes))&&
 (!archive||(st.closed&&!st.pending&&!st.pendingBytes&&!st.reservedBytes&&!st.reservedFiles));
 if(!drained)return false;
 if(authority)finalAuthority=au;
 sample("owners_closed");
 std::cout<<"OWNERS_BARRIER proven=1 authority_wal_closed="<<au.journal.closed
 <<" archive_closed="<<st.closed<<" controller_pending="<<ar.pending<<" store_pending="<<st.pending<<std::endl;
 archiver.reset();coordinator.reset();authority.reset();archive.reset();io.restart();io.poll();return true;
 }
 void restartAutomatic(BridgeObserver& observer){
 const auto aId=a->stats().workerId,bId=b->stats().workerId;
 if(!drainOwners(Mono::now()+60s))throw std::runtime_error("bootstrap owners physical drain failed");
 bootstrapOwnersDrained=true;
 workerIdentityPreserved=a->stats().workerId==aId&&b->stats().workerId==bId&&
 a->stats().ready&&b->stats().ready&&!a->stats().journalClosed&&!b->stats().journalClosed;
 if(!workerIdentityPreserved)throw std::runtime_error("bootstrap restart replaced or closed a Worker");
 openOwners(true,&observer);
 std::cout<<"AUTOMATIC_INSTANCE bound=1 worker_uuid_preserved=1 warm_start_ns="
 <<std::chrono::duration_cast<std::chrono::nanoseconds>(observer.warmStart.time_since_epoch()).count()
 <<" T0_ns="<<std::chrono::duration_cast<std::chrono::nanoseconds>(observer.start.time_since_epoch()).count()
 <<" T1_ns="<<std::chrono::duration_cast<std::chrono::nanoseconds>(observer.end.time_since_epoch()).count()<<std::endl;
 }
 void requireHealthy(const BridgeObserver& observer){
 if(!authority||!archiver||!archive||authority->stats().failed||archiver->stats().failed||
 archive->stats().poisoned||observer.invalid||!observer.cohort||observer.cohort->errors())
 throw std::runtime_error("bridge runtime or collector failed");
 }
 void runCohort(BridgeObserver& observer){
 if(!observer.cohort)throw std::runtime_error("collector not bound");
 while(observer.cohort->warmRooms()!=Rooms && Mono::now()<observer.start){
  requireHealthy(observer);io.restart();io.run_for(5ms);
 }
 requireHealthy(observer);
 // There is exactly one IO thread and it is paused here, outside run_for.
 // This arm does not move either original deadline when warmup is late.
 observer.armed=observer.cohort->arm(observer.start,observer.end);
 if(!observer.armed)throw std::runtime_error("real automatic warmup could not arm before fixed T0");
 sample("armed");
 const auto tailGuard=observer.end+30s;
 auto nextSample=Mono::now()+50ms;
 while(Mono::now()<observer.end || !observer.cohort->complete()){
  requireHealthy(observer);
  if(Mono::now()>=tailGuard)throw std::runtime_error("cohort incomplete at original30s tail guard");
  io.restart();io.run_for(5ms);
  if(Mono::now()>=nextSample){sample("auto_cohort");nextSample=Mono::now()+50ms;}
 }
 requireHealthy(observer);
 std::cout<<"COHORT_CAPTURE expected="<<Collector::expected<<" seen="<<observer.cohort->seen()
 <<" missing="<<observer.cohort->missing()<<" errors="<<observer.cohort->errors()
 <<" callback_total="<<observer.callbacks<<" late_selected="<<observer.lateSelected
 <<" end_reached="<<(Mono::now()>=observer.end)<<std::endl;
 }
 bool close(){
 if(physicallyClosed)return true;
 const auto end=Mono::now()+60s;
 if(!drainOwners(end))return false;
 if(a)a->stop();if(b)b->stop();
 auto wait=[&](auto predicate){auto remaining=std::chrono::duration_cast<std::chrono::milliseconds>(end-Mono::now());
 return remaining>0ms&&until(predicate,std::min(30000ms,remaining));};
 if(!wait([&]{return (!a||a->stats().stopped)&&(!b||b->stats().stopped);}))return false;
 const auto workerDrained=[](const auto& w){return w.stopped&&w.journalClosed&&!w.journalPending&&
 !w.activeJobs&&!w.computing&&!w.pendingOperations&&!w.pendingBytes&&!w.rpcPeers&&!w.rpcActive&&!w.completionFailed;};
 const auto wa=a?a->stats():service::room::RoomWorker::Stats{},wb=b?b->stats():service::room::RoomWorker::Stats{};
 const bool physical=(!a||workerDrained(wa))&&(!b||workerDrained(wb));
 std::cout<<"PHYSICAL_BARRIER proven="<<physical<<" authority_wal_closed="<<finalAuthority.journal.closed
 <<" worker_a_wal_closed="<<wa.journalClosed<<" worker_b_wal_closed="<<wb.journalClosed
 <<" worker_a_jobs="<<wa.activeJobs<<" worker_b_jobs="<<wb.activeJobs
 <<" worker_a_ops="<<wa.pendingOperations<<" worker_b_ops="<<wb.pendingOperations
 <<" worker_a_bytes="<<wa.pendingBytes<<" worker_b_bytes="<<wb.pendingBytes
 <<" worker_a_rpc="<<wa.rpcActive<<" worker_b_rpc="<<wb.rpcActive
 <<" worker_a_peers="<<wa.rpcPeers<<" worker_b_peers="<<wb.rpcPeers<<std::endl;
 if(!physical)return false;
 sample("physical_closed");
 a.reset();b.reset();io.restart();io.poll();physicallyClosed=true;return true;
 }
 ~Harness(){if(!physicallyClosed)close();}
};
int main(int argc,char** argv){
 if(argc!=2)return 64;
 const std::filesystem::path output=argv[1];std::filesystem::create_directories(output);
 const auto before=fdCount(),threadsBefore=taskCount();
 BridgeObserver observer;
 bool ran=false,closed=false,restarted=false;Authority::Stats finalAuthority;
 std::size_t peakFD=0,peakRSS=0;
 std::cout<<"SCOPE plumbing_only=1 automatic=1 normal_rooms=2 trusted_unmanaged_players_per_room=1 hot_rooms=0 formal_slo=0"<<std::endl;
 {
  Harness h(output);
  try{h.open();h.bootstrap();h.restartAutomatic(observer);restarted=h.bootstrapOwnersDrained&&h.workerIdentityPreserved;
      h.runCohort(observer);ran=true;}
  catch(const std::exception& ex){std::cout<<"BRIDGE_ERROR "<<ex.what()<<std::endl;}
  closed=h.close();finalAuthority=h.finalAuthority;peakFD=h.peakFD;peakRSS=h.peakRSS;
  if(!closed){std::cout<<"CLOSE_FAILURE graceful=0 physical_closed=0"<<std::endl;std::_Exit(3);}
 }
 const auto after=fdCount(),threadsAfter=taskCount();
 const auto upper=observer.cohort?observer.cohort->p99UpperBoundNanos(finalAuthority.autoAckObservationFailures,closed):std::nullopt;
 const bool valid=ran&&restarted&&closed&&!finalAuthority.failed&&!finalAuthority.autoAckObservationFailures&&
 !observer.invalid&&observer.armed&&observer.cohort&&observer.cohort->complete()&&
 observer.histogram.sampleCount==Collector::expected&&
 observer.callbacks==finalAuthority.autoApplied&&upper&&before==after&&threadsBefore==threadsAfter;
 std::cout<<"BRIDGE_RESULT accepted="<<valid<<" expected="<<Collector::expected
 <<" seen="<<(observer.cohort?observer.cohort->seen():0)
 <<" missing="<<(observer.cohort?observer.cohort->missing():Collector::expected)
 <<" collector_errors="<<(observer.cohort?observer.cohort->errors():0)
 <<" observer_failures="<<finalAuthority.autoAckObservationFailures<<" authority_failed="<<finalAuthority.failed
 <<" callback_total="<<observer.callbacks<<" auto_applied="<<finalAuthority.autoApplied
 <<" sample_count="<<observer.histogram.sampleCount<<" late_selected="<<observer.lateSelected
 <<" p99_upper_ns="<<(upper?std::to_string(*upper):"unavailable")
 <<" physical_closed="<<closed<<" fd_before="<<before<<" fd_after="<<after
 <<" threads_before="<<threadsBefore<<" threads_after="<<threadsAfter
 <<" peak_fd="<<peakFD<<" peak_rss_kb="<<peakRSS<<" formal_slo=0"<<std::endl;
 return valid?0:3;
}
'''
source=prefix+observer+fields+owners+bootstrap+bridge
# Bootstrap is the only inherited path; automatic execution has no manual pulses.
assert 'requestTick' not in source
path=out/'collector-real-bridge.cpp'
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
'--assume-filename='+str(root/'tests/lobby/collector-real-bridge.cpp')],input=source,text=True,capture_output=True,check=True).stdout
path.write_text(formatted)
plan={
'status':'CACHEONLY / UNCOMPILED / UNRUN / no productsource edits',
'base_source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
'origin_helper':str(origin),'origin_sha256':hashlib.sha256(origin.read_bytes()).hexdigest(),
'bridge':str(path),'bridge_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
'collector':str(root/'.cache/day35-observability/due-cohort-collector/DueCohortCollector.candidate.h'),
'collector_sha256':hashlib.sha256((root/'.cache/day35-observability/due-cohort-collector/DueCohortCollector.candidate.h').read_bytes()).hexdigest(),
'population':'2real rooms,1trusted unmanaged registryplayer each; realCo/2Workers/3separateWAL/loopbackRPC/same sharedStore/Archiver. NOT managed2player/fullGatewayAuthPG or formal100k+1000.',
'phases':['autoTicksfalse realWALbootstrapCreate+join exactexisting helper method, actor0logical0before transition',
'Co stop/drain -> Archiverstop/drain -> Authoritystop/drain -> Storestop/closed -> destroyowners; keep bothWorkerobjects/UUIDs/privateWALs open',
'newStore+newAuthorityautoTickstrue sameWAL; bind actualnewAuthority intoCollector before firstio pump; newCo/Archiver reuseWorkers',
'actualonAutoAck only warms roworigins; single IO paused outside run_for armsfixedT0=auto-instance warmStart+10s/T1=T0+1s; no manually constructedevents/virtualtime/proposals',
'full40targetbitmap + finiteHistogram, realruntime continues throughT1 evenearlycomplete, keep originaldue lateACKs up tofixedT1+30stailguard',
'fullCo/Archiver/Authority/Store thenWorker physicaldrain undercombined60s/perphase30s; allcallbackborrowers outliveowners; observer lives beyond finalclose'],
'bridge_success':'Runtimefailedfalse + sourceobservationFailures0 + collectorerrors0 + 40seen/samplecount + independentendT1/physical3WAL/Store/FD/thread/PID gates. P99reportedupperonly; <=10ms is NOT this plumbing passcriterion.',
'not_covered':['No deliberate physicalWAL hold spanningT1 yet; lateness logic preserves actual late events but may record0. Arithmetic9candidate alreadytests late/unknown/duplicate; thisbridge does not injectinvalid observations.',
'No hotload/official60s/1000normal population/replay1.2M proof/SAN acceptance/full6process acceptance.',
'GlobalautoApplied equals allactualcallbacks only checked afterfinalAuthoritystopped; it is not equal to cohortsample40 or a samebatchcallbackcounter.'],
'future_compile':'Root releases CPU then use currentbcaf auditedRelease helper compile/link metadata, replace onlyhelperTU/output with bridge cache object and addcollector header-I. Actual.d must contain this bridge + actualcollector3e9 + realAuthority/AckHistogram. No productCMake/archives/object overwrite. Latest parent evidence must be terminal at build/run capture; do not pin intermediateJSON SHA now.',
'future_parent':str(root/'.cache/co-optimized-release/optimized-bcaf78e/evidence.json'),
'no_native':True}
(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'out':str(out),'bridgeSHA':plan['bridge_sha256'],'collectorSHA':plan['collector_sha256'],
'lines':len(formatted.splitlines()),'noNative':True,'sourceClean':not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()},indent=2))
