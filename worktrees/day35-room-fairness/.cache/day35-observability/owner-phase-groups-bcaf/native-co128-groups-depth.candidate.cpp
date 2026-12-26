#include "PhaseTiming.hpp"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <iostream>
#include <memory>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <unistd.h>
#include <boost/asio/io_context.hpp>
#include "lobby/RoomCoordinator.h"
#include "lobby/ReplayArchiver.h"
#include "room/RoomWorker.h"
using namespace std::chrono_literals;
using namespace service::lobby;
using Authority=LobbyAuthority;
using Mono=std::chrono::steady_clock;
constexpr std::size_t Rooms=1000;
std::int64_t wallNow(){return std::chrono::duration_cast<std::chrono::seconds>(std::chrono::system_clock::now().time_since_epoch()).count();}
std::int64_t monoNanos(){return std::chrono::duration_cast<std::chrono::nanoseconds>(Mono::now().time_since_epoch()).count();}
std::int64_t ownerNanos(){return std::chrono::duration_cast<std::chrono::nanoseconds>(Authority::Clock::now().time_since_epoch()).count();}
std::size_t fdCount(){std::size_t n=0;for(const auto& p:std::filesystem::directory_iterator("/proc/self/fd")){(void)p;++n;}return n;}
std::size_t statusValue(const char* name){std::ifstream in("/proc/self/status");std::string line;while(std::getline(in,line))if(line.starts_with(name)){auto i=line.find_first_of("0123456789");return i==std::string::npos?0:std::stoull(line.substr(i));}return 0;}
std::size_t taskCount(){std::size_t n=0;for(const auto& p:std::filesystem::directory_iterator("/proc/self/task")){(void)p;++n;}return n;}
struct Metrics{std::uint64_t logical=0,physical=0,missing=0;std::uint64_t min=UINT64_MAX,max=0;std::size_t advanced=0;};
struct Harness{
 boost::asio::io_context io;
 std::filesystem::path output;
 std::unique_ptr<service::room::RoomWorker> a,b;
 std::shared_ptr<ReplayArchiveStore> archive;
 std::unique_ptr<Authority> authority;
 std::unique_ptr<RoomCoordinator> coordinator;
 std::unique_ptr<ReplayArchiver> archiver;
 std::ofstream samples;
 std::size_t peakFD=0,peakRSS=0;
 bool physicallyClosed=false;
 explicit Harness(std::filesystem::path p):output(std::move(p)),samples(output/"resources.csv"){
 samples<<"phase,mono_ns,fd,rss_kb,hwm_kb,authority_pending,authority_room_pending,write_inflight,coord_jobs,coord_rpc,coord_wal,worker_a_jobs,worker_b_jobs,worker_a_peers,worker_b_peers,worker_a_active,worker_b_active,archive_controller_pending,archive_controller_bytes,archive_published_groups,archive_controller_failed,archive_store_pending,archive_store_bytes,archive_files,archive_file_bytes,archive_poisoned,archive_closed\n";
 }
 void sample(const char* phase){
 ::arena::day35_phase::OwnerScope day35OwnerScope{
     ::arena::day35_phase::OwnerGroup::HarnessSample};
 auto fd=fdCount(),rss=statusValue("VmRSS:");peakFD=std::max(peakFD,fd);peakRSS=std::max(peakRSS,rss);
 const auto au=authority?authority->stats():Authority::Stats{};
 const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};
 const auto wa=a?a->stats():service::room::RoomWorker::Stats{},wb=b?b->stats():service::room::RoomWorker::Stats{};
 const auto ar=archiver?archiver->stats():ReplayArchiver::Stats{};
 const auto st=archive?archive->stats():ReplayArchiveStore::Stats{};
 samples<<phase<<','<<monoNanos()<<','<<fd<<','<<rss<<','<<statusValue("VmHWM:")<<','<<au.pending<<','<<au.roomPending<<','<<au.writeInFlight<<','<<co.inflight<<','<<co.rpcInflight<<','<<co.walInflight<<','<<wa.activeJobs<<','<<wb.activeJobs<<','<<wa.rpcPeers<<','<<wb.rpcPeers<<','<<wa.activeRoutes<<','<<wb.activeRoutes<<','<<ar.pending<<','<<ar.pendingBytes<<','<<ar.publishedGroups<<','<<ar.failed<<','<<st.pending<<','<<st.pendingBytes<<','<<st.files<<','<<st.fileBytes<<','<<st.poisoned<<','<<st.closed<<'\n';samples.flush();
 }
 template<class P> bool until(P predicate,std::chrono::milliseconds budget=10s){auto end=Mono::now()+budget;while(!predicate()&&Mono::now()<end){io.restart();io.run_for(5ms);}return predicate();}
 void open(){
 auto worker=[&](std::string node){service::room::RoomWorker::Config c;c.nodeId=node;c.token=std::string(48,'R');c.directory=output/"state"/node;c.maxRooms=1024;return std::make_unique<service::room::RoomWorker>(io.get_executor(),std::move(c));};
 a=worker("room-a");b=worker("room-b");
 Authority::Config c;std::ifstream boot("/proc/sys/kernel/random/boot_id");std::getline(boot,c.bootId);c.journal.directory=output/"state"/"lobby";c.autoTicks=false;c.rooms.maxRooms=1024;c.registry.maxRooms=1024;c.registry.maxPlayers=1024;c.directoryLimits.maxRooms=1024;c.now=Authority::Clock::now;c.wallNow=wallNow;
 ReplayArchiveStore::Config store;store.directory=c.journal.directory/"archives";
 std::filesystem::create_directories(store.directory.parent_path());
 archive=std::make_shared<ReplayArchiveStore>(io.get_executor(),std::move(store));
 c.archiveStore=archive;
 authority=std::make_unique<Authority>(io.get_executor(),std::move(c));
 if(!until([&]{return authority->stats().ready;}))throw std::runtime_error("authority startup failed");
 RoomCoordinator::Config co;co.client.token=std::string(48,'R');co.client.nodes={{"room-a",{boost::asio::ip::address_v4::loopback(),a->port()}},{"room-b",{boost::asio::ip::address_v4::loopback(),b->port()}}};co.maxInflight=128;co.now=Authority::Clock::now;co.wallNow=wallNow;
 coordinator=std::make_unique<RoomCoordinator>(io.get_executor(),*authority,std::move(co));
 if(!until([&]{return coordinator->stats().ready&&coordinator->stats().healthyWorkers==2;}))throw std::runtime_error("actual worker probes failed");
 ReplayArchiver::Config policy;policy.now=Authority::Clock::now;
 archiver=std::make_unique<ReplayArchiver>(io.get_executor(),*authority,archive,std::move(policy));
 std::cout<<"SCOPE manual_2s_component_diagnostic=1 automatic_cohort=0 hot_rooms=0 slo_acceptance=0"<<std::endl;
 sample("open");
 }
 static void capture(Authority::Capture cb){arena::protocol::Envelope p;p.set_msg_id(arena::protocol::MSG_PONG);p.mutable_pong();cb(std::move(p));}
 void transact(Authority::Mutation mutation){
 using Result=std::expected<Authority::CommitReply,Authority::Error>;auto done=std::make_shared<std::optional<Result>>();
 auto call=authority->submit(std::move(mutation),Authority::Clock::now()+8s,[done](auto result){*done=std::move(result);});
 if(!call||!until([&]{return done->has_value();},9s)||!**done||!(***done).reply)throw std::runtime_error("trusted setup transaction rejected or not ACKed");
 }
 static RoomIdentity id(std::size_t i){return {1000+i,1+i};}
 void bootstrap(){
 for(std::size_t start=0;start<Rooms;start+=32){const auto stop=std::min(Rooms,start+32);
 transact([start,stop](auto& work,auto cb){
 for(auto i=start;i<stop;++i){const auto identity=id(i);auto* p=work.meta.add_pending_rooms();p->set_room_id(identity.room);p->set_incarnation(identity.incarnation);p->set_created_unix_ms(static_cast<std::uint64_t>(work.wallNow)*1000);p->set_deadline_nanos(std::chrono::duration_cast<std::chrono::nanoseconds>((work.now+10s).time_since_epoch()).count());work.meta.set_incarnation_high_water(identity.incarnation);}
 capture(std::move(cb));});
 coordinator->wake();
 if(!until([&]{auto view=authority->snapshot();for(auto i=start;i<stop;++i)if(!view->directory->find(id(i)))return false;return true;},9s))throw std::runtime_error("real worker create replies were not canonical ACKed");
 transact([start,stop](auto& work,auto cb){
 for(auto i=start;i<stop;++i){auto identity=id(i);auto player=i+1;auto epoch=work.meta.reserved_epoch()+1;work.meta.set_reserved_epoch(epoch);auto handle=work.meta.transport_high_water()+1;work.meta.set_transport_high_water(handle);
 service::auth::IssuedToken verified{"synthetic-trusted-fixture",{arena::domain::PlayerId{player},epoch,static_cast<std::uint64_t>(work.wallNow+3600)}};
 SessionBinding binding{verified.claims.playerId,handle,epoch};
 auto installed=work.online->installVerified(verified,handle,{},work.leaseClock(),work.kickFactory()(binding));
 if(!installed||!work.online->joinRoom(binding,arena::domain::RoomId{identity.room}))throw std::runtime_error("trusted registry join failed");
 auto* t=work.meta.add_transports();t->set_gateway_instance("native-component-fixture");t->set_connection_id(handle+100);t->set_handle(handle);t->set_player_id(player);t->set_epoch(epoch);t->set_token_expires_at_unix(work.wallNow+3600);t->set_lease_deadline_nanos(std::chrono::duration_cast<std::chrono::nanoseconds>((work.now+1h).time_since_epoch()).count());
 auto* pending=work.meta.mutable_pending_rooms();for(int j=pending->size();j-->0;)if(pending->Get(j).room_id()==identity.room)pending->DeleteSubrange(j,1);
 }
 capture(std::move(cb));});
 sample("bootstrap");std::cout<<"BOOTSTRAP "<<stop<<" mono_ns="<<monoNanos()<<std::endl;
 }
 auto view=authority->snapshot();if(view->roomImages.size()!=Rooms||view->core.registry.entries.size()!=Rooms||view->meta.pending_rooms_size()!=0)throw std::runtime_error("not exactly1000 durable joined rooms");
 for(const auto& [identity,image]:view->roomImages)if(image->logicalCutoff||image->actor.tick)throw std::runtime_error("tick ran before all1000 created and joined");
 std::cout<<"BOOTSTRAP_COMPLETE rooms="<<Rooms<<" revision="<<view->revision<<std::endl;
 }
 bool allStarted(){auto view=authority->snapshot();for(std::size_t i=0;i<Rooms;++i){auto f=view->roomImages.find(id(i));if(f==view->roomImages.end()||f->second->actor.tick<1||f->second->actor.players.size()!=1)return false;}return true;}
 bool drained(){const auto au=authority->stats();const auto co=coordinator->stats();return !au.pending&&!au.writeInFlight&&!co.inflight&&!co.rpcInflight&&!co.walInflight&&!a->stats().activeJobs&&!b->stats().activeJobs&&!a->stats().journalPending&&!b->stats().journalPending&&(!archiver||!archiver->stats().pending)&&(!archive||!archive->stats().pending);}
 void requireArchiveHealthy(){if(!archiver||!archive||archiver->stats().failed||archive->stats().poisoned)throw std::runtime_error("archive pipeline failed or unavailable");}
 void warmup(){
 auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;std::size_t requests=0;
 while(!allStarted()&&Mono::now()<deadline){requireArchiveHealthy();auto now=Mono::now();if(now>=due){authority->requestTick();coordinator->wake();++requests;due+=50ms;}io.restart();io.run_for(5ms);}
 if(!allStarted()){debugState();throw std::runtime_error("real initial cutoffs did not warm all1000 rooms");}
 // All real owner work, including archiving, must become quiet inside
 // the original 30s drain budget. No extra manual pulse is generated.
 auto drainEnd=Mono::now()+30s;auto stableUntil=Mono::now()+100ms;
 while(Mono::now()<drainEnd){requireArchiveHealthy();io.restart();io.run_for(5ms);if(!drained())stableUntil=Mono::now()+100ms;else if(Mono::now()>=stableUntil)break;}
 if(!drained()||Mono::now()<stableUntil)throw std::runtime_error("warmup physical work/quiet did not drain inside original30s");
 sample("warmup_done");std::cout<<"WARMUP requests="<<requests<<" revision="<<authority->snapshot()->revision<<std::endl;
 }
 void debugState(){
 auto au=authority->stats();auto co=coordinator->stats();auto view=authority->snapshot();std::size_t inbox=0,cutoffs=0;std::uint64_t admitted=0;for(auto identity:view->directory->ids()){auto* r=view->directory->find(identity);inbox+=r->inbox.size();admitted+=r->admittedTick;for(const auto& input:r->inbox)cutoffs+=input.operation.kind==RoomIngressKind::Tick;}
 std::cout<<"ACTUAL_STATE revision="<<view->revision<<" authority_ready="<<au.ready<<" authority_failed="<<au.failed<<" committed="<<au.committed<<" rejected="<<au.rejected<<" pending="<<au.pending<<" journal_committed="<<au.journal.committed<<" journal_conflicts="<<au.journal.conflicts<<" journal_poisoned="<<au.journal.poisoned<<" coord_applied="<<co.applied<<" coord_rejected="<<co.rejected<<" coord_created="<<co.created<<" inbox="<<inbox<<" cutoff_items="<<cutoffs<<" admitted_ticks="<<admitted<<std::endl;
 }
 Metrics measure(){
 const auto before=authority->snapshot();const auto anchor=Mono::now()+50ms;constexpr std::size_t Ticks=40;
 std::promise<std::shared_ptr<const Authority::Snapshot>> captured;auto future=captured.get_future();std::atomic<std::int64_t> capturedAt{0};std::atomic<std::size_t> signals{0};std::ofstream dueLog(output/"due-signals.csv");dueLog<<"ordinal,absolute_due_ns,actual_request_ns\n";
 std::jthread driver([&]{for(std::size_t n=1;n<=Ticks;++n){auto due=anchor+n*50ms;std::this_thread::sleep_until(due);auto actual=monoNanos();authority->requestTick();coordinator->wake();signals.fetch_add(1);dueLog<<n<<','<<std::chrono::duration_cast<std::chrono::nanoseconds>(due.time_since_epoch()).count()<<','<<actual<<'\n';}std::this_thread::sleep_until(anchor+Ticks*50ms+10ms);capturedAt.store(monoNanos());captured.set_value(authority->snapshot());});
 auto guard=Mono::now()+15s;while(future.wait_for(0ms)!=std::future_status::ready&&Mono::now()<guard){io.restart();io.run_for(5ms);requireArchiveHealthy();sample("measurement");}
 if(future.wait_for(0ms)!=std::future_status::ready)throw std::runtime_error("absolute due observer guard exceeded");
 const auto after=future.get();driver.join();
 std::ofstream rows(output/"rooms.csv");rows<<"room,incarnation,base_logical,end_logical,base_physical,end_physical,expected,durable_logical,durable_physical,unacknowledged_due,inbox\n";
 Metrics m;for(std::size_t i=0;i<Rooms;++i){auto identity=id(i);const auto* old=before->directory->find(identity);const auto* next=after->directory->find(identity);if(!old||!next||next->image.logicalTick<old->image.logicalTick||next->image.tick<old->image.tick)throw std::runtime_error("canonical route missing or rolled back");auto logical=next->image.logicalTick-old->image.logicalTick,physical=next->image.tick-old->image.tick;auto missing=Ticks>logical?Ticks-logical:0;m.logical+=logical;m.physical+=physical;m.missing+=missing;m.min=std::min(m.min,logical);m.max=std::max(m.max,logical);m.advanced+=logical>0;rows<<identity.room<<','<<identity.incarnation<<','<<old->image.logicalTick<<','<<next->image.logicalTick<<','<<old->image.tick<<','<<next->image.tick<<','<<Ticks<<','<<logical<<','<<physical<<','<<missing<<','<<next->inbox.size()<<'\n';}
 auto expectedEnd=std::chrono::duration_cast<std::chrono::nanoseconds>((anchor+Ticks*50ms+10ms).time_since_epoch()).count();::arena::day35_phase::noteCapture(capturedAt.load(),expectedEnd);
 std::cout<<"MEASUREMENT expected_due="<<Rooms*Ticks<<" actual_signals="<<signals.load()<<" durable_logical="<<m.logical<<" durable_physical="<<m.physical<<" missing="<<m.missing<<" advanced_rooms="<<m.advanced<<" min="<<m.min<<" max="<<m.max<<" snapshot_revision="<<after->revision<<" observer_lateness_ns="<<(capturedAt.load()-expectedEnd)<<" p99_ms=unavailable"<<std::endl;
 debugState();return m;
 }
 bool close(){
 if(physicallyClosed)return true;
 // Keep the original combined shutdown allowance (two30s phases),
 // now shared by the four ordered dependency barriers.
 const auto end=Mono::now()+60s;
 auto wait=[&](auto predicate){auto remaining=std::chrono::duration_cast<std::chrono::milliseconds>(end-Mono::now());return remaining>0ms&&until(predicate,std::min(30000ms,remaining));};
 if(coordinator){coordinator->stop();if(!wait([&]{return coordinator->stats().stopped;}))return false;}
 if(archiver){archiver->stop();if(!wait([&]{return archiver->stats().stopped;}))return false;}
 if(authority)authority->stop();if(a)a->stop();if(b)b->stop();
 if(!wait([&]{return (!authority||authority->stats().stopped)&&(!a||a->stats().stopped)&&(!b||b->stats().stopped);}))return false;
 if(archive){archive->stop();if(!wait([&]{return archive->stats().closed;}))return false;}
 const auto au=authority?authority->stats():Authority::Stats{};
 const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};::arena::day35_phase::closedRejected=co.rejected;
 const auto wa=a?a->stats():service::room::RoomWorker::Stats{};
 const auto wb=b?b->stats():service::room::RoomWorker::Stats{};
 const auto arCheck=archiver?archiver->stats():ReplayArchiver::Stats{};
 const auto stCheck=archive?archive->stats():ReplayArchiveStore::Stats{};
 const auto workerDrained=[](const auto& w){return w.stopped&&w.journalClosed&&!w.journalPending&&!w.activeJobs&&!w.computing&&!w.pendingOperations&&!w.pendingBytes&&!w.rpcPeers&&!w.rpcActive&&!w.completionFailed;};
 const bool physical=!au.pending&&!au.roomPending&&!au.writeInFlight&&au.journal.closed&&
   co.stopped&&!co.inflight&&!co.rpcInflight&&!co.walInflight&&!co.cacheHintInflight&&
   workerDrained(wa)&&workerDrained(wb)&&arCheck.stopped&&!arCheck.pending&&!arCheck.pendingBytes&&
   stCheck.closed&&!stCheck.pending&&!stCheck.pendingBytes&&!stCheck.reservedBytes&&!stCheck.reservedFiles;
 std::cout<<"PHYSICAL_BARRIER proven="<<physical<<" authority_pending="<<au.pending<<" authority_wal_closed="<<au.journal.closed
 <<" worker_a_jobs="<<wa.activeJobs<<" worker_a_computing="<<wa.computing<<" worker_a_ops="<<wa.pendingOperations<<" worker_a_bytes="<<wa.pendingBytes<<" worker_a_rpc="<<wa.rpcActive<<" worker_a_peers="<<wa.rpcPeers<<" worker_a_wal_closed="<<wa.journalClosed
 <<" worker_b_jobs="<<wb.activeJobs<<" worker_b_computing="<<wb.computing<<" worker_b_ops="<<wb.pendingOperations<<" worker_b_bytes="<<wb.pendingBytes<<" worker_b_rpc="<<wb.rpcActive<<" worker_b_peers="<<wb.rpcPeers<<" worker_b_wal_closed="<<wb.journalClosed<<std::endl;
 if(!physical)return false;
 sample("physical_closed");
 const auto ar=archiver?archiver->stats():ReplayArchiver::Stats{};const auto st=archive?archive->stats():ReplayArchiveStore::Stats{};
 std::cout<<"ARCHIVE_CLOSED controller_pending="<<ar.pending<<" controller_bytes="<<ar.pendingBytes<<" controller_stopped="<<ar.stopped<<" published_groups="<<ar.publishedGroups<<" store_pending="<<st.pending<<" store_bytes="<<st.pendingBytes<<" files="<<st.files<<" file_bytes="<<st.fileBytes<<" closed="<<st.closed<<std::endl;
 archiver.reset();coordinator.reset();authority.reset();archive.reset();a.reset();b.reset();io.restart();io.poll();physicallyClosed=true;return true;
 }
 ~Harness(){if(!physicallyClosed)close();}
};
namespace {
std::array<std::array<unsigned, 5>, 3> capturedOwnerDepth{};
std::array<bool, 3> capturedOwnerDepthFilled{};
void captureOwnerDepth(unsigned slot) noexcept {
    capturedOwnerDepth[slot] = ::arena::day35_phase::ownerDepth;
    capturedOwnerDepthFilled[slot] = true;
}
bool dumpOwnerDepth(const std::filesystem::path& output) noexcept {
    try {
        std::ofstream f(output/"owner-depth.json");
        f << "{\"filled\":[";
        for (unsigned i=0;i<3;++i) { if(i) f<<','; f<<(capturedOwnerDepthFilled[i]?"true":"false"); }
        f << "],\"depth\":[";
        for (unsigned i=0;i<3;++i) {
            if(i) f<<','; f<<'[';
            for(unsigned j=0;j<5;++j) { if(j) f<<','; f<<capturedOwnerDepth[i][j]; }
            f<<']';
        }
        f << "]}\n"; f.flush(); return static_cast<bool>(f);
    } catch(...) { return false; }
}
}
int main(int argc,char** argv){::arena::day35_phase::markers(day35_authority_phase_variant_marker(),day35_coordinator_phase_variant_marker());::arena::day35_phase::groupMarkers(day35_worker_owner_groups_variant_marker(),day35_archiver_owner_groups_variant_marker(),day35_store_owner_groups_variant_marker());
 if(argc!=2)return 64;std::filesystem::path output=argv[1];std::filesystem::create_directories(output);const auto before=fdCount(),threadsBefore=taskCount();Metrics result;bool ran=false,closed=false;std::size_t peakFD=0,peakRSS=0;std::string error;
 std::cout<<"PROCESS pid="<<getpid()<<" fd_before="<<before<<" owner_now_ns="<<ownerNanos()<<" mono_now_ns="<<monoNanos()<<std::endl;
 {Harness h(output);try{h.open();h.bootstrap();h.warmup();::arena::day35_phase::snapshot(0,h.coordinator->stats().rejected);captureOwnerDepth(0);result=h.measure();::arena::day35_phase::snapshot(1,h.coordinator->stats().rejected);captureOwnerDepth(1);ran=true;}catch(const std::exception& ex){error=ex.what();std::cout<<"DIAGNOSTIC_ERROR "<<error<<std::endl;}closed=h.close();if(closed){::arena::day35_phase::snapshot(2,::arena::day35_phase::closedRejected);captureOwnerDepth(2);const bool ownerDepthDumpOk=dumpOwnerDepth(output);std::cout<<"OWNER_DEPTH_DUMP ok="<<ownerDepthDumpOk<<std::endl;const bool phaseDumpOk=::arena::day35_phase::dump(output);std::cout<<"PHASE_DUMP ok="<<phaseDumpOk<<std::endl;}peakFD=h.peakFD;peakRSS=h.peakRSS;if(!closed){std::cout<<"CLOSE_FAILURE graceful=0 closed=0 reason=physical_barrier_guard p99_ms=unavailable"<<std::endl;std::_Exit(3);}}
 const auto after=fdCount(),threadsAfter=taskCount();std::cout<<"RESULT ran="<<ran<<" missing="<<result.missing<<" durable_logical="<<result.logical<<" durable_physical="<<result.physical<<" expected_due=40000 closed="<<closed<<" fd_before="<<before<<" fd_after="<<after<<" threads_before="<<threadsBefore<<" threads_after="<<threadsAfter<<" fd_peak="<<peakFD<<" rss_peak_kb="<<peakRSS<<" hwm_kb="<<statusValue("VmHWM:")<<" pid="<<getpid()<<" p99_ms=unavailable"<<std::endl;
 return !ran||!closed||before!=after||threadsBefore!=threadsAfter?3:result.missing?2:0;
}