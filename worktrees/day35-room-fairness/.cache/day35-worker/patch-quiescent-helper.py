from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/room/worker/src/RoomWorker.cpp');s=p.read_text();start=s.index('            if (stopping.load())\n            {\n                std::size_t count;',s.index('    void pump() noexcept'));end=s.index('        }\n        catch (...)',start)
s=s[:start]+'''            finishQuiescentStop();
'''+s[end:]
start=s.index('    void pump() noexcept');end=s.index('    Server::Cancellation admit(',start)
block=s[start:end].replace('''            drainMailboxes();
        }
''','''            drainMailboxes();
            finishQuiescentStop();
        }
''',1);s=s[:start]+block+s[end:]
anchor=s.index('    /** @brief Serial cache transitions and fair immutable')
s=s[:anchor]+'''    /** @brief Completes idle shutdown without allocating another wakeup. CPU and control loans must already be physically complete. */
    void finishQuiescentStop() noexcept
    {
        if (!stopping.load()) return;
        std::size_t count;
        {std::lock_guard lock(mutex);count=activeJobs;}
        if (!count) journal->stop();
        if (!count&&!busy)
        {
            pool->shutdown();
            poolStopped.store(true);
        }
    }
'''+s[anchor:];p.write_text(s)