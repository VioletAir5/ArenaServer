from pathlib import Path
import difflib
root=Path.cwd();cache=root/'.cache/day35-fairness';original=(root/'shared/src/rpc/Client.cpp').read_text();s=original
observer=r'''
#include <fstream>
namespace {
struct Day35NativeSample { unsigned kind=0,method=0,status=0,sent=0; std::int64_t start=0,now=0,budget=0,wireDeadline=0,wall=0; };
constexpr unsigned Day35NativeMaximum=65536;
Day35NativeSample day35NativeSamples[Day35NativeMaximum];
std::atomic<unsigned> day35NativeCount{0};
unsigned day35NativeMethod(std::string_view name){
 if(name=="health.ready")return 0;if(name=="room.create")return 1;if(name=="room.activate")return 2;if(name=="room.execute")return 3;if(name=="room.stage")return 4;if(name=="room.freeze")return 5;if(name=="room.retire")return 6;return 7;
}
void day35NativeRecord(bool remote,unsigned method,arena::rpc::Status status,bool sent,std::chrono::steady_clock::time_point start,std::chrono::steady_clock::time_point deadline,std::uint64_t wire){
 auto index=day35NativeCount.fetch_add(1,std::memory_order_relaxed);if(index>=Day35NativeMaximum)return;
 auto now=std::chrono::steady_clock::now();auto wall=std::chrono::system_clock::now();
 day35NativeSamples[index]={unsigned(remote),method,unsigned(status),unsigned(sent),std::chrono::duration_cast<std::chrono::nanoseconds>(start.time_since_epoch()).count(),std::chrono::duration_cast<std::chrono::nanoseconds>(now.time_since_epoch()).count(),std::chrono::duration_cast<std::chrono::nanoseconds>(deadline-start).count(),static_cast<std::int64_t>(wire),std::chrono::duration_cast<std::chrono::nanoseconds>(wall.time_since_epoch()).count()};
}
}
extern "C" void day35_reset_native_samples(){day35NativeCount.store(0,std::memory_order_relaxed);}
extern "C" void day35_dump_native_samples(const char* filename){
 const char* names[]={"health.ready","room.create","room.activate","room.execute","room.stage","room.freeze","room.retire","other"};
 std::ofstream out(filename);out<<"boundary,method,status,sent,call_start_mono_ns,complete_mono_ns,original_mono_budget_ns,wire_deadline_unix_ms,observed_wall_ns\n";
 for(unsigned i=0;i<std::min(day35NativeCount.load(),Day35NativeMaximum);++i){const auto& v=day35NativeSamples[i];out<<(v.kind?"remote_response":"local_finish")<<','<<names[v.method]<<','<<arena::rpc::Status_Name(static_cast<arena::rpc::Status>(v.status))<<','<<v.sent<<','<<v.start<<','<<v.now<<','<<v.budget<<','<<v.wireDeadline<<','<<v.wall<<'\n';}
}
'''
needle='#include "security/SecureErase.h"\n';assert s.count(needle)==1;s=s.replace(needle,needle+observer)
needle='''        Clock::time_point deadline,
        Client::Completion completion
    )''';replace='''        Clock::time_point deadline,
        Client::Completion completion,
        Clock::time_point diagnosticAdmittedAt
    )''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''        const auto size = static_cast<std::uint32_t>(
            request.ByteSizeLong()
        );''';replace='''        diagnosticStart = diagnosticAdmittedAt;
        diagnosticMethod = day35NativeMethod(request.method());
        diagnosticWireDeadline = request.deadline_unix_ms();
        const auto size = static_cast<std::uint32_t>(
            request.ByteSizeLong()
        );''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''                        self->complete(std::move(response));''';replace='''                        day35NativeRecord(true, self->diagnosticMethod, response.status(), self->sent, self->diagnosticStart, self->deadline, self->diagnosticWireDeadline);
                        self->complete(std::move(response));''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''        response.set_retryable(retryable);
        complete(std::move(response));''';replace='''        response.set_retryable(retryable);
        day35NativeRecord(false, diagnosticMethod, status, sent, diagnosticStart, deadline, diagnosticWireDeadline);
        complete(std::move(response));''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''    bool sent{false}, finished{false};''';replace='''    bool sent{false}, finished{false};
    Clock::time_point diagnosticStart;
    unsigned diagnosticMethod{0};
    std::uint64_t diagnosticWireDeadline{0};''';assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''        deadline,
        std::move(completion)
    );''';replace='''        deadline,
        std::move(completion),
        now
    );''';assert s.count(needle)==1;s=s.replace(needle,replace)
(cache/'Client-clock-status.cpp').write_text(s);(cache/'Client-clock-status.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),s.splitlines(True),fromfile='base377/Client.cpp',tofile='cache-only/Client-clock-status.cpp')))
h=(cache/'native-status.cpp').read_text();h=h.replace('extern "C" void day35_reset_rpc_counters();','extern "C" void day35_reset_native_samples();\nextern "C" void day35_dump_native_samples(const char*);\nextern "C" void day35_reset_rpc_counters();')
h=h.replace('day35_reset_rpc_counters();h.warmup();','day35_reset_rpc_counters();day35_reset_native_samples();h.warmup();')
h=h.replace('day35_dump_rpc_counters((output/"rpc-status-before-stop.csv").c_str());','day35_dump_native_samples((output/"native-before-stop.csv").c_str());day35_dump_rpc_counters((output/"rpc-status-before-stop.csv").c_str());')
h=h.replace('day35_dump_rpc_counters((output/"rpc-status-after-stop.csv").c_str());','day35_dump_native_samples((output/"native-after-stop.csv").c_str());day35_dump_rpc_counters((output/"rpc-status-after-stop.csv").c_str());')
needle=' {Harness h(output);';replace=''' std::jthread offsetWatch([&](std::stop_token stop){std::ofstream out(output/"raw-clock.csv");out<<"mono_ns,wall_ns,offset_ns,offset_step_ns\n";std::int64_t previous=0;auto due=Mono::now();while(!stop.stop_requested()){auto mono=monoNanos();auto wall=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();auto offset=wall-mono;out<<mono<<','<<wall<<','<<offset<<','<<(previous?offset-previous:0)<<'\\n';previous=offset;due+=10ms;std::this_thread::sleep_until(due);}});
 {Harness h(output);'''
# Keep a literal C++ newline escape inside the generated string.
replace=replace.replace('offset_step_ns\n"','offset_step_ns\\n"')
assert h.count(needle)==1;h=h.replace(needle,replace)
h=h.replace(' const auto after=fdCount();',' offsetWatch.request_stop();offsetWatch.join();const auto after=fdCount();')
(cache/'native-clock-status.cpp').write_text(h)
r=(cache/'run-native-status.py').read_text().replace("'native-status-'+time.strftime","'native-clock-status-'+time.strftime").replace("source=cache/'native-status.cpp'","source=cache/'native-clock-status.cpp'").replace("'native-status.cpp').write_bytes","'native-clock-status.cpp').write_bytes")
needle="for label,cmd,cwd in [('compile-counter',counter_compile,root),('compile',compile,root),('link',link,build)]:"
replace="""native_source=cache/'Client-clock-status.cpp';native_object=out/'Client-clock-status.o';native_compile=compile[:-4]+['-c',str(native_source),'-o',str(native_object)]
link.insert(link.index('-o'),str(native_object))
evidence['instrumented_native_client']=dict(base_sha256=sha(root/'shared/src/rpc/Client.cpp'),instrumented_sha256=sha(native_source),patch_sha256=sha(cache/'Client-clock-status.patch'),observation_only=True)
(out/'Client-clock-status.cpp').write_bytes(native_source.read_bytes());(out/'Client-clock-status.patch').write_bytes((cache/'Client-clock-status.patch').read_bytes())
for label,cmd,cwd in [('compile-counter',counter_compile,root),('compile-native-observer',native_compile,root),('compile',compile,root),('link',link,build)]:"""
assert needle in r;r=r.replace(needle,replace);(cache/'run-native-clock-status.py').write_text(r)
print('prepared bounded native status samples and10ms raw-clock observer; no source product changes')