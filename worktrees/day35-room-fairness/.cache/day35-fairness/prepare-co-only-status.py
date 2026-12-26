from pathlib import Path
import hashlib,json,difflib
root=Path.cwd();out=root/'.cache/day35-fairness/co-status-prepared69';out.mkdir(exist_ok=True)
p=root/'services/lobby/src/RoomCoordinator.cpp';original=p.read_text();src=original
def sub(old,new):
 global src
 assert src.count(old)==1,old[:100]
 src=src.replace(old,new)
sub('#include <atomic>','#include <atomic>\n#include <array>\n#include <cstdio>')
marker='using Mono = std::chrono::steady_clock;\n'
diag=r'''
enum CoPhase { OtherRpc, ActivateRpc, ExecuteRpc, PreExecute, ProposalValues,
    ReplayDecode, ReplayEncode, ApplyFence, ApplyPrefix, ActionMutation,
    AuthoritySubmit, ActionQueue, DoneData, DoneControl, Handler, CoPhaseCount };
enum CoEvent { Attempt, Admitted, ImmediateError, DeliveredOk, DeliveredError,
    Rejected, Success, Thrown, Stopped, CoEventCount };
constexpr const char* coPhaseName[] = {"rpc.other","rpc.activate","rpc.execute",
    "execute.pre","proposal.values","replay.decode","replay.encode","apply.fence",
    "apply.prefix","action.mutation","authority.submit","action.queue",
    "done.data","done.control","handler"};
constexpr const char* coEventName[] = {"attempt","admitted","immediate.error",
    "delivered.ok","delivered.error","rejected","success","throw","stopped"};
std::array<std::array<std::array<std::array<std::atomic<std::uint64_t>,32>,
    CoEventCount>,CoPhaseCount>,2> coTraceCounts{};
std::atomic<bool> coTraceTeardown{false};
void coTrace(CoPhase phase, CoEvent event, RoomIdentity room, int status,
    bool stopping=false, std::int64_t elapsed=-1, std::int64_t queue=-1,
    std::uint64_t a=0, std::uint64_t b=0) noexcept
{
    const unsigned stop=stopping || coTraceTeardown.load(std::memory_order_relaxed);
    const unsigned bucket=status>=0 && status<31 ? status : 31;
    const auto n=coTraceCounts[stop][phase][event][bucket].fetch_add(
        1,std::memory_order_relaxed)+1;
    if(n!=1 && n%64) return;
    std::fprintf(stderr,"[DEBUG-day35-co] phase=%s event=%s status=%d stop=%u count=%llu room=%llu inc=%llu elapsed_ns=%lld queue_ns=%lld a=%llu b=%llu mono_ns=%lld\n",
        coPhaseName[phase],coEventName[event],status,stop,
        static_cast<unsigned long long>(n),static_cast<unsigned long long>(room.room),
        static_cast<unsigned long long>(room.incarnation),
        static_cast<long long>(elapsed),static_cast<long long>(queue),
        static_cast<unsigned long long>(a),static_cast<unsigned long long>(b),
        static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(
            Mono::now().time_since_epoch()).count()));
}
void coDump(const char* boundary) noexcept
{
    std::fprintf(stderr,"[DEBUG-day35-co] boundary=%s mono_ns=%lld\n",boundary,
        static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(
            Mono::now().time_since_epoch()).count()));
    for(unsigned stop=0;stop!=2;++stop)
        for(unsigned p=0;p<CoPhaseCount;++p)
            for(unsigned e=0;e<CoEventCount;++e)
                for(unsigned s=0;s!=32;++s)
                    if(auto n=coTraceCounts[stop][p][e][s].load(std::memory_order_relaxed))
                        std::fprintf(stderr,"[DEBUG-day35-co] total boundary=%s phase=%s event=%s status_bucket=%u stop=%u count=%llu\n",
                            boundary,coPhaseName[p],coEventName[e],s,stop,
                            static_cast<unsigned long long>(n));
}
'''
sub(marker,marker+diag)
start=src.index('    template <class Reply, class Start, class Completion>\n')
end=src.index('    void enqueue(',start)
old=src[start:end]
new=old.replace('void rpc(RoomIdentity id, Start start, Completion completion)','void rpc(RoomIdentity id, Start start, Completion completion,\n             CoPhase tracePhase = OtherRpc)')
new=new.replace('''        auto self = shared_from_this();
        const auto token = currentJob;''','''        auto self = shared_from_this();
        const auto token = currentJob;
        const auto traceStarted = Mono::now();
        coTrace(tracePhase, Attempt, id, arena::rpc::OK, stopping.load());''')
new=new.replace('[self, id, handler, token]','[self, id, handler, token, tracePhase, traceStarted]')
new=new.replace('''        {
            boost::asio::post(
                self->strand,''','''        {
            const auto traceReceived = Mono::now();
            boost::asio::post(
                self->strand,''')
new=new.replace('''                 token,
                 result =''','''                 token,
                 tracePhase, traceStarted, traceReceived,
                 result =''')
