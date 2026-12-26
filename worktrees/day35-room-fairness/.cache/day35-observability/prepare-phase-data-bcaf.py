from pathlib import Path
import subprocess,json,hashlib,difflib
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');old=r/'.cache/day35-observability/owner-phase-timing-11d8';o=r/'.cache/day35-observability/owner-phase-data-bcaf';o.mkdir(exist_ok=True)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()=='bcaf78e0161740759d6efeb5f90a2d20fa9ac836'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()
auth=r/'services/lobby/src/LobbyAuthority.cpp';co=r/'services/lobby/src/RoomCoordinator.cpp'
authguard=json.loads((old/'plan.json').read_text())['sourceSha256']['services/lobby/src/LobbyAuthority.cpp'];assert sha(auth)==authguard
(o/'LobbyAuthority.phase.cpp').write_bytes((old/'LobbyAuthority.phase.cpp').read_bytes())
base=co.read_text();s=base;ops=[]
def rep(a,b,label):
 global s
 assert s.count(a)==1,(label,s.count(a));s=s.replace(a,b,1);ops.append((b,a,label))
def scope(n):return '        ::arena::day35_phase::Scope day35Scope{\n            ::arena::day35_phase::Phase::'+n+'};\n'
prefix='#include "PhaseTiming.hpp"\nextern "C" std::uint64_t day35_coordinator_phase_variant_marker() noexcept\n{\n    return 0xd350c00000000003ULL;\n}\n'
s=prefix+s
rep('    void flush()\n    {\n','    void flush()\n    {\n'+scope('CoordinatorFlush'),'flush')
rep('    void pass() noexcept\n    {\n','    void pass() noexcept\n    {\n'+scope('CoordinatorPass'),'pass')
a='''    void schedule(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
''';rep(a,a+scope('CoordinatorSchedule'),'schedule')
a='''    std::shared_ptr<const WorkView> schedulingWork(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
'''
a='''    bool eligible(
        RoomIdentity id,
        Lane lane = Lane::Control,
        std::string owner = {},
        std::uint64_t epoch = 0
    )
    {
'''
rep(a,a+scope('CoordinatorEligible')+'''        ::arena::day35_phase::count(
            ::arena::day35_phase::Counter::EligibleRunningSum, running.size()
        );
        ::arena::day35_phase::maximum(
            ::arena::day35_phase::counters[static_cast<unsigned>(
                ::arena::day35_phase::Counter::EligibleRunningMax
            )], running.size()
        );
''','eligible')
for a,n in [('''        if (running.contains(key))
            return false;''','EligibleDuplicate'),('''        if (running.size(lane) >= (lane == Lane::Data
                                       ? 2 * config.maxInflight
                                       : config.maxInflight))
            return false;''','EligibleCapacity'),('''        if (found != retry.end() && Mono::now() < found->second)
            return false;''','EligibleRetry'),('''        if (nextToken == UINT64_MAX)
            return false;''','EligibleToken')]:
 rep(a,a.replace('            return false;','''        {
            ::arena::day35_phase::count(
                ::arena::day35_phase::Counter::'''+n+'''
            );
            return false;
        }'''),n)
rep('''        currentJob = nextToken = token;
        return true;''','''        currentJob = nextToken = token;
        ::arena::day35_phase::count(
            ::arena::day35_phase::Counter::EligibleAccepted
        );
        return true;''','eligible accepted')
# Physical RPC kind is captured on owner before start, never looked up offstrand.
a='''        const auto token = currentJob;
        auto received = [self, id, handler, token]('''
b='''        const auto token = currentJob;
        const auto* probeKey = running.find(token);
        const bool dataProbe = probeKey && probeKey->lane == Lane::Data;
        auto received = [self, id, handler, token, dataProbe](''';rep(a,b,'RPC captured kind')
rep('''                 handler,
                 token,
                 result = std::move(result)]() mutable''','''                 handler,
                 token,
                 dataProbe,
                 result = std::move(result)]() mutable''','owner capture')
