from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker/patch-worker.py');s=p.read_text()
s=s.replace('''                    computations.push_back(job);
                    runningRooms.insert(room);''','''                    runningRooms.insert(room);
                    computations.push_back(job);''')
s=s.replace('''                            mailbox.push_back(job);
                            if (ready) self->readyRooms.push_back(job->room);''','''                            if (ready) self->readyRooms.push_back(job->room);
                            try {mailbox.push_back(job);}
                            catch (...) {if (ready) self->readyRooms.pop_back();throw;}''')
s=s.replace('''        pool->start();''','''        computations.reserve(config.computeThreads);
        pool->start();''')
p.write_text(s)