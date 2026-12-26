from pathlib import Path
import subprocess,json,os,time,hashlib
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker');out=base/('thread-runtime-probe-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();source=out/'thread-probe.cpp';source.write_text(r'''
#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <pthread.h>
#include <string>
#include <thread>
#include <unistd.h>
void tasks(const char* phase)
{
    std::cout<<"{\"phase\":\""<<phase<<"\",\"pid\":"<<::getpid()<<",\"tasks\":[";
    bool first=true;
    for(const auto& entry:std::filesystem::directory_iterator("/proc/self/task"))
    {
        std::ifstream comm(entry.path()/"comm"),wchan(entry.path()/"wchan");
        std::string name="<gone>",wait="<gone>";std::getline(comm,name);std::getline(wchan,wait);
        if(!first)std::cout<<",";first=false;
        std::cout<<"{\"tid\":"<<entry.path().filename().string()<<",\"comm\":\""<<name<<"\",\"wchan\":\""<<wait<<"\"}";
    }
    std::cout<<"]}\n"<<std::flush;
}
int main()
{
    pthread_setname_np(pthread_self(),"micro-main");
    tasks("before");
    std::atomic<bool> entered{false},release{false};
    std::thread worker([&]{pthread_setname_np(pthread_self(),"micro-child");entered.store(true);entered.notify_all();release.wait(false);});
    entered.wait(false);tasks("during");release.store(true);release.notify_all();worker.join();
    tasks("after-join");std::this_thread::sleep_for(std::chrono::milliseconds(100));tasks("after-join-100ms");
}
''');report={'scope':'one empty std::thread and join; no Arena code/library linkage','source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'cases':[]}
for kind,flags in [('normal',[]),('asan',['-fsanitize=address,undefined']),('tsan',['-fsanitize=thread'])]:
 binary=out/('thread-probe-'+kind);cmd=['/usr/bin/g++-15','-std=gnu++23','-g','-Wall','-Wextra','-Wpedantic','-fno-omit-frame-pointer','-pthread','-no-pie']+flags+[str(source),'-o',str(binary)]
 with (out/(kind+'-compile.log')).open('w') as log:
  proc=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT);print(json.dumps({'stage':'compile','kind':kind,'pid':proc.pid,'out':str(out),'guard':60}),flush=True);rc=proc.wait(timeout=60)
 row={'kind':kind,'compile':cmd,'compile_exit':rc}
 if rc:report['cases'].append(row);continue
 env=os.environ.copy()
 for name in ['ASAN_OPTIONS','UBSAN_OPTIONS','TSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']:env.pop(name,None)
 if kind=='asan':env['ASAN_OPTIONS']='detect_leaks=1:halt_on_error=1';env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
 if kind=='tsan':env['TSAN_OPTIONS']='halt_on_error=1'
 run=subprocess.run([str(binary)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=15)
 (out/(kind+'.stdout.jsonl')).write_text(run.stdout);(out/(kind+'.stderr.log')).write_text(run.stderr)
 row.update(exit=run.returncode,stdout=run.stdout,stderr=run.stderr,environment={k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','TSAN_OPTIONS']})
 report['cases'].append(row);print(json.dumps(row),flush=True)
(out/'evidence.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'stage':'terminal','out':str(out)}),flush=True)