from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
h=root/'services/room/worker/include/room/RoomWorker.h'
s=h.read_text();s=s.replace('std::size_t maxInflight{32};','''std::size_t maxInflight{32};
        /// Physical execute loans retained per room, below the global bound.
        std::size_t maxRoomJobs{4};
        /// Encoded execute request bytes retained globally and per room.
        std::size_t maxPendingBytes{4 * 1024 * 1024};
        std::size_t maxRoomPendingBytes{256 * 1024};
        /// Actual ordered operations admitted globally and per room.
        std::size_t maxPendingOperations{8192};
        std::size_t maxRoomPendingOperations{1028};
        /// One visit dispatches one complete cutoff within this operation budget.
        std::size_t messageBudget{257};
        /// Independent CPU slots; mutable cache state stays on the owner.
        std::size_t computeThreads{4};''')
s=s.replace('std::size_t activeJobs{0};','''std::size_t activeJobs{0};
        /// Execute loans include queued work, CPU work and owner delivery.
        std::size_t pendingOperations{0}, pendingBytes{0}, computing{0};
        /// Maximum actual operation count dispatched in one room visit.
        std::size_t maxRoundOperations{0};
        /// Explicit count/byte/budget admission rejections.
        std::uint64_t dropped{0};''')
h.write_text(s)
p=root/'services/room/worker/src/RoomWorker.cpp';s=p.read_text()
s=s.replace('#include <boost/asio/strand.hpp>','#include <boost/asio/strand.hpp>\n#include <boost/asio/steady_timer.hpp>\n#include "concurrent/ThreadPool.h"')
s=s.replace('    struct Job\n','''    using RoomKey = std::pair<std::uint64_t,std::uint64_t>;
    struct Computation
    {
        arena::rpc::Response response;
        std::atomic<bool> ready{false};
    };
    struct Credit
    {
        std::size_t jobs{0}, bytes{0}, operations{0};
    };
    struct Job
''')
s=s.replace('        bool finished{false};','''        bool finished{false};
        RoomKey room{};
        std::size_t bytes{0}, operations{0};
        std::shared_ptr<Computation> computation;
''',1)
s=s.replace(', strand(boost::asio::make_strand(executor))',', strand(boost::asio::make_strand(executor))\n        , computeTimer(strand)')
s=s.replace('config.maxCacheBytes > 16 * 1024 * 1024)','''config.maxCacheBytes > 16 * 1024 * 1024 ||
            !config.maxRoomJobs || !config.maxPendingBytes ||
            !config.maxRoomPendingBytes || !config.maxPendingOperations ||
            !config.maxRoomPendingOperations || !config.messageBudget ||
            config.messageBudget > 257 || config.computeThreads < 2 ||
            config.computeThreads > 32)''',1)
s=s.replace('            --activeJobs;','''            --activeJobs;
            if (job->operations)
            {
                pendingBytes -= job->bytes;
                pendingOperations -= job->operations;
                auto found = credits.find(job->room);
                if (found != credits.end())
                {
                    --found->second.jobs;
                    found->second.bytes -= job->bytes;
                    found->second.operations -= job->operations;
                    if (!found->second.jobs) credits.erase(found);
                }
            }''',1)
s=s.replace('    response(const Job& job, const Message& message) const','    response(const Job& job, const Message& message)')
s=s.replace('    arena::rpc::Response\n    response(', '    static arena::rpc::Response\n    response(')
start=s.index('    void execute(const std::shared_ptr<Job>& job)')
end=s.index('    void hint(',start)
block=s[start:end]
route_start=block.index('        const auto route = record(')
route_end=block.index('        check(\n            base.logicalCutoff',route_start)
route_checks=block[route_start:route_end]
block=block[:route_start]+block[route_end:]
block=block.replace('    void execute(const std::shared_ptr<Job>& job)','    static arena::rpc::Response compute(const std::shared_ptr<Job>& job, const std::string& workerId)')
block=block.replace('        const auto request = parse<pb::ExecuteRequest>(*job);','''        pb::ExecuteRequest request;
        check(bool(wire::parseMessage(job->request.payload(),request)));
        check(request.version()==1 && request.worker_id()==workerId,
              request.version()==1 ? arena::rpc::CONFLICT : arena::rpc::INCOMPATIBLE_VERSION);''')
