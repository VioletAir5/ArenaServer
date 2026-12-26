from pathlib import Path
import hashlib,json,subprocess,difflib,re
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');old=r/'.cache/day35-observability/owner-phase-data-bcaf';o=r/'.cache/day35-observability/owner-phase-groups-bcaf';o.mkdir(exist_ok=True)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip();assert head=='bcaf78e0161740759d6efeb5f90a2d20fa9ac836';assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()
oldplan=json.loads((old/'plan.json').read_text());assert all(sha(r/p)==v for p,v in oldplan['sourceSHA256'].items());assert all(sha(old/p)==v for p,v in oldplan['files'].items())
oldnames=['LobbyAuthority.phase.cpp','RoomCoordinator.phase.cpp','PhaseTiming.hpp','native-co128-phase.cpp','plan.json','build-variant.py','run-profile.py'];oldguards={str(old/p):sha(old/p) for p in oldnames}
(o/'LobbyAuthority.phase.cpp').write_bytes((old/'LobbyAuthority.phase.cpp').read_bytes())
groups=['CoordinatorProposal','WorkerOwner','ArchiverOwner','StoreDelivery','HarnessSample']
newgroup='''
// Five cache-only owner groups; every entry is counted, only outermost timed.
enum class OwnerGroup : unsigned {
    CoordinatorProposal, WorkerOwner, ArchiverOwner, StoreDelivery,
    HarnessSample, Count
};
inline constexpr const char* ownerGroupNames[] = {
    "coordinator.proposal", "worker.owner", "archiver.owner",
    "archive_store.owner_delivery", "harness.sample"};
struct OwnerGroupMetrics {
    std::atomic<std::uint64_t> entries{0}, rootCalls{0}, wall{0}, cpu{0},
        maxWall{0}, maxCpu{0}, clockFailures{0};
};
inline std::array<OwnerGroupMetrics, static_cast<unsigned>(OwnerGroup::Count)>
    ownerGroups{};
inline thread_local std::array<unsigned, static_cast<unsigned>(OwnerGroup::Count)>
    ownerDepth{};
/** Never survives an async handoff or times the worker compute pool. */
class OwnerScope {
    unsigned id_;
    bool entered_{false}, root_{false}, valid_{false};
    std::uint64_t wall_{0}, cpu_{0};
public:
    explicit OwnerScope(OwnerGroup id) noexcept : id_(static_cast<unsigned>(id)) {
        auto& m = ownerGroups[id_];
        add(m.entries, 1);
        auto& depth = ownerDepth[id_];
        if (depth == std::numeric_limits<unsigned>::max()) {
            overflowFlags.store(1, std::memory_order_relaxed);
            return;
        }
        root_ = depth++ == 0;
        entered_ = true;
        if (root_) {
            add(m.rootCalls, 1);
            valid_ = clockNanos(CLOCK_MONOTONIC, wall_) &&
                     clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu_);
        }
    }
    OwnerScope(const OwnerScope&) = delete;
    OwnerScope& operator=(const OwnerScope&) = delete;
    OwnerScope(OwnerScope&&) = delete;
    OwnerScope& operator=(OwnerScope&&) = delete;
    ~OwnerScope() noexcept {
        if (!entered_) return;
        --ownerDepth[id_];
        if (!root_) return;
        auto& m = ownerGroups[id_];
        std::uint64_t wall = 0, cpu = 0;
        const bool good = clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu) &&
                          clockNanos(CLOCK_MONOTONIC, wall);
        if (!valid_ || !good || wall < wall_ || cpu < cpu_) {
            add(m.clockFailures, 1);
            return;
        }
        add(m.wall, wall-wall_); add(m.cpu, cpu-cpu_);
        maximum(m.maxWall, wall-wall_); maximum(m.maxCpu, cpu-cpu_);
    }
};
struct OwnerPlain {
    std::uint64_t entries = 0, rootCalls = 0, wall = 0, cpu = 0,
                  maxWall = 0, maxCpu = 0, clockFailures = 0;
};
'''
hbase=(old/'PhaseTiming.hpp').read_text();h=hbase
anchor='struct Plain\n';assert h.count(anchor)==1;h=h.replace(anchor,newgroup+'\n'+anchor,1)
anchor='    std::uint64_t dataDoneFalse = 0, coordinatorRejected = 0;';assert h.count(anchor)==1;h=h.replace(anchor,anchor+'''\n    std::array<OwnerPlain, static_cast<unsigned>(OwnerGroup::Count)> ownerGroups{};''',1)
anchor='''    s.coordinatorRejected = rejected;
}''';assert h.count(anchor)==1;h=h.replace(anchor,'''    s.coordinatorRejected = rejected;
    for (unsigned i = 0; i < s.ownerGroups.size(); ++i) {
        auto& m = ownerGroups[i];
        s.ownerGroups[i] = {
            m.entries.load(std::memory_order_relaxed),
            m.rootCalls.load(std::memory_order_relaxed),
            m.wall.load(std::memory_order_relaxed),
            m.cpu.load(std::memory_order_relaxed),
            m.maxWall.load(std::memory_order_relaxed),
            m.maxCpu.load(std::memory_order_relaxed),
            m.clockFailures.load(std::memory_order_relaxed)};
    }
}''',1)
anchor='''inline std::array<Snapshot, 3> snapshots{};''';assert h.count(anchor)==1;h=h.replace(anchor,anchor+'''\ninline std::array<std::uint64_t, 3> ownerGroupMarkers{};
inline void groupMarkers(std::uint64_t worker, std::uint64_t archiver,
                         std::uint64_t store) noexcept {
    ownerGroupMarkers = {worker, archiver, store};
}''',1)
anchor='''          << ",\\"original_driver_capture_mono_ns\\":"''';assert h.count(anchor)==1;h=h.replace(anchor,'''          << ",\\"worker_group_marker\\":" << ownerGroupMarkers[0]
          << ",\\"archiver_group_marker\\":" << ownerGroupMarkers[1]
          << ",\\"store_group_marker\\":" << ownerGroupMarkers[2]
'''+anchor,1)
anchor='''            f << "}}";''';assert h.count(anchor)==1;h=h.replace(anchor,'''            f << "},\\"owner_groups\\":[";
            for (unsigned i = 0; i < s.ownerGroups.size(); ++i) {
                if (i) f << ',';
                const auto& v = s.ownerGroups[i];
                f << "{\\"name\\":\\"" << ownerGroupNames[i]
                  << "\\",\\"entries\\":" << v.entries
                  << ",\\"outer_root_calls\\":" << v.rootCalls
                  << ",\\"wall_ns\\":" << v.wall
                  << ",\\"thread_cpu_ns\\":" << v.cpu
                  << ",\\"max_wall_ns\\":" << v.maxWall
                  << ",\\"max_thread_cpu_ns\\":" << v.maxCpu
                  << ",\\"clockFailures\\":" << v.clockFailures << '}';
            }
            f << "]}";''',1)