rep('''                    JobScope scope(*self, token);
                    --self->transports;''','''                    JobScope scope(*self, token);
                    if (dataProbe)
                        ::arena::day35_phase::dataStatus(
                            ::arena::day35_phase::DataStage::Completion,
                            result ? 0 : static_cast<int>(result.error())
                        );
                    --self->transports;''','accepted RPC completion')
rep('''        if (!admitted)
        {
            --transports;''','''        if (dataProbe)
            ::arena::day35_phase::dataStatus(
                ::arena::day35_phase::DataStage::Admission,
                admitted ? 0 : static_cast<int>(admitted.error())
            );
        if (!admitted)
        {
            --transports;''','synchronous admission')
a='''    void enqueue(std::shared_ptr<Action> action)
    {
        auto completion = std::move(action->complete);'''
b='''    void enqueue(std::shared_ptr<Action> action)
    {
        const auto* probeKey = running.find(currentJob);
        const bool dataProbe = probeKey && probeKey->lane == Lane::Data;
        auto completion = std::move(action->complete);''';rep(a,b,'action kind')
rep('''        action->complete = [self = shared_from_this(),
                            token = currentJob,
                            completion''','''        action->complete = [self = shared_from_this(),
                            token = currentJob,
                            dataProbe,
                            completion''','action capture')
rep('''            JobScope scope(*self, token);
            completion(ok, status);''','''            JobScope scope(*self, token);
            if (dataProbe)
                ::arena::day35_phase::dataStatus(
                    ok ? ::arena::day35_phase::DataStage::ActionTrue
                       : ::arena::day35_phase::DataStage::ActionFalse,
                    static_cast<int>(status)
                );
            completion(ok, status);''','wrapped Action complete')
rep('''        if (!key)
            return;
        if (!success)
        {''','''        if (!key)
            return;
        if (!success)
        {
            if (key->lane == Lane::Data)
                ::arena::day35_phase::add(
                    ::arena::day35_phase::dataDoneFalse, 1
                );''','done false after exact release')