new=new.replace('''                    JobScope scope(*self, token);
                    --self->transports;''','''                    JobScope scope(*self, token);
                    const auto traceOwner = Mono::now();
                    coTrace(tracePhase, result ? DeliveredOk : DeliveredError, id,
                        static_cast<int>(result ? arena::rpc::OK : result.error()),
                        self->stopping.load(),
                        std::chrono::duration_cast<std::chrono::nanoseconds>(traceOwner-traceStarted).count(),
                        std::chrono::duration_cast<std::chrono::nanoseconds>(traceOwner-traceReceived).count());
                    --self->transports;''')
new=new.replace('''                    catch (...)
                    {
                        self->done(id);''','''                    catch (...)
                    {
                        coTrace(Handler, Thrown, id, arena::rpc::INTERNAL, self->stopping.load());
                        self->done(id);''')
new=new.replace('''        catch (...)
        {
            // Match''','''        catch (...)
        {
            coTrace(tracePhase, Thrown, id, arena::rpc::INTERNAL, stopping.load());
            // Match''')
new=new.replace('''        if (!admitted)
        {
            --transports;''','''        if (!admitted)
        {
            coTrace(tracePhase, ImmediateError, id, static_cast<int>(admitted.error()), stopping.load(),
                std::chrono::duration_cast<std::chrono::nanoseconds>(Mono::now()-traceStarted).count());
            --transports;''')
new=new.replace('''            catch (...)
            {
                done(id);
            }
        }
''','''            catch (...)
            {
                coTrace(Handler, Thrown, id, arena::rpc::INTERNAL, stopping.load());
                done(id);
            }
        }
        else coTrace(tracePhase, Admitted, id, arena::rpc::OK, stopping.load());
''')
assert new!=old and 'traceOwner' in new and 'else coTrace' in new
src=src[:start]+new+src[end:]
# Explicit phase passed only at data activation and execute; other paths remain classified other.
for begin,endname,phase in [('    void run(','    void execute(', 'ActivateRpc'),('    void execute(','    void proposal(', 'ExecuteRpc')]:
 a=src.index(begin);b=src.index(endname,a+1);part=src[a:b]
 idx=part.rfind('            }\n        );')
 assert idx>=0,phase
 part=part[:idx]+part[idx:].replace('            }\n        );','            }, '+phase+'\n        );',1)
 src=src[:a]+part+src[b:]
sub('''        const auto key = found->second;
        running.erase(found);''','''        const auto key = found->second;
        coTrace(key.lane == Lane::Data ? DoneData : DoneControl,
            success ? Success : Rejected, id, arena::rpc::OK, stopping.load());
        running.erase(found);''')
sub('''        if (actions.size() >= 2 * config.maxInflight)
        {
            action->complete''','''        if (actions.size() >= 2 * config.maxInflight)
        {
            coTrace(ActionQueue, ImmediateError, action->room, arena::rpc::OVERLOADED,
                stopping.load(), -1, -1, actions.size(), 2 * config.maxInflight);
            action->complete''')
sub('''            item->complete(false, arena::rpc::OVERLOADED);''','''            coTrace(ActionQueue, Rejected, item->room, arena::rpc::OVERLOADED,
                stopping.load(), -1, -1, item->cost, config.maxBatch);
            item->complete(false, arena::rpc::OVERLOADED);''')
sub('''        writing = true;
        auto submitted = authority.submit(''','''        writing = true;
        coTrace(AuthoritySubmit, Attempt, batch->front()->room, arena::rpc::OK,
            stopping.load(), -1, -1, batch->size(), cost);
        auto submitted = authority.submit(''')
sub('''                    (*accepted)[index] = (*batch)[index]->mutate(work
                    );''','''                {
                    (*accepted)[index] = (*batch)[index]->mutate(work
                    );
                    coTrace(ActionMutation, (*accepted)[index] ? Success : Rejected,
                        (*batch)[index]->room, arena::rpc::OK, false, -1, -1, work.base->revision);
                }''')
sub('''            [self = shared_from_this(), batch, accepted](auto result)
            {
                boost::asio::post(''','''            [self = shared_from_this(), batch, accepted](auto result)
            {
                coTrace(AuthoritySubmit, result ? DeliveredOk : DeliveredError,
                    batch->front()->room,
                    static_cast<int>(result ? arena::rpc::OK : authorityStatus(result.error())),
                    self->stopping.load(), -1, -1, batch->size());
                boost::asio::post(''')
sub('''        if (!submitted)
        {
            writing = false;''','''        if (!submitted)
        {
            coTrace(AuthoritySubmit, ImmediateError, batch->front()->room,
                static_cast<int>(authorityStatus(submitted.error())), stopping.load(),
                -1, -1, batch->size());
            writing = false;''')
# An accepted action submission has one physical completion, counted independently of mutations.
sub('''    }
    void change(
''','''        else coTrace(AuthoritySubmit, Admitted, batch->front()->room,
                     arena::rpc::OK, stopping.load(), -1, -1, batch->size());
    }
    void change(
''')
sub('''        if (count > rw::kMaxOperations)
        {
            done(id);''','''        if (count > rw::kMaxOperations)
        {
            coTrace(PreExecute, Rejected, id, arena::rpc::INVALID_ARGUMENT,
                stopping.load(), -1, -1, count, rw::kMaxOperations);
            done(id);''')
sub('''                if (!command)
                {
                    done(id);''','''                if (!command)
                {
                    coTrace(PreExecute, Rejected, id, arena::rpc::INVALID_ARGUMENT,
                        stopping.load(), -1, -1, index, 0);
                    done(id);''')
sub('''        {
            done(id);
            return;
        }
        RoomApply apply{''','''        {
            coTrace(ProposalValues, Rejected, id, arena::rpc::INVALID_ARGUMENT,
                stopping.load(), -1, -1, reply.results_size(), commands.size());
            done(id);
            return;
        }
        RoomApply apply{''')
sub('''            if (!tick || !previous)
            {
                done(id);''','''            if (!tick || !previous)
            {
                coTrace(ReplayDecode, Rejected, id, arena::rpc::INVALID_ARGUMENT, stopping.load());
                done(id);''')
sub('''            if (!segment)
            {
                done(id);''','''            if (!segment)
            {
                coTrace(ReplayEncode, Rejected, id, arena::rpc::INVALID_ARGUMENT, stopping.load());
                done(id);''')
old='''                 current->handoff->phase !=
                     RoomMigrationPhase::Preparing))
                return false;'''
new='''                 current->handoff->phase !=
                     RoomMigrationPhase::Preparing))
            {
                coTrace(ApplyFence, Rejected, before.identity, arena::rpc::CONFLICT,
                    false, -1, -1, current ? current->image.cursor : 0, before.image.cursor);
                return false;
            }'''
sub(old,new)
sub('''                if (current->inbox[index] != before.inbox[index])
                    return false;''','''                if (current->inbox[index] != before.inbox[index])
                {
                    coTrace(ApplyPrefix, Rejected, before.identity, arena::rpc::CONFLICT,
                        false, -1, -1, index, count);
                    return false;
                }''')
# These extern-C hooks exist only in the cache diagnostic build, never in a header.
src+=r'''
extern "C" void arena_day35_co_trace_reset()
{
    for(auto& stop:service::lobby::coTraceCounts)
        for(auto& phase:stop) for(auto& event:phase) for(auto& count:event)
            count.store(0,std::memory_order_relaxed);
    service::lobby::coTraceTeardown.store(false,std::memory_order_relaxed);
    std::fprintf(stderr,"[DEBUG-day35-co] boundary=warmup-reset mono_ns=%lld\n",
        static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count()));
}
extern "C" void arena_day35_co_trace_dump(const char* boundary)
{
    service::lobby::coDump(boundary);
}
extern "C" void arena_day35_co_trace_stop()
{
    service::lobby::coTraceTeardown.store(true,std::memory_order_relaxed);
}
'''
helper=(root/'.cache/day35-fairness/current-native-baseline-20261104-201532/native-baseline.cpp').read_text()
helper=helper.replace('int main(int argc,char** argv){','extern "C" void arena_day35_co_trace_reset();\nextern "C" void arena_day35_co_trace_dump(const char*);\nextern "C" void arena_day35_co_trace_stop();\nint main(int argc,char** argv){')
helper=helper.replace('h.open();h.bootstrap();h.warmup();result=h.measure();ran=true;','h.open();h.bootstrap();arena_day35_co_trace_reset();h.warmup();arena_day35_co_trace_dump("warmup-complete");result=h.measure();ran=true;')
helper=helper.replace('closed=h.close();','arena_day35_co_trace_dump("before-stop");arena_day35_co_trace_stop();closed=h.close();arena_day35_co_trace_dump("after-stop");')
(out/'RoomCoordinator.original.cpp').write_text(original)
(out/'RoomCoordinator.observed.cpp').write_text(src)
(out/'native-status.cpp').write_text(helper)
(out/'co-only.patch').write_text(''.join(difflib.unified_diff(original.splitlines(True),src.splitlines(True),fromfile='a/services/lobby/src/RoomCoordinator.cpp',tofile='b/services/lobby/src/RoomCoordinator.cpp')))
(out/'manifest.json').write_text(json.dumps(dict(base='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89',original_sha256=hashlib.sha256(original.encode()).hexdigest(),observed_sha256=hashlib.sha256(src.encode()).hexdigest(),helper_sha256=hashlib.sha256(helper.encode()).hexdigest(),diagnostic_only=True,overlap_note='apply.fence/prefix overlap action.mutation rejected and done rejected. RPC origin bins separate immediate and delivered. Delivered DEADLINE still local-client or remote status, not distinguishable here.'),indent=2)+'\n')
print(out)
