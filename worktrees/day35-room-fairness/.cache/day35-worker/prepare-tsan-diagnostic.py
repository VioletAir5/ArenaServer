from pathlib import Path
import time,subprocess,json,shlex,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');build=root/'build-tsan';out=root/'.cache/day35-worker'/('tsan-diagnostic-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text();s=s.replace('#include <unistd.h>','#include <unistd.h>\n#include <fstream>\n#include <iostream>\n#include <sys/prctl.h>')
point=s.index('TEST(RoomWorker, DestroyWithQueuedAndComputingJobsJoinsRealThreads)')
s=s[:point]+'''static void diagnosticThreads(const char* phase)
{
    ::prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY,0,0,0);
    std::cerr<<"[DIAG-TSAN] threads phase="<<phase<<" pid="<<::getpid()<<"\\n";
    for(const auto& entry:std::filesystem::directory_iterator("/proc/self/task"))
    {
        std::ifstream comm(entry.path()/"comm"),wchan(entry.path()/"wchan");
        std::string name,wait;std::getline(comm,name);std::getline(wchan,wait);
        std::cerr<<"[DIAG-TSAN] tid="<<entry.path().filename()<<" comm="<<name<<" wchan="<<wait<<"\\n";
    }
}
'''+s[point:]
start=s.index('TEST(RoomWorker, DestroyWithQueuedAndComputingJobsJoinsRealThreads)');end=s.index('TEST(',start+5);block=s[start:end]
block=block.replace('''    const auto threads = threadCount(), fds = descriptors();''','''    const auto threads = threadCount(), fds = descriptors();
    std::cerr<<"[DIAG-TSAN] baseline_count="<<threads<<"\\n";
    diagnosticThreads("baseline");''')
old='''        ASSERT_TRUE(h.until(
            [&]
            { return first && second && threadCount() == threads; },
            2s
        ));'''
new='''        const bool drained=h.until([&]{return first&&second&&threadCount()==threads;},2s);
        std::cerr<<"[DIAG-TSAN] destroy drained="<<drained<<" baseline="<<threads<<" actual="<<threadCount()<<" first="<<bool(first)<<" second="<<bool(second)<<" first_status="<<(first?int(first->status()):-1)<<" second_status="<<(second?int(second->status()):-1)<<"\\n";
        diagnosticThreads("after-destroy");
        if(!drained&&std::getenv("ARENA_DIAG_THREAD_HOLD"))
        {
            std::cerr<<"[DIAG-TSAN] HOLD pid="<<::getpid()<<" seconds=15\\n"<<std::flush;
            std::this_thread::sleep_for(15s);
        }
        ASSERT_TRUE(drained);'''
assert old in block,block
block=block.replace(old,new);s=s[:start]+block+s[end:]
start=s.rfind('TEST(',0,s.index('FailedReadyRingAllocationStillFinishesQuiescentShutdown'));block=s[start:]
old='''    ASSERT_TRUE(h.until(
        [&] { return h.worker->stats().activeJobs == 97; },
        250ms
    ));'''
new='''    const bool allAdmitted=h.until([&]{return h.worker->stats().activeJobs==97;},250ms);
    {const auto stats=h.worker->stats();std::size_t completed=0;for(const auto& r:replies)if(r)++completed;
    std::cerr<<"[DIAG-TSAN] setup admitted="<<allAdmitted<<" active="<<stats.activeJobs<<" computing="<<stats.computing<<" ops="<<stats.pendingOperations<<" bytes="<<stats.pendingBytes<<" dropped="<<stats.dropped<<" completed="<<completed<<" client_inflight="<<h.client->inflight()<<"\\n";
    for(std::size_t i=0;i<replies.size();++i)if(replies[i])std::cerr<<"[DIAG-TSAN] reply="<<i<<" status="<<int(replies[i]->status())<<"\\n";}
    ASSERT_TRUE(allAdmitted);'''
assert old in block,block
s=s[:start]+block.replace(old,new);source=out/'RoomWorkerDiagnostic.cpp';source.write_text(s)
flags=(build/'tests/room/CMakeFiles/arena_room_worker_tests.dir/flags.make').read_text();opts={}
for line in flags.splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);opts[k]=shlex.split(v)
cmd=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(source),'-o',str(out/'diagnostic.o')]
link=shlex.split((build/'tests/room/CMakeFiles/arena_room_worker_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_room_worker_tests.dir/RoomWorkerTest.cpp.o')]=str(out/'diagnostic.o');link[link.index('-o')+1]=str(out/'worker-diagnostic')
libs={str((build/'tests/room'/arg).resolve()):sha((build/'tests/room'/arg).resolve()) for arg in link if arg.endswith(('.a','.so')) and (build/'tests/room'/arg).is_file()};record={'scope':'unscored cache-only instrumented test TU diagnostic; all product code remains original TSAN libraries','base_source_test_sha':sha(p),'diagnostic_source_sha':sha(source),'libraries':libs,'commands':[]}
for label,args,cwd in [('compile',cmd,root),('link',link,build/'tests/room')]:
 with (out/(label+'.log')).open('w') as log:
  proc=subprocess.Popen(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT);print(json.dumps({'stage':label,'pid':proc.pid,'guard_seconds':120,'out':str(out)}),flush=True);rc=proc.wait(timeout=120)
 record['commands'].append({'args':args,'exit':rc});(out/'evidence.json').write_text(json.dumps(record,indent=2))
 if rc:print((out/(label+'.log')).read_text()[-7000:]);raise SystemExit(rc)
record['binary_sha']=sha(out/'worker-diagnostic');(out/'evidence.json').write_text(json.dumps(record,indent=2));print(json.dumps({'stage':'compiled_diagnostic_waiting_test_window','out':str(out)}),flush=True)