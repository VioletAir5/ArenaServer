from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/room/worker/src/RoomWorker.cpp');s=p.read_text()
anchor=s.index('    /** @brief Polls independent result cells;')
s=s[:anchor]+'''    /** @brief Shutdown drains FIFO storage directly, even if a failed allocation lost its runnable-ring entry. CPU loans remain separate. */
    void drainMailboxes() noexcept
    {
        for (auto& [room,mailbox] : mailboxes)
        {
            (void)room;
            while (!mailbox.empty())
            {
                auto job=std::move(mailbox.front());mailbox.pop_front();
                finish(job,arena::rpc::UNAVAILABLE,false);
            }
        }
        mailboxes.clear();readyRooms.clear();
    }
'''+s[anchor:]
s=s.replace('''        pumpControl();
        try''','''        pumpControl();
        if (stopping.load()) drainMailboxes();
        try''',1)
s=s.replace('''        server->stop();
        armComputePoll();''','''        server->stop();
        drainMailboxes();
        armComputePoll();''')
s=s.replace('''            server->stop();
            armComputePoll();''','''            server->stop();
            drainMailboxes();
            armComputePoll();''')
s=s.replace('''            computeTimerPending = false;
            stopping.store(true);
            server->stop();''','''            computeTimerPending = false;
            completionFailed.store(true);
            stopping.store(true);
            server->stop();
            drainMailboxes();''',1)
s=s.replace('''        keepAlive = shared_from_this();
        boost::asio::post(''','''        boost::asio::post(''',1)
s=s.replace('''            { self->releaseRecoveredImages(); }
        );
    }
    Stats observe''','''            { self->releaseRecoveredImages(); }
        );
        keepAlive = shared_from_this();
    }
    Stats observe''',1)
s=s.replace('''        s.stopping = stopping.load();''','''        s.stopping = stopping.load();
        s.completionFailed=completionFailed.load();''',1)
s=s.replace('''    std::atomic<bool> poolStopped{false};''','''    std::atomic<bool> poolStopped{false},completionFailed{false};''',1)
s=s.replace('''                    computations.push_back(job);''','''                    // Reserved once for all CPU slots; insertion cannot allocate.
                    computations.push_back(job);''',1)
p.write_text(s)
p=p.parent.parent/'include/room/RoomWorker.h';s=p.read_text();s=s.replace('''        bool stopping{false};''','''        bool stopping{false};
        /// Owner result polling could not be armed; physical loans stay visible.
        bool completionFailed{false};''',1);p.write_text(s)