block=block.replace('        finish(job, response(*job, reply));','        return response(*job, reply);')
validation='''    void qualify(const std::shared_ptr<Job>& job)
    {
        const auto request = parse<pb::ExecuteRequest>(*job);
        check(request.owner_epoch() && request.has_base());
        const auto& image=request.base();
        const auto route=record(false,image.room_id(),image.incarnation());
        check(route && route->active() && route->has_image() &&
            route->worker_id()==workerId &&
            route->owner_epoch()==request.owner_epoch() &&
            route->incarnation()==image.incarnation() &&
            route->cursor()<=image.cursor() &&
            route->logical_tick()<=image.logical_tick() &&
            route->image().physical_tick()<=image.physical_tick(),arena::rpc::CONFLICT);
    }
'''
s=s[:start]+validation+block+s[end:]
s=s.replace('                else if (method == "room.execute")\n                    execute(job);\n','')
# The control pump never touches immutable CPU work or clears its room token.
s=s.replace('    void pump() noexcept\n','    void pumpControl() noexcept\n',1)
anchor=s.index('    Server::Cancellation admit(')
s=s[:anchor]+'''    /** @brief Polls independent result cells; CPU tasks never retain State. */
    void pollComputations() noexcept
    {
        for (auto it=computations.begin();it!=computations.end();)
        {
            const auto job=*it;
            if (!job->computation->ready.load(std::memory_order_acquire)) {++it;continue;}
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
            it=computations.erase(it);
            {std::lock_guard lock(mutex);--computing;}
            const auto queued=mailboxes.find(room);
            if (queued!=mailboxes.end()&&!queued->second.empty()) readyRooms.push_back(room);
            else if (queued!=mailboxes.end()) mailboxes.erase(queued);
        }
        pump();
    }
    void armComputePoll() noexcept
    {
        if (computeTimerPending) return;
        if (computations.empty()&&!stopping.load()) return;
        try
        {
            computeTimerPending=true;
            computeTimer.expires_after(std::chrono::milliseconds(1));
            computeTimer.async_wait([self=shared_from_this()](auto error)
            {
                self->computeTimerPending=false;
                if (!error) self->pollComputations();
            });
        }
        catch (...) {computeTimerPending=false;stopping.store(true);server->stop();}
    }
    /** @brief Serial cache transitions and fair immutable computation use separate loans. */
    void pump() noexcept
    {
        pumpControl();
        try
        {
            while (computations.size()<config.computeThreads&&!readyRooms.empty())
            {
                const auto room=readyRooms.front();readyRooms.pop_front();
                auto found=mailboxes.find(room);
                if (found==mailboxes.end()||found->second.empty()||runningRooms.contains(room)) continue;
                auto job=found->second.front();found->second.pop_front();
                try
                {
                    if (job->cancelled->load()) throw Rejected{arena::rpc::CANCELLED};
                    if (stopping.load()||!intent()) throw Rejected{arena::rpc::UNAVAILABLE};
                    if (std::chrono::steady_clock::now()>=job->context.deadline)
                        throw Rejected{arena::rpc::DEADLINE_EXCEEDED};
                    qualify(job);
                    job->computation=std::make_shared<Computation>();
                    runningRooms.insert(room);
                    computations.push_back(job);
                    const auto identity=workerId;
                    try
                    {
                        pool->submit([job,identity]
                        {
                            try {job->computation->response=compute(job,identity);}
                            catch (const Rejected& error) {job->computation->response.set_status(error.status);}
                            catch (const std::bad_alloc&) {job->computation->response.set_status(arena::rpc::OVERLOADED);}
                            catch (...) {job->computation->response.set_status(arena::rpc::INTERNAL);}
                            job->computation->ready.store(true,std::memory_order_release);
                        });
                    }
                    catch (...) {computations.pop_back();runningRooms.erase(room);throw;}
                    {std::lock_guard lock(mutex);++computing;maxRoundOperations=std::max(maxRoundOperations,job->operations);}
                }
                catch (const Rejected& error) {finish(job,error.status,false);}
                catch (...) {finish(job,arena::rpc::OVERLOADED,false);}
                if (!runningRooms.contains(room))
                {
                    if (!found->second.empty()) readyRooms.push_back(room);
                    else mailboxes.erase(found);
                }
            }
            if (stopping.load())
            {
                std::size_t count;{std::lock_guard lock(mutex);count=activeJobs;}
                if (!count) journal->stop();
                if (!count && journal->stats().closed && server->stats().stopped)
                {
                    pool->shutdown();poolStopped.store(true);
                    keepAlive.reset();return;
                }
            }
            armComputePoll();
        }
        catch (...) {stopping.store(true);server->stop();armComputePoll();}
    }
'''+s[anchor:]
# Include set for owner running room tokens.
s=s.replace('#include <optional>','#include <optional>\n#include <set>')
# Admit fair physical credit before owner queue handoff.
needle='''        Status rejected = arena::rpc::OK;
'''
insert='''        Status rejected = arena::rpc::OK;
        if (job->request.method()=="room.execute")
        {
            pb::ExecuteRequest request;
            if (!wire::parseMessage(job->request.payload(),request) || !request.has_base())
                rejected=arena::rpc::INVALID_ARGUMENT;
            else
            {
                job->room={request.base().room_id(),request.base().incarnation()};
                job->operations=static_cast<std::size_t>(request.operations_size());
                job->bytes=job->request.ByteSizeLong();
                if (!job->operations || job->operations>config.messageBudget)
                    rejected=arena::rpc::OVERLOADED;
            }
        }
'''
s=s.replace(needle,insert,1)
s=s.replace('''            else if (activeJobs >= config.maxInflight)
                rejected = arena::rpc::OVERLOADED;
            else
                ++activeJobs;''','''            else if (rejected==arena::rpc::OK)
            {
                const auto perRoom=std::min(config.maxRoomJobs,std::max<std::size_t>(1,config.maxInflight/2));
                Credit before;
                if (const auto found=credits.find(job->room);found!=credits.end()) before=found->second;
                if (activeJobs>=config.maxInflight || (job->operations &&
                    (before.jobs>=perRoom || job->bytes>config.maxRoomPendingBytes-before.bytes ||
                     job->operations>config.maxRoomPendingOperations-before.operations ||
                     job->bytes>config.maxPendingBytes-pendingBytes ||
                     job->operations>config.maxPendingOperations-pendingOperations)))
                    rejected=arena::rpc::OVERLOADED;
                else
                {
                    if (job->operations)
                    {
                        auto& credit=credits[job->room];++credit.jobs;
                        credit.bytes+=job->bytes;credit.operations+=job->operations;
                        pendingBytes+=job->bytes;pendingOperations+=job->operations;
                    }
                    ++activeJobs;
                }
            }
            if (rejected==arena::rpc::OVERLOADED) ++dropped;''',1)