anchor='namespace arena::day35_phase\n';assert h.count(anchor)==1;h=h.replace(anchor,'''extern "C" std::uint64_t day35_worker_owner_groups_variant_marker() noexcept;
extern "C" std::uint64_t day35_archiver_owner_groups_variant_marker() noexcept;
extern "C" std::uint64_t day35_store_owner_groups_variant_marker() noexcept;
'''+anchor,1)
assert h[h.index('class Scope\n'):h.index('struct Plain\n')].split(newgroup)[0]==hbase[hbase.index('class Scope\n'):hbase.index('struct Plain\n')]
(o/'PhaseTiming.hpp').write_text(h)
records=[]
def scope(group,indent=8):
 return ' '*indent+'::arena::day35_phase::OwnerScope day35OwnerScope{\n'+' '*(indent+4)+'::arena::day35_phase::OwnerGroup::'+group+'};\n'
def make_variant(source,name,marker,group,functions,extra=(),baseline=None):
 base=(r/source).read_text() if baseline is None else baseline;s=base;ops=[]
 def change(a,b,label):
  nonlocal s
  assert s.count(a)==1,(source,label,s.count(a));s=s.replace(a,b,1);ops.append((b,a,label))
 if marker:
  prefix='#include "PhaseTiming.hpp"\nextern "C" std::uint64_t '+marker[0]+'() noexcept\n{\n    return '+marker[1]+'ULL;\n}\n';s=prefix+s
 else:prefix=''
 for fn in functions:
  anchor='    '+fn
  start=s.index(anchor);body=s.index('\n    {\n',start)+len('\n    {\n');addition=scope(group);s=s[:body]+addition+s[body:];ops.append((s[body-len('\n    {\n'):body]+addition,s[body-len('\n    {\n'):body]],fn))
 # Keep reverse replacements independent of repeated generic function braces.
 # Restore function entries by exact signature prefix through its opening body.
 reverse=s
 for fn in reversed(functions):
  st=reverse.index('    '+fn);pos=reverse.index('\n    {\n',st)+len('\n    {\n');assert reverse[pos:].startswith(scope(group));reverse=reverse[:pos]+reverse[pos+len(scope(group)):]
 assert reverse==prefix+base
 for a,b,label in extra:change(a,b,label)
 # Separate exact reverse check for asynchronous handler entry insertion.
 check=s
 for b,a,label in reversed(ops[len(functions):]):
  assert check.count(b)==1,label;check=check.replace(b,a,1)
 for fn in reversed(functions):
  st=check.index('    '+fn);pos=check.index('\n    {\n',st)+len('\n    {\n');assert check[pos:].startswith(scope(group));check=check[:pos]+check[pos+len(scope(group)):]
 assert check==prefix+base
 (o/name).write_text(s)
 actual=(r/source).read_text();(o/(name+'.diff')).write_text(''.join(difflib.unified_diff(actual.splitlines(True),s.splitlines(True),fromfile='SOURCE/'+source+'@bcaf',tofile='CACHE/'+name,n=3)))
 records.append({'source':source,'sourceSHA':sha(r/source),'variant':name,'variantSHA':sha(o/name),'group':group,'functions':functions,'extraEntries':[x[2] for x in extra],'reverseExact':True,'baseline':'current actual source' if baseline is None else 'accepted currentbcaf Data variant (SHA checked) plus marker delta'})
 return s
# Co keeps the accepted original10phase/Data probes and only adds proposal group.
coold=(old/'RoomCoordinator.phase.cpp').read_text();assert sha(old/'RoomCoordinator.phase.cpp')==oldplan['files']['RoomCoordinator.phase.cpp'];assert coold.count('0xd350c00000000003ULL')==1
cobase=coold.replace('0xd350c00000000003ULL','0xd350c00000000004ULL',1)
make_variant('services/lobby/src/RoomCoordinator.cpp','RoomCoordinator.groups.cpp',None,'CoordinatorProposal',['void proposal('],baseline=cobase)
# Worker scopes are only on owner/server-strand entrances, never compute lambda.
a='''                [self = shared_from_this(), job]
                {
                    try''';b='''                [self = shared_from_this(), job]
                {
'''+scope('WorkerOwner',20)+'''                    try'''
make_variant('services/room/worker/src/RoomWorker.cpp','RoomWorker.groups.cpp',('day35_worker_owner_groups_variant_marker','0xd350d00000000001'),'WorkerOwner',['Server::Cancellation admit(','void pump() noexcept','void completeComputation(','arena::rpc::Response health('],[(a,b,'posted mailbox owner lambda')])
a='''            [self = shared_from_this(), job](auto error)
            {
                try''';b='''            [self = shared_from_this(), job](auto error)
            {
'''+scope('ArchiverOwner',16)+'''                try'''
make_variant('services/lobby/src/ReplayArchiver.cpp','ReplayArchiver.groups.cpp',('day35_archiver_owner_groups_variant_marker','0xd350a2c000000001'),'ArchiverOwner',['void pump()','void writeReady(','void published('],[(a,b,'retry owner timer lambda')])
make_variant('services/lobby/src/ReplayArchiveStore.cpp','ReplayArchiveStore.groups.cpp',('day35_store_owner_groups_variant_marker','0xd350a2d000000001'),'StoreDelivery',['void deliver('])
helperbase=(old/'native-co128-phase.cpp').read_text();helper=helperbase
anchor=' void sample(const char* phase){\n';assert helper.count(anchor)==1;helper=helper.replace(anchor,anchor+scope('HarnessSample',1),1)
anchor='int main(int argc,char** argv){::arena::day35_phase::markers(day35_authority_phase_variant_marker(),day35_coordinator_phase_variant_marker());';assert helper.count(anchor)==1
extra='::arena::day35_phase::groupMarkers(day35_worker_owner_groups_variant_marker(),day35_archiver_owner_groups_variant_marker(),day35_store_owner_groups_variant_marker());';helper=helper.replace(anchor,anchor+extra,1)
assert helper.replace(scope('HarnessSample',1),'',1).replace(extra,'',1)==helperbase
(o/'native-co128-groups.cpp').write_text(helper)
(o/'helper-only.diff').write_text(''.join(difflib.unified_diff(helperbase.splitlines(True),helper.splitlines(True),fromfile='READONLY_DATA/native-co128-phase.cpp',tofile='CACHE/native-co128-groups.cpp',n=3)))
(o/'header-only.diff').write_text(''.join(difflib.unified_diff(hbase.splitlines(True),h.splitlines(True),fromfile='READONLY_DATA/PhaseTiming.hpp',tofile='CACHE/PhaseTiming.hpp',n=3)))
plan={'state':'CACHE_ONLY_NOT_COMPILED_NOT_RUN','sourceHead':head,'sourceSHA256':{p:sha(r/p) for p in sorted(set([x['source'] for x in records]+['services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomJobIndex.h','shared/proto/rpc.proto']))},'variants':records,
'files':{p.name:sha(p) for p in o.iterdir() if p.is_file() and p.name!='plan.json'},'readonlyPriorCache':oldguards,
'authorityPhaseExactPrior':sha(o/'LobbyAuthority.phase.cpp')==sha(old/'LobbyAuthority.phase.cpp'),
'groups':['coordinator.proposal','worker.owner','archiver.owner','archive_store.owner_delivery','harness.sample'],
'accounting':'Original10phase/Data counters/3cold ownerCPU retained. Five extra fixed metric rows + 5 TLS depth values. Entries increments for every annotated entry; outer_root_calls increments only when same-thread same-group depth goes0→1; only that scope samples clocks. No scope spans asynchronous dispatch/wait. Same-group nested pump/completion is not doublecounted. Crossgroup nesting remains inclusive and not additive.',
'limits':'All metricsfixed atomicsrelaxed+checkeddepth/stickyoverflow. No new hot containers/logging/allocations; no Scope copy/move. Clockfailure/overflow or missing/doublemarker invalidates evidence. Scope bodies and oldphaseIDs are byte unchanged.',
'parameterLifetimeGap':'Function-body scopes end before parameter destruction and before enclosing handler-capture destruction; those CPU costs remain residual. No claim fivegroups cover all ownerCPU. Worker.admit may execute Serverstrand but same mainIOthread for this helper; compute/joblambda/writer threads excluded.',
'markers':{'authority':'0xd350a11000000001','coordinator':'0xd350c00000000004','worker':'0xd350d00000000001','archiver':'0xd350a2c000000001','store':'0xd350a2d000000001'},
'futureBuildOnlyAfterRootApproval':'Reuse minimalbuilder, fresh6cacheTUs Auth/Co/Worker/Archiver/Store/helper actualReleaseflags; directoverride five originalarchiveoperands after inspecting exactmembers, no originals linked. Actual.d includes newheader/currentprivateheaders. nm proves one metrics+Data+OwnerGroup+TLS array and5markers; no new framework.',
'futureRunOnlyAfterRootApproval':'Exactly one original40pulse/2s/1000/40000 offereddiagnostic; warm45/drain30/close60 originaldrivercapture, rawclockrecord unchanged. Keep threecold snapshots/data validation. Extra5groups may be subtracted only when disjointness proven; never sum oldchildren/parent or infercause from source.',
'noNative':True,'sourceClean':not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()}
assert plan['sourceClean'] and plan['authorityPhaseExactPrior'];assert all(sha(Path(p))==v for p,v in oldguards.items());(o/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({'output':str(o),'state':plan['state'],'variants':[{k:x[k] for k in ['source','variant','variantSHA','reverseExact']} for x in records],'headerSHA':sha(o/'PhaseTiming.hpp'),'helperSHA':sha(o/'native-co128-groups.cpp'),'planSHA':sha(o/'plan.json')},indent=2))