reverse=s
for b,a,n in reversed(ops):assert reverse.count(b)==1,n;reverse=reverse.replace(b,a,1)
assert reverse==prefix+base
assert 'running.contains(key)' in s and 'workView.get() == &view' in s
assert 'for (const auto& [token, job] : running)' not in s
(o/'RoomCoordinator.phase.cpp').write_text(s)
hbase=(old/'PhaseTiming.hpp').read_text();h=hbase
a='''inline std::atomic<std::uint64_t> overflowFlags{0};'''
b=a+'''
/** Data-only boundary probes; enum statuses 0..12 plus OTHER. */
enum class DataStage : unsigned
{
    Admission, Completion, ActionTrue, ActionFalse, Count
};
inline constexpr unsigned dataStatusSlots = 14;
inline constexpr const char* dataStageNames[] = {
    "synchronous_admission", "accepted_rpc_owner_completion",
    "action_complete_true", "action_complete_false"};
inline constexpr const char* dataStatusNames[] = {
    "OK", "INVALID_ARGUMENT", "NOT_FOUND", "UNAVAILABLE", "OVERLOADED",
    "DEADLINE_EXCEEDED", "CANCELLED", "CONFLICT", "INTERNAL",
    "OUTCOME_UNKNOWN", "UNAUTHENTICATED", "INCOMPATIBLE_VERSION",
    "CALL_CYCLE", "OTHER"};
inline std::array<std::array<std::atomic<std::uint64_t>, dataStatusSlots>,
    static_cast<unsigned>(DataStage::Count)> dataStatuses{};
inline std::atomic<std::uint64_t> dataDoneFalse{0};
inline std::uint64_t closedRejected = 0;
''';assert h.count(a)==1;h=h.replace(a,b,1)
a='''inline void maximum('''
b='''inline void dataStatus(DataStage stage, int status) noexcept
{
    const auto slot = status >= 0 && status <= 12
                          ? static_cast<unsigned>(status) : 13;
    add(dataStatuses[static_cast<unsigned>(stage)][slot], 1);
}
inline void maximum(''';assert h.count(a)==1;h=h.replace(a,b,1)
a='''    std::uint64_t overflow = 0;
};'''
b='''    std::uint64_t overflow = 0;
    std::array<std::array<std::uint64_t, dataStatusSlots>,
        static_cast<unsigned>(DataStage::Count)> dataStatuses{};
    std::uint64_t dataDoneFalse = 0, coordinatorRejected = 0;
};''';assert h.count(a)==1;h=h.replace(a,b,1)
h=h.replace('inline void snapshot(unsigned slot) noexcept','inline void snapshot(unsigned slot, std::uint64_t rejected) noexcept',1)
a='''    s.overflow = overflowFlags.load(std::memory_order_relaxed);
}'''
b='''    s.overflow = overflowFlags.load(std::memory_order_relaxed);
    for (unsigned stage = 0; stage < s.dataStatuses.size(); ++stage)
        for (unsigned status = 0; status < dataStatusSlots; ++status)
            s.dataStatuses[stage][status] = dataStatuses[stage][status].load(
                std::memory_order_relaxed);
    s.dataDoneFalse = dataDoneFalse.load(std::memory_order_relaxed);
    s.coordinatorRejected = rejected;
}''';assert h.count(a)==1;h=h.replace(a,b,1)
a='''            f << "}}";'''
b='''            f << "},\\"data_done_false\\":" << s.dataDoneFalse
              << ",\\"coordinator_rejected\\":" << s.coordinatorRejected
              << ",\\"data_boundaries\\":{";
            for (unsigned stage = 0; stage < s.dataStatuses.size(); ++stage)
            {
                if (stage) f << ',';
                f << '\\"' << dataStageNames[stage] << "\\":{";
                for (unsigned status = 0; status < dataStatusSlots; ++status)
                {
                    if (status) f << ',';
                    f << '\\"' << dataStatusNames[status] << "\\":"
                      << s.dataStatuses[stage][status];
                }
                f << '}';
            }
            f << "}}";''';assert h.count(a)==1;h=h.replace(a,b,1)
(o/'PhaseTiming.hpp').write_text(h)
# Reuse approved helper with only cold values; original driver capture untouched.
helperbase=(old/'native-co128-phase.cpp').read_text();helper=helperbase
for slot in [0,1]:
 a=f'::arena::day35_phase::snapshot({slot});';assert helper.count(a)==1;helper=helper.replace(a,f'::arena::day35_phase::snapshot({slot},h.coordinator->stats().rejected);',1)
