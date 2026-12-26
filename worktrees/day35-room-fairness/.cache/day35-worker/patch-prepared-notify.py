from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/room/worker/src/RoomWorker.cpp');s=p.read_text()
s=s.replace('''        arena::rpc::Response response;
        std::atomic<bool> ready{false};''','''        explicit Computation(boost::asio::any_io_executor executor):wakeup(executor) {}
        arena::rpc::Response response;
        std::atomic<bool> ready{false};
        /// Registered before CPU admission; only that CPU cancels it after ready.
        boost::asio::steady_timer wakeup;''',1)
s=s.replace('''        , computeTimer(strand)\n''','')
s=s.replace('''        const auto request = parse<pb::ExecuteRequest>(*job);
        check(request.owner_epoch() && request.has_base());
        const auto& image''','''        check(journal->stats().accepting,arena::rpc::UNAVAILABLE);
        const auto request = parse<pb::ExecuteRequest>(*job);
        check(request.owner_epoch() && request.has_base());
        const auto& image''',1)
start=s.index('    /** @brief Polls independent result cells;')
end=s.index('    /** @brief Serial cache transitions and fair immutable',start)
s=s[:start]+'''    /** @brief Consumes one physically completed CPU loan on the owner. */
    void completeComputation(const std::shared_ptr<Job>& job) noexcept
    {
        if (!job->computation->ready.load(std::memory_order_acquire))
        {
            completionFailed.store(true);
            stopping.store(true);
            server->stop();
            drainMailboxes();
            return;
        }
        try
        {
            qualify(job);
            if (job->cancelled->load()) finish(job,arena::rpc::CANCELLED,false);
            else if (stopping.load()) finish(job,arena::rpc::UNAVAILABLE,false);
            else if (std::chrono::steady_clock::now()>=job->context.deadline)
                finish(job,arena::rpc::DEADLINE_EXCEEDED,false);
            else finish(job,std::move(job->computation->response),false);
        }
        catch (const Rejected& error) {finish(job,error.status,false);}
        catch (...) {finish(job,arena::rpc::INTERNAL,false);}
        const auto room=job->room;
        runningRooms.erase(room);
        std::erase(computations,job);
        {std::lock_guard lock(mutex);--computing;}
        try
        {
            const auto queued=mailboxes.find(room);
            if (queued!=mailboxes.end()&&!queued->second.empty()) readyRooms.push_back(room);
            else if(queued!=mailboxes.end()) mailboxes.erase(queued);
        }
        catch (...) {stopping.store(true);server->stop();drainMailboxes();}
        pump();
    }
    /** @brief All potentially allocating notification setup precedes CPU work. */
    void prepareCompletion(const std::shared_ptr<Job>& job)
    {
        auto cell=std::make_shared<Computation>(strand);
        cell->wakeup.expires_at(std::chrono::steady_clock::time_point::max());
        cell->wakeup.async_wait([self=shared_from_this(),job](auto)
        { self->completeComputation(job); });
        job->computation=std::move(cell);
    }
'''+s[end:]
start=s.index('                    job->computation = std::make_shared<')
end=s.index('                }\n                catch (const Rejected& error)',start)
s=s[:start]+'''                    // Copy metadata before registering a completion that owns a loan.
                    const auto identity=workerId;
                    runningRooms.insert(room);
                    // Reserved once for every CPU slot; this cannot allocate.
                    computations.push_back(job);
                    try {prepareCompletion(job);}
                    catch (...) {computations.pop_back();runningRooms.erase(room);throw;}
                    {std::lock_guard lock(mutex);++computing;}
                    // After registration every failure uses the same ready/cancel delivery.
                    try
                    {
                        pool->submit([job,identity]() mutable
                        {
                            auto cell=job->computation;
                            try {cell->response=compute(job,identity);}
                            catch(const Rejected& error){cell->response.set_status(error.status);}
                            catch(const std::bad_alloc&){cell->response.set_status(arena::rpc::OVERLOADED);}
                            catch(...){cell->response.set_status(arena::rpc::INTERNAL);}
                            // ThreadPool may retain its last callable while idle.
                            // Release the request before returning its byte credit.
                            job.reset();
                            cell->ready.store(true,std::memory_order_release);
                            boost::system::error_code ignored;
                            cell->wakeup.cancel(ignored);
                        });
                        std::lock_guard lock(mutex);
                        maxRoundOperations=std::max(maxRoundOperations,job->operations);
                    }
                    catch (...)
                    {
                        const auto cell=job->computation;
                        cell->response.set_status(arena::rpc::OVERLOADED);
                        cell->ready.store(true,std::memory_order_release);
                        boost::system::error_code ignored;
                        cell->wakeup.cancel(ignored);
                    }
'''+s[end:]
# Stop after real Worker loans drain. Journal callbacks retain State through return.
s=s.replace('''                if (!count && journal->stats().closed &&
                    server->stats().stopped)''','''                if (!count && !busy)''',1)
s=s.replace('''                    keepAlive.reset();\n''','')
s=s.replace('''            armComputePoll();\n''','')
s=s.replace('''                !initialized.load(std::memory_order_acquire))''','''                !initialized.load(std::memory_order_acquire) ||
                !journal->stats().accepting)''',1)
start=s.index('        keepAlive = shared_from_this();')
end=s.index('    Stats observe()',start)
s=s[:start]+'''        boost::asio::post(strand,[self=shared_from_this()]{self->releaseRecoveredImages();});
    }
'''+s[end:]
s=s.replace('''    boost::asio::steady_timer computeTimer;
    bool computeTimerPending{false};\n''','')
start=s.find('''    /// Owner releases this lease only after actual CPU, disk and RPC''')
if start!=-1:
 end=s.index('    std::shared_ptr<State> keepAlive;',start)+len('    std::shared_ptr<State> keepAlive;\n')
 s=s[:start]+s[end:]
p.write_text(s)