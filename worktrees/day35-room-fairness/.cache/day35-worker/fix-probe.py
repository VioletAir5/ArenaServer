from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/tests/room/RoomWorkerTest.cpp');s=p.read_text();s=s.replace('''    const auto mode=failScheduling.load();
    if(mode)''','''    static thread_local bool probing=false;
    const auto mode=failScheduling.load();
    if(mode&&!probing)''',1);s=s.replace('''        void* frames[32];const auto n=::backtrace(frames,32);''','''        probing=true;
        void* frames[32];const auto n=::backtrace(frames,32);
        probing=false;''',1);s=s.replace('''if(failScheduling.exchange(0)) {++failedScheduling;throw std::bad_alloc{};}''','''if(failScheduling.exchange(0)) {++failedScheduling; const char msg[]="[DEBUG-day35-notify] targeted allocation rejected\\n";::write(2,msg,sizeof(msg)-1);throw std::bad_alloc{};}''',1);p.write_text(s)