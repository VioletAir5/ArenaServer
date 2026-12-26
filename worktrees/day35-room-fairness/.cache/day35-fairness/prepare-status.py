from pathlib import Path
import difflib,hashlib,json
root=Path.cwd();cache=root/'.cache/day35-fairness';original=(root/'services/lobby/src/RoomCoordinator.cpp').read_text();s=original
observers=r'''
#include <fstream>
#include <type_traits>
namespace {
std::atomic<std::uint64_t> day35RpcCounts[2][6][13]{};
std::atomic<std::uint64_t> day35CentralCounts[2][13]{};
template<class T> constexpr unsigned day35ReplyKind(){
 if constexpr(std::is_same_v<T,arena::room::CreateReply>)return 0;
 if constexpr(std::is_same_v<T,arena::room::CacheReceipt>)return 1;
 if constexpr(std::is_same_v<T,arena::room::ExecuteReply>)return 2;
 if constexpr(std::is_same_v<T,arena::room::HealthReply>)return 3;
 if constexpr(std::is_same_v<T,arena::room::StageReceipt>)return 4;
 return 5;
}
template<class T> void day35RecordRpc(bool immediate,arena::rpc::Status status){
 if(static_cast<unsigned>(status)<13)day35RpcCounts[immediate][day35ReplyKind<T>()][status].fetch_add(1,std::memory_order_relaxed);
}
void day35RecordCentral(bool ok,arena::rpc::Status status){
 if(static_cast<unsigned>(status)<13)day35CentralCounts[ok][status].fetch_add(1,std::memory_order_relaxed);
}
}
extern "C" void day35_reset_rpc_counters(){
 for(auto& phase:day35RpcCounts)for(auto& reply:phase)for(auto& status:reply)status.store(0,std::memory_order_relaxed);
 for(auto& ok:day35CentralCounts)for(auto& status:ok)status.store(0,std::memory_order_relaxed);
}
extern "C" void day35_dump_rpc_counters(const char* filename){
 const char* names[]={"CreateReply","CacheReceipt","ExecuteReply","HealthReply","StageReceipt","Other"};
 std::ofstream out(filename);out<<"boundary,reply_kind,status,count,central_ok\n";
 for(unsigned phase=0;phase<2;++phase)for(unsigned kind=0;kind<6;++kind)for(unsigned status=0;status<13;++status){auto n=day35RpcCounts[phase][kind][status].load(std::memory_order_relaxed);if(n)out<<(phase?"immediate_admission":"typed_callback")<<','<<names[kind]<<','<<arena::rpc::Status_Name(static_cast<arena::rpc::Status>(status))<<','<<n<<",\n";}
 for(unsigned ok=0;ok<2;++ok)for(unsigned status=0;status<13;++status){auto n=day35CentralCounts[ok][status].load(std::memory_order_relaxed);if(n)out<<"authority_action,All,"<<arena::rpc::Status_Name(static_cast<arena::rpc::Status>(status))<<','<<n<<','<<ok<<'\n';}
}
'''
needle='#include "room/RoomWire.h"\n';assert s.count(needle)==1;s=s.replace(needle,needle+observers)
needle='''                            RoomClient::Result<Reply> result
                        ) mutable
        {
            boost::asio::post('''
replace='''                            RoomClient::Result<Reply> result
                        ) mutable
        {
            day35RecordRpc<Reply>(false, result ? arena::rpc::OK : result.error());
            boost::asio::post('''
assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''        if (!admitted)
        {
            --transports;''';replace='''        if (!admitted)
        {
            day35RecordRpc<Reply>(true, admitted.error());
            --transports;''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''            JobScope scope(*self, token);
            completion(ok, status);''';replace='''            JobScope scope(*self, token);
            day35RecordCentral(ok, status);
            completion(ok, status);''';assert s.count(needle)==1;s=s.replace(needle,replace)
(cache/'RoomCoordinator-status.cpp').write_text(s);(cache/'RoomCoordinator-status.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),s.splitlines(True),fromfile='base377/RoomCoordinator.cpp',tofile='cache-only/RoomCoordinator-status.cpp')))
profile=(cache/'native-profile.cpp').read_text();profile=profile.replace('using namespace std::chrono_literals;', 'extern "C" void day35_reset_rpc_counters();\nextern "C" void day35_dump_rpc_counters(const char*);\nusing namespace std::chrono_literals;')
profile=profile.replace('h.open();h.bootstrap();h.warmup();', 'h.open();h.bootstrap();day35_reset_rpc_counters();h.warmup();')
profile=profile.replace('closed=h.close();peakFD=', 'day35_dump_rpc_counters((output/"rpc-status-before-stop.csv").c_str());closed=h.close();day35_dump_rpc_counters((output/"rpc-status-after-stop.csv").c_str());peakFD=')
(cache/'native-status.cpp').write_text(profile)
runner=(cache/'run-native-baseline.py').read_text().replace("'native-baseline-'+time.strftime", "'native-status-'+time.strftime").replace("source=cache/'native-baseline.cpp'", "source=cache/'native-status.cpp'").replace("'native-baseline.cpp').write_bytes", "'native-status.cpp').write_bytes")
needle="for label,cmd,cwd in [('compile',compile,root),('link',link,build)]:"
replace="""counter_source=cache/'RoomCoordinator-status.cpp';counter_object=out/'RoomCoordinator-status.o';counter_compile=compile[:-4]+['-c',str(counter_source),'-o',str(counter_object)]
link.insert(link.index('-o'),str(counter_object))
evidence['instrumented_coordinator']=dict(base_source_sha256=sha(root/'services/lobby/src/RoomCoordinator.cpp'),instrumented_sha256=sha(counter_source),patch_sha256=sha(cache/'RoomCoordinator-status.patch'),observation_only=True,artifact='RoomCoordinator-status.cpp')
(out/'RoomCoordinator-status.cpp').write_bytes(counter_source.read_bytes());(out/'RoomCoordinator-status.patch').write_bytes((cache/'RoomCoordinator-status.patch').read_bytes())
for label,cmd,cwd in [('compile-counter',counter_compile,root),('compile',compile,root),('link',link,build)]:"""
assert needle in runner;runner=runner.replace(needle,replace)
runner=runner.replace("evidence['configuration']=dict(","evidence['diagnostic_only']=True;evidence['configuration']=dict(")
runner=runner.replace("'ACTUAL_STATE '","'ACTUAL_STATE ','[DEBUG-day35-profile] '")
runner=runner.replace("raise SystemExit(0 if evidence['expected_structural_red_observed'] else 1)","raise SystemExit(0 if result.get('closed')==1 and evidence['native_pid_gone'] else 1)")
(cache/'run-native-status.py').write_text(runner)
print('prepared cache-only observational TU, patch, status helper and runner; no product/test edits')