s=s.replace('''                        self->queue.push_back(job);''','''                        if (job->operations)
                        {
                            auto& mailbox=self->mailboxes[job->room];
                            const bool ready=mailbox.empty()&&!self->runningRooms.contains(job->room);
                            if (ready) self->readyRooms.push_back(job->room);
                            try {mailbox.push_back(job);}
                            catch (...) {if (ready) self->readyRooms.pop_back();throw;}
                        }
                        else self->queue.push_back(job);''',1)
# Failure after credit admission must use one common physical completion.
s=s.replace('''            std::lock_guard lock(mutex);
            --activeJobs;
            throw;''','''            finish(job,arena::rpc::OVERLOADED,false);
            return {};''',1)
s=s.replace('''        auto weak = weak_from_this();
        Server::Handlers handlers;''','''        pool=std::make_unique<service::ThreadPool>(config.computeThreads,config.computeThreads);
        computations.reserve(config.computeThreads);
        pool->start();
        auto weak = weak_from_this();
        Server::Handlers handlers;''',1)
s=s.replace('''        boost::asio::post(\n            strand,\n            [self = shared_from_this()]\n            { self->releaseRecoveredImages(); }''','''        keepAlive=shared_from_this();\n        boost::asio::post(\n            strand,\n            [self = shared_from_this()]\n            { self->releaseRecoveredImages(); }''',1)
s=s.replace('''            s.activeJobs = activeJobs;''','''            s.activeJobs = activeJobs;
            s.pendingOperations=pendingOperations;s.pendingBytes=pendingBytes;
            s.computing=computing;s.maxRoundOperations=maxRoundOperations;s.dropped=dropped;''',1)
s=s.replace('''                    rpc.stopped;''','''                    rpc.stopped && poolStopped.load();''',1)
s=s.replace('''    bool busy{true};''','''    bool busy{true};
    /// Count/byte credits are mutex-protected across RPC producer threads.
    std::map<RoomKey,Credit> credits;
    std::size_t pendingBytes{0},pendingOperations{0},computing{0},maxRoundOperations{0};
    std::uint64_t dropped{0};
    /// Owner-only runnable ring and FIFO queues, with one computation per room.
    std::map<RoomKey,std::deque<std::shared_ptr<Job>>> mailboxes;
    std::deque<RoomKey> readyRooms;
    std::set<RoomKey> runningRooms;
    std::vector<std::shared_ptr<Job>> computations;
    std::unique_ptr<service::ThreadPool> pool;
    boost::asio::steady_timer computeTimer;
    bool computeTimerPending{false};
    std::atomic<bool> poolStopped{false};
    /// Owner releases this lease only after actual CPU, disk and RPC drain.
    std::shared_ptr<State> keepAlive;''',1)
p.write_text(s)