#include <algorithm>
#include <atomic>
#include <chrono>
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
#include <sys/prctl.h>
#include <boost/asio/io_context.hpp>
#include "lobby/RoomCoordinator.h"
#include "room/RoomWorker.h"
extern "C" void day35_reset_native_samples();
extern "C" void day35_dump_native_samples(const char*);
extern "C" void day35_reset_rpc_counters();
extern "C" void day35_dump_rpc_counters(const char*);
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
struct Metrics{std::uint64_t logical=0,physical=0,missing=0;std::uint64_t min=UINT64_MAX,max=0;std::size_t advanced=0;};
struct Harness{
 boost::asio::io_context io;
 std::filesystem::path output;
 std::unique_ptr<service::room::RoomWorker> a,b;
 std::unique_ptr<Authority> authority;
 std::unique_ptr<RoomCoordinator> coordinator;
 std::ofstream samples;
 std::size_t peakFD=0,peakRSS=0;
 bool physicallyClosed=false;
 explicit Harness(std::filesystem::path p):output(std::move(p)),samples(output/"resources.csv"){
 samples<<"phase,mono_ns,fd,rss_kb,hwm_kb,authority_pending,authority_room_pending,write_inflight,coord_jobs,coord_rpc,coord_wal,worker_a_jobs,worker_b_jobs,worker_a_peers,worker_b_peers,worker_a_active,worker_b_active\n";
 }
 void sample(const char* phase){
 auto fd=fdCount(),rss=statusValue("VmRSS:");peakFD=std::max(peakFD,fd);peakRSS=std::max(peakRSS,rss);
 const auto au=authority?authority->stats():Authority::Stats{};
 const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};
 const auto wa=a?a->stats():service::room::RoomWorker::Stats{},wb=b?b->stats():service::room::RoomWorker::Stats{};
 samples<<phase<<','<<monoNanos()<<','<<fd<<','<<rss<<','<<statusValue("VmHWM:")<<','<<au.pending<<','<<au.roomPending<<','<<au.writeInFlight<<','<<co.inflight<<','<<co.rpcInflight<<','<<co.walInflight<<','<<wa.activeJobs<<','<<wb.activeJobs<<','<<wa.rpcPeers<<','<<wb.rpcPeers<<','<<wa.activeRoutes<<','<<wb.activeRoutes<<'\n';samples.flush();
 }
 template<class P> bool until(P predicate,std::chrono::milliseconds budget=10s){auto end=Mono::now()+budget;while(!predicate()&&Mono::now()<end){io.restart();io.run_for(5ms);}return predicate();}
 void open(){
 auto worker=[&](std::string node){service::room::RoomWorker::Config c;c.nodeId=node;c.token=std::string(48,'R');c.directory=output/"state"/node;c.maxRooms=1024;return std::make_unique<service::room::RoomWorker>(io.get_executor(),std::move(c));};
 a=worker("room-a");b=worker("room-b");
 Authority::Config c;std::ifstream boot("/proc/sys/kernel/random/boot_id");std::getline(boot,c.bootId);c.journal.directory=output/"state"/"lobby";c.autoTicks=false;c.rooms.maxRooms=1024;c.registry.maxRooms=1024;c.registry.maxPlayers=1024;c.directoryLimits.maxRooms=1024;c.now=Authority::Clock::now;c.wallNow=wallNow;
 authority=std::make_unique<Authority>(io.get_executor(),std::move(c));
 if(!until([&]{return authority->stats().ready;}))throw std::runtime_error("authority startup failed");
 RoomCoordinator::Config co;co.client.token=std::string(48,'R');co.client.nodes={{"room-a",{boost::asio::ip::address_v4::loopback(),a->port()}},{"room-b",{boost::asio::ip::address_v4::loopback(),b->port()}}};co.maxInflight=16;co.now=Authority::Clock::now;co.wallNow=wallNow;
 coordinator=std::make_unique<RoomCoordinator>(io.get_executor(),*authority,std::move(co));
 if(!until([&]{return coordinator->stats().ready&&coordinator->stats().healthyWorkers==2;}))throw std::runtime_error("actual worker probes failed");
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
 bool drained(){const auto au=authority->stats();const auto co=coordinator->stats();return !au.pending&&!au.writeInFlight&&!co.inflight&&!co.rpcInflight&&!co.walInflight&&!a->stats().activeJobs&&!b->stats().activeJobs&&!a->stats().journalPending&&!b->stats().journalPending;}
 void warmup(){
 auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;auto report=Mono::now()+1s;std::size_t requests=0;
 while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();if(now>=report){debugState();sample("profile_warmup");report=now+1s;}if(now>=due){authority->requestTick();coordinator->wake();++requests;due+=50ms;}io.restart();io.run_for(5ms);}
 if(!allStarted()){debugState();throw std::runtime_error("real initial cutoffs did not warm all1000 rooms");}
 if(!until([&]{return drained();},30s))throw std::runtime_error("warmup physical work did not drain");
 auto stableUntil=Mono::now()+100ms;while(Mono::now()<stableUntil){io.restart();io.run_for(5ms);if(!drained())stableUntil=Mono::now()+100ms;}sample("warmup_done");std::cout<<"WARMUP requests="<<requests<<" revision="<<authority->snapshot()->revision<<std::endl;
 }
 void debugState(){
 auto au=authority->stats();auto co=coordinator->stats();auto view=authority->snapshot();std::size_t inbox=0,cutoffs=0,started=0;for(const auto& [identity,image]:view->roomImages){(void)identity;started+=image->actor.tick>0;}std::uint64_t admitted=0;for(auto identity:view->directory->ids()){auto* r=view->directory->find(identity);inbox+=r->inbox.size();admitted+=r->admittedTick;for(const auto& input:r->inbox)cutoffs+=input.operation.kind==RoomIngressKind::Tick;}
 auto wa=a->stats(),wb=b->stats();std::cout<<"[DEBUG-day35-profile] first_tick_rooms="<<started<<" healthy_workers="<<co.healthyWorkers<<" coord_pending="<<co.inflight<<" coord_rpc="<<co.rpcInflight<<" coord_wal="<<co.walInflight<<" worker_a_peers="<<wa.rpcPeers<<" worker_b_peers="<<wb.rpcPeers<<" worker_a_rpc_active="<<wa.rpcActive<<" worker_b_rpc_active="<<wb.rpcActive<<" worker_a_jobs="<<wa.activeJobs<<" worker_b_jobs="<<wb.activeJobs<<" worker_a_routes="<<wa.activeRoutes<<" worker_b_routes="<<wb.activeRoutes<<" ACTUAL_STATE revision="<<view->revision<<" authority_ready="<<au.ready<<" authority_failed="<<au.failed<<" committed="<<au.committed<<" rejected="<<au.rejected<<" pending="<<au.pending<<" journal_committed="<<au.journal.committed<<" journal_conflicts="<<au.journal.conflicts<<" journal_poisoned="<<au.journal.poisoned<<" coord_applied="<<co.applied<<" coord_rejected="<<co.rejected<<" coord_created="<<co.created<<" inbox="<<inbox<<" cutoff_items="<<cutoffs<<" admitted_ticks="<<admitted<<std::endl;
 }
 Metrics measure(){
 const auto before=authority->snapshot();const auto anchor=Mono::now()+50ms;constexpr std::size_t Ticks=40;
 std::promise<std::shared_ptr<const Authority::Snapshot>> captured;auto future=captured.get_future();std::atomic<std::int64_t> capturedAt{0};std::atomic<std::size_t> signals{0};std::ofstream dueLog(output/"due-signals.csv");dueLog<<"ordinal,absolute_due_ns,actual_request_ns\n";
 std::jthread driver([&]{for(std::size_t n=1;n<=Ticks;++n){auto due=anchor+n*50ms;std::this_thread::sleep_until(due);auto actual=monoNanos();authority->requestTick();coordinator->wake();signals.fetch_add(1);dueLog<<n<<','<<std::chrono::duration_cast<std::chrono::nanoseconds>(due.time_since_epoch()).count()<<','<<actual<<'\n';}std::this_thread::sleep_until(anchor+Ticks*50ms+10ms);capturedAt.store(monoNanos());captured.set_value(authority->snapshot());});
 auto guard=Mono::now()+15s;while(future.wait_for(0ms)!=std::future_status::ready&&Mono::now()<guard){io.restart();io.run_for(5ms);sample("measurement");}
 if(future.wait_for(0ms)!=std::future_status::ready)throw std::runtime_error("absolute due observer guard exceeded");
 const auto after=future.get();driver.join();
 std::ofstream rows(output/"rooms.csv");rows<<"room,incarnation,base_logical,end_logical,base_physical,end_physical,expected,durable_logical,durable_physical,unacknowledged_due,inbox\n";
 Metrics m;for(std::size_t i=0;i<Rooms;++i){auto identity=id(i);const auto* old=before->directory->find(identity);const auto* next=after->directory->find(identity);if(!old||!next||next->image.logicalTick<old->image.logicalTick||next->image.tick<old->image.tick)throw std::runtime_error("canonical route missing or rolled back");auto logical=next->image.logicalTick-old->image.logicalTick,physical=next->image.tick-old->image.tick;auto missing=Ticks>logical?Ticks-logical:0;m.logical+=logical;m.physical+=physical;m.missing+=missing;m.min=std::min(m.min,logical);m.max=std::max(m.max,logical);m.advanced+=logical>0;rows<<identity.room<<','<<identity.incarnation<<','<<old->image.logicalTick<<','<<next->image.logicalTick<<','<<old->image.tick<<','<<next->image.tick<<','<<Ticks<<','<<logical<<','<<physical<<','<<missing<<','<<next->inbox.size()<<'\n';}
 auto expectedEnd=std::chrono::duration_cast<std::chrono::nanoseconds>((anchor+Ticks*50ms+10ms).time_since_epoch()).count();
 std::cout<<"MEASUREMENT expected_due="<<Rooms*Ticks<<" actual_signals="<<signals.load()<<" durable_logical="<<m.logical<<" durable_physical="<<m.physical<<" missing="<<m.missing<<" advanced_rooms="<<m.advanced<<" min="<<m.min<<" max="<<m.max<<" snapshot_revision="<<after->revision<<" observer_lateness_ns="<<(capturedAt.load()-expectedEnd)<<" p99_ms=unavailable"<<std::endl;
 debugState();return m;
 }
 bool close(){
 if(physicallyClosed)return true;
 if(coordinator){coordinator->stop();if(!until([&]{return coordinator->stats().stopped;},30s))return false;coordinator.reset();}
 if(authority)authority->stop();if(a)a->stop();if(b)b->stop();
 if(!until([&]{return (!authority||authority->stats().stopped)&&(!a||a->stats().stopped)&&(!b||b->stats().stopped);},30s))return false;
 sample("physical_closed");authority.reset();a.reset();b.reset();io.restart();io.poll();physicallyClosed=true;return true;
 }
 ~Harness(){if(!physicallyClosed)close();}
};
int main(int argc,char** argv){
 if(argc!=2)return 64;std::cout<<"[DEBUG-day35-profile] ptracer_result="<<::prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY)<<std::endl;std::filesystem::path output=argv[1];std::filesystem::create_directories(output);const auto before=fdCount();Metrics result;bool ran=false,closed=false;std::size_t peakFD=0,peakRSS=0;std::string error;
 std::cout<<"PROCESS pid="<<getpid()<<" fd_before="<<before<<" owner_now_ns="<<ownerNanos()<<" mono_now_ns="<<monoNanos()<<std::endl;
 std::jthread offsetWatch([&](std::stop_token stop){std::ofstream out(output/"raw-clock.csv");out<<"mono_ns,wall_ns,offset_ns,offset_step_ns\n";std::int64_t previous=0;auto due=Mono::now();while(!stop.stop_requested()){auto mono=monoNanos();auto wall=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();auto offset=wall-mono;out<<mono<<','<<wall<<','<<offset<<','<<(previous?offset-previous:0)<<'\n';previous=offset;due+=10ms;std::this_thread::sleep_until(due);}});
 {Harness h(output);try{h.open();h.bootstrap();day35_reset_rpc_counters();day35_reset_native_samples();h.warmup();h.debugState();ran=false;}catch(const std::exception& ex){error=ex.what();std::cout<<"DIAGNOSTIC_ERROR "<<error<<std::endl;}day35_dump_native_samples((output/"native-before-stop.csv").c_str());day35_dump_rpc_counters((output/"rpc-status-before-stop.csv").c_str());closed=h.close();day35_dump_native_samples((output/"native-after-stop.csv").c_str());day35_dump_rpc_counters((output/"rpc-status-after-stop.csv").c_str());peakFD=h.peakFD;peakRSS=h.peakRSS;}
 offsetWatch.request_stop();offsetWatch.join();const auto after=fdCount();std::cout<<"RESULT ran="<<ran<<" missing="<<result.missing<<" durable_logical="<<result.logical<<" durable_physical="<<result.physical<<" expected_due=40000 closed="<<closed<<" fd_before="<<before<<" fd_after="<<after<<" fd_peak="<<peakFD<<" rss_peak_kb="<<peakRSS<<" hwm_kb="<<statusValue("VmHWM:")<<" pid="<<getpid()<<" p99_ms=unavailable"<<std::endl;
 return !ran||!closed||before!=after?3:result.missing?2:0;
}