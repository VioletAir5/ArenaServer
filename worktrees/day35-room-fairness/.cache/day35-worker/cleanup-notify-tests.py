from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text().replace('#include <boost/asio/detail/thread_info_base.hpp>\n','');start=s.index('        const auto* needle =');end=s.index('        for (int i',start)
s=s[:start]+'''        const auto* needle = mode == 2 ? "prepareCompletion" : "ThreadPool6submit";
'''+s[end:]
start=s.index('                (mode == 1');end=s.index('            {',start)
s=s[:start]+'''                std::strstr(info.dli_sname, needle) != nullptr)
'''+s[end:];p.write_text(s)
p=root/'services/room/worker/include/room/RoomWorker.h';s=p.read_text().replace('''        /// Owner result polling could not be armed; physical loans
        /// stay visible.''','''        /// Unexpected completion before physical CPU readiness;
        /// physical loans stay visible.''');p.write_text(s)