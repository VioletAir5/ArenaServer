from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker/patch-worker.py')
s=p.read_text();s=s.replace('''        keepAlive=shared_from_this();
        auto weak = weak_from_this();''','''        auto weak = weak_from_this();''')
s=s.replace("s=s.replace('''            s.activeJobs = activeJobs;'''", "s=s.replace('''        boost::asio::post(\\n            strand,\\n            [self = shared_from_this()]\\n            { self->releaseRecoveredImages(); }''','''        keepAlive=shared_from_this();\\n        boost::asio::post(\\n            strand,\\n            [self = shared_from_this()]\\n            { self->releaseRecoveredImages(); }''',1)\ns=s.replace('''            s.activeJobs = activeJobs;'''")
p.write_text(s)