a='::arena::day35_phase::snapshot(2);';assert helper.count(a)==1;helper=helper.replace(a,'::arena::day35_phase::snapshot(2,::arena::day35_phase::closedRejected);',1)
a='''  const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};'''
# Actual original helper uses one leading space, preserve exact statement text.
a=''' const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};'''
assert helper.count(a)==2
# Only close() occurrence, never debug/sample before close.
pos=helper.index(' bool close(){');before=helper[:pos];tail=helper[pos:];assert tail.count(a)==1;tail=tail.replace(a,a+'::arena::day35_phase::closedRejected=co.rejected;',1);helper=before+tail
(o/'native-co128-phase.cpp').write_text(helper)
def diff(a,b,an,bn):return ''.join(difflib.unified_diff(a.splitlines(True),b.splitlines(True),fromfile=an,tofile=bn,n=3))
(o/'coordinator-instrumentation.diff').write_text(diff(base,s,'SOURCE/RoomCoordinator.cpp@bcaf','CACHE/RoomCoordinator.phase.cpp'))
(o/'header-only.diff').write_text(diff(hbase,h,'READONLY11d8/PhaseTiming.hpp','CACHE/PhaseTiming.hpp'))
(o/'helper-only.diff').write_text(diff(helperbase,helper,'READONLY11d8/native-co128-phase.cpp','CACHE/native-co128-phase.cpp'))
source={p:sha(r/p) for p in ['services/lobby/src/RoomCoordinator.cpp','services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomJobIndex.h','tests/lobby/RoomCoordinatorTest.cpp','shared/proto/rpc.proto']}
parent=r/'.cache/co-optimized-release/optimized-bcaf78e'
assert sha(parent/'native-release66-co128-manual2s.cpp')==json.loads((r/'.cache/day35-observability/owner-phase-timing/plan.json').read_text())['baselineHelperSha256']
# Exact helper core verification relative current bcaf baseline: strip all old/new observations.
original=(parent/'native-release66-co128-manual2s.cpp').read_text()
plan={'state':'CACHE_ONLY_NOT_COMPILED_NOT_RUN','sourceHead':'bcaf78e0161740759d6efeb5f90a2d20fa9ac836','sourceSHA256':source,
'files':{p.name:sha(p) for p in o.iterdir() if p.is_file() and p.name!='plan.json'},
'authorityPhaseExact11d8':sha(o/'LobbyAuthority.phase.cpp')==sha(old/'LobbyAuthority.phase.cpp'),
'preformatCoReverseEditsRestoreActualSource':True,'oldRunningScanRestored':False,'workViewPreserved':True,
'phases':'Exactly original ten phases, no new WorkView phase; current WorkView remains within CoordinatorSchedule. Eligible exactcalls and only1/64 clocks; inclusive parents not additive; no async wait included.',
'counterSeams':[{'sourceLine':649,'where':'done after exact running.release returns key','count':'Data !success only; before retry moving key; this is actual Data portion of stats.rejected'},
{'sourceLine':688,'where':'rpc before start captures token kind on owner','count':'all synchronous admissions incl OK/typed status0..12/OTHER; no offstrand running access'},
{'sourceLine':701,'where':'accepted callback owner continuation after JobScope before handler','count':'Data accepted completions resultOK/error; separate from syncadmission'},
{'sourceLine':751,'where':'enqueue wrapped complete owner JobScope before original callback','count':'ActionTrue and ActionFalse status tables; ActionFalse/OK means perbuilder false under successful Authority batch; otherstatus separate'}],
'counterMeaning':['Not a complete classification of all Co rejected, excludes Control/token0 and preRPC exceptions.','RPC phases are separate physical operations; admission/completion/action counts are not additive and not equal donefalse.','Accepted replies may succeed but later canonicalbuilder rejects; ActionFalse/OK distinguishes that.','Compare three cold stats.rejected values against Data donefalse deltas; difference remains Control/unclassified, not claimed transportrefusal.','End-of-measure-return snapshot differs from original2s canonicalcapture; cumulative maxima cannot be differenced.','Counters fixed4x14u64 atomics relaxed, saturation invalidates evidence via original overflowFlags; no pererror logging/map/allocation.'],
'coldSnapshots':'premeasure and postmeasure-return read real co.stats().rejected while io paused; close copies final real coStats before resetting coordinator; physicalclosed snapshot after return uses that value. No stats reads pererror.',
'parentRelease':str(parent),'parentEvidenceSHA256':sha(parent/'evidence.json'),'originalHelperSHA256':sha(parent/'native-release66-co128-manual2s.cpp'),
'compilePlan':'After Root approval reuse existing minimal3TUcache builder with currentbcaf source guard/actualO3 flags and .d paths. Fresh Co+Authority+helper only; replace originalCo/Authority archive operands, marker/map/nm prove no old objects. Do not run until explicit window.',
'runGuard':'One originalunscored Co12840signals/2s/1000/40000 offered; unchanged warmup/quiet/capture/clock/timeout/stop; require physicalclose+dumpok+threefilled+clockFailure0+overflow0+source/libs stable. No formal P99 claim.',
'noNative':True,'trackedSourceClean':not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()}
assert plan['authorityPhaseExact11d8'] and plan['trackedSourceClean'];(o/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({'output':str(o),'state':plan['state'],'artifacts':plan['files'],'authorityPhaseExact':plan['authorityPhaseExact11d8'],'sourceClean':plan['trackedSourceClean']},indent=2))
