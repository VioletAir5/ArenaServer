#!/usr/bin/env python3
# Cache-only source preparation. It never launches a compiler, archive or workload.
from pathlib import Path
import ast,difflib,hashlib,json,subprocess
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
C=Path(__file__).resolve().parent
BASE="a939c39705562ba0cd4ab60d83d64b75afd82859"
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==BASE
assert not subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],cwd=R,text=True).strip()
def replace(text,old,new,count=1):
    assert text.count(old)==count,(old[:100],text.count(old))
    return text.replace(old,new)
# Reuse precisely the reviewed Job-layout-preserving Journal transformation.
v6=R/".cache/day35-ah-journal-stage-trace/prepare.py"
tree=ast.parse(v6.read_text())
definitions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ("replace","instrument_journal")]
scope={};exec(compile(ast.Module(body=definitions,type_ignores=[]),str(v6),"exec"),scope)
def authority(original):
    x=replace(original,'#include "lobby/LobbyAuthority.h"','#include "lobby/LobbyAuthority.h"\n#include "trace.h"')
    x=replace(x,'    struct Batch\n    {\n','    struct Batch\n    {\n        std::uint64_t traceTransaction{};\n')
    x=replace(x,'    std::shared_ptr<Snapshot> freezeRooms(','    mutable std::uint64_t traceEligibilityReason{0};\n    std::shared_ptr<Snapshot> freezeRooms(')
    # Record the original branch that rejected eligibility, without a new guard scan.
    a=x.index('    bool canUseRoomOnly(');b=x.index('    mutable std::uint64_t traceEligibilityReason',a)
    section=x[a:b]
    section=replace(section,'    {\n        if (maintenanceRequested','    {\n        traceEligibilityReason = 0;\n        if (maintenanceRequested')
    counter=0;out=[]
    for line in section.splitlines(True):
        if line.strip()=='return false;':
            counter+=1
            indent=line[:len(line)-len(line.lstrip())]
            out.extend([indent+'{\n',indent+'    traceEligibilityReason = '+str(counter)+';\n',line,indent+'}\n'])
        else:out.append(line)
    assert counter==7
    section=''.join(out)
    section=replace(section,'        return true;','        traceEligibilityReason = 8;\n        return true;')
    x=x[:a]+section+x[b:]
    x=replace(x,'''    try
    {
        writing = true;''','''    try
    {
        if (!batch->traceTransaction)
            batch->traceTransaction = day35trace::newTransaction();
        day35trace::Context traceContext(batch->traceTransaction);
        day35trace::Span traceAdmit(day35trace::AhAdmit,
            batch->traceTransaction, batch->snapshot->revision);
        day35trace::point(day35trace::AhStore,batch->traceTransaction,
            batch->snapshot->revision,reinterpret_cast<std::uintptr_t>(store.get()),
            (std::uint64_t(batch->bootstrap)<<1)|std::uint64_t(batch->roomTurn));
        writing = true;''')
    x=replace(x,'''            {
                self->writing = false;''','''            {
                day35trace::Context traceContext(batch->traceTransaction);
                day35trace::Span traceCallback(day35trace::AhCallback,
                    batch->traceTransaction,batch->snapshot->revision);
                day35trace::point(day35trace::AhOutcome,batch->traceTransaction,
                    batch->snapshot->revision,
                    result ? 0 : 1+static_cast<std::uint64_t>(result.error()),
                    result ? *result : 0);
                self->writing = false;''')
    x=replace(x,'''                    self->notifyPublication();
                    logRoomPublications(batch->roomEvents);''','''                    day35trace::point(day35trace::AhAfterCanonicalSchedule,
                        batch->traceTransaction,batch->snapshot->revision,batch->scheduled.size());
                    self->notifyPublication();
                    logRoomPublications(batch->roomEvents);''')
    x=replace(x,'''                self->pump();
            }
        );
        if (!accepted)''','''                traceCallback.finish();
                day35trace::Span traceTail(day35trace::AhCallbackTail,
                    batch->traceTransaction,batch->snapshot->revision);
                self->pump();
            }
        );
        traceAdmit.finish();
        day35trace::point(day35trace::AhOutcome,batch->traceTransaction,
            batch->snapshot->revision,accepted ? 100:101);
        if (!accepted)''')
    x=replace(x,'''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        const auto maintenanceThrough''','''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        const auto traceTransaction=day35trace::newTransaction();
        day35trace::Context traceContext(traceTransaction);
        day35trace::Span traceWhole(day35trace::AhWhole,traceTransaction);
        day35trace::Span tracePhase;
        traceEligibilityReason=0;
        const auto traceIngressJobs=std::count_if(jobs.begin(),jobs.end(),
            [](const auto& job){return bool(job->ingress);});
        const auto traceBuilderJobs=std::count_if(jobs.begin(),jobs.end(),
            [](const auto& job){return bool(job->roomBuilder);});
        day35trace::point(day35trace::AhJobKinds,traceTransaction,0,
            traceIngressJobs,jobs.size()-traceIngressJobs-traceBuilderJobs);
        day35trace::point(day35trace::AhMaintenance,traceTransaction,0,
            maintenanceRequested,maintenanceCommitted);
        day35trace::point(day35trace::AhShape,traceTransaction,0,jobs.size(),0);
        const auto maintenanceThrough''')
    x=replace(x,'''            std::shared_ptr<Snapshot::DomainBacking> ingressDomain;''','''            traceWhole.revision=source->revision;
            const bool traceIngressAttempted=ingressOnly;
            day35trace::Span traceIngressPlan;
            std::shared_ptr<Snapshot::DomainBacking> ingressDomain;''')
    x=replace(x,'''            if (ingressOnly)
            {
                ingressDomain = std::make_shared<''','''            if (ingressOnly)
            {
                traceIngressPlan.start(day35trace::AhIngressPlan,
                    traceTransaction,source->revision);
                ingressDomain = std::make_shared<''')
    x=replace(x,'''            const bool roomOnly = roomBuildersOnly || ingressOnly;
            std::unique_ptr<WorkingState> candidate;''','''            traceIngressPlan.finish();
            const bool roomOnly = roomBuildersOnly || ingressOnly;
            const auto traceMode=std::uint64_t(roomOnly) |
                (std::uint64_t(ingressOnly)<<1) |
                (std::uint64_t(roomBuildersOnly)<<2) |
                (std::uint64_t(maintenance)<<3) |
                (std::uint64_t(tick)<<4) |
                (std::uint64_t(ingressBatch)<<5) |
                (std::uint64_t(traceIngressAttempted)<<6);
            day35trace::point(day35trace::AhMode,traceTransaction,source->revision,
                traceMode,traceBuilderJobs);
            const auto traceStructuralFacts=std::uint64_t(!source->m_domain) |
                (std::uint64_t(!source->core.distributedRooms)<<1) |
                (std::uint64_t(!source->core.rooms.actors.empty())<<2) |
                (std::uint64_t(!source->core.rooms.matches.empty())<<3) |
                (std::uint64_t(bool(source->core.queue.metrics.queued))<<4) |
                (std::uint64_t(source->core.queue.lastNow &&
                    frozen.now < *source->core.queue.lastNow)<<5);
            day35trace::point(day35trace::AhEligibility,traceTransaction,
                source->revision,traceEligibilityReason,traceStructuralFacts);
            std::unique_ptr<WorkingState> candidate;
            tracePhase.start(day35trace::AhWorking,traceTransaction,source->revision);''')
    x=replace(x,'''            auto& changes = roomOnly ? roomChanges''','''            tracePhase.finish();
            auto& changes = roomOnly ? roomChanges''')
    x=replace(x,'''            for (std::size_t index = 0; index < jobs.size(); ++index)
            {''','''            tracePhase.start(day35trace::AhBuilders,traceTransaction,source->revision);
            for (std::size_t index = 0; index < jobs.size(); ++index)
            {''')
    x=replace(x,'''            std::vector<ScheduledAdmission> scheduled;''','''            tracePhase.finish();
            tracePhase.start(day35trace::AhAdvanceCutoffs,traceTransaction,source->revision);
            std::vector<ScheduledAdmission> scheduled;''')
    x=replace(x,'''            if (!roomOnly)
                reconcileTransports(*candidate, registry);''','''            tracePhase.finish();
            day35trace::point(day35trace::AhShape,traceTransaction,source->revision,
                jobs.size(),changes.size());
            day35trace::point(day35trace::AhScheduled,traceTransaction,source->revision,
                scheduled.size(),blocked.size());
            if (!roomOnly)
                reconcileTransports(*candidate, registry);''')
    x=replace(x,'''            if (roomOnly)
            {
                next = freezeRooms(''','''            tracePhase.start(day35trace::AhFreeze,traceTransaction,source->revision);
            if (roomOnly)
            {
                next = freezeRooms(''')
    x=replace(x,'''                mutations = roomDirectoryCandidate->mutations();''','''                tracePhase.finish();
                tracePhase.start(day35trace::AhEncode,traceTransaction,source->revision);
                mutations = roomDirectoryCandidate->mutations();''')
    x=replace(x,'''                mutations = encode(frozenView, candidate.get());''','''                tracePhase.finish();
                tracePhase.start(day35trace::AhEncode,traceTransaction,source->revision);
                mutations = encode(frozenView, candidate.get());''')
    x=replace(x,'''            auto batch = std::make_shared<Batch>();
            batch->snapshot = next;''','''            tracePhase.finish();
            day35trace::candidateBytes(traceTransaction,next->revision,
                next->m_domain->core->encodedCore.size(),
                next->m_domain->encodedMeta.size(),mutations);
            auto batch = std::make_shared<Batch>();
            batch->traceTransaction=traceTransaction;
            batch->snapshot = next;''')
    x=replace(x,'''            admit(std::move(batch), std::move(mutations));
        }
        catch (const std::overflow_error&)''','''            traceWhole.arg=1;
            admit(std::move(batch), std::move(mutations));
        }
        catch (const std::overflow_error&)''')
    for kind,code in [('const std::overflow_error&',2),('const std::bad_alloc&',3),('...',4)]:
        x=replace(x,'        catch ('+kind+')\n        {\n            closeSlots(slots);',
            '        catch ('+kind+')\n        {\n            tracePhase.finish(); traceWhole.arg='+str(code)+';\n            closeSlots(slots);')
    # Nested encode subspans preserve original short-circuit evaluation.
    x=replace(x,'''        auto core = encodeCoreCheckpoint(next.core);''','''        day35trace::Span traceCoreEncode(day35trace::AhCoreEncode,
            day35trace::thread.transaction,next.revision);
        auto core = encodeCoreCheckpoint(next.core);
        traceCoreEncode.finish();''')
    x=replace(x,'''!next.meta.SerializeToString(&metadata)''','''![&](){
                day35trace::Span traceMetaEncode(day35trace::AhMetaEncode,
                    day35trace::thread.transaction,next.revision);
                return next.meta.SerializeToString(&metadata);
            }()''')
    x=replace(x,'''!ingressDomain->meta.SerializeToString(
                            &ingressDomain->encodedMeta
                        )''','''![&](){
                            day35trace::Span traceMetaEncode(day35trace::AhMetaEncode,
                                traceTransaction,source->revision+1);
                            return ingressDomain->meta.SerializeToString(
                                &ingressDomain->encodedMeta);
                        }()''')
    return x
patch=[];sources={}
for source,target,fn in [
    ("services/lobby/src/LobbyAuthority.cpp","LobbyAuthority.trace.cpp",authority),
    ("shared/src/persistence/AtomicJournal.cpp","AtomicJournal.trace.cpp",scope["instrument_journal"])]:
    original=(R/source).read_text();modified=fn(original);(C/target).write_text(modified)
    subprocess.run(["/usr/bin/clang-format-14","-i",str(C/target)],check=True,cwd=R)
    modified=(C/target).read_text()
    sources[source]={"original_sha256":hashlib.sha256(original.encode()).hexdigest(),
                     "private":target,"private_sha256":hashlib.sha256(modified.encode()).hexdigest()}
    patch+=difflib.unified_diff(original.splitlines(True),modified.splitlines(True),
                              fromfile=source,tofile=str(C/target))
(C/"instrumentation.patch").write_text("".join(patch))
(C/"source-manifest.json").write_text(json.dumps({"status":"PREPARED_NOT_BUILT_NOT_RUN",
    "source_commit":BASE,"sources":sources,"public_header_or_Stats_edits":False,
    "helper":"unchanged cccd71ba224a830c5545c46a45d7da0e19b6a280a2701fb1249681863cd1832f",
    "helper_barrier_hook":"UNAVAILABLE; external original physical barriers required"},indent=2)+"\n")
print(json.dumps(sources,indent=2))


def finalize_build_review():
    # Preserve the exact current v10 owned compiler/linker watchdog on regeneration.
    origin = R / ".cache/day35-ingress-business-errors-formal-v10/build.py"
    reviewed = origin.read_text()
    build = (C / "build.py").read_text()
    first, last = reviewed.index("def run("), reviewed.index("\ntry:\n", reviewed.index("def run("))
    start, stop = build.index("def run("), build.index("\ntry:\n", build.index("def run("))
    (C / "build.py").write_text(build[:start] + reviewed[first:last] + build[stop:])
    p = json.loads((C / "plan.json").read_text())
    p["profile"] = p["profile"].replace(
        "uninstrumentedcurrentproduction20archiveclosure",
        "DIAGNOSTIC-not-SLO; 20-archive closure with exactly two instrumented members "
        "(AH LobbyAuthority.cpp.o and Shared AtomicJournal.cpp.o); other18archives "
        "and every non-replaced member unchanged")
    p["diagnostic_availability"] = (
        "Private AH+Journal stage trace schema2 available; helper bytes unchanged; "
        "helperBarrierHook UNAVAILABLE; external original OWNERS_BARRIER(s) and "
        "PHYSICAL_BARRIER required. Diagnostic completeness is not SLO acceptance; "
        "no Gateway/publicRPC claim.")
    p["private_trace_interface"].update(
        available=True, helper_barrier_hook="UNAVAILABLE",
        external_original_physical_barriers_required=True)
    for path in p["prepared_files"]:
        p["prepared_files"][path] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        p["pins"][path] = p["prepared_files"][path]
    (C / "plan.json").write_text(json.dumps(p, indent=2) + "\n")
    review = json.loads((C / "review.json").read_text())
    for name in review["frozen"]:
        review["frozen"][name] = hashlib.sha256((C / name).read_bytes()).hexdigest()
    review["checks"].update(
        watchdog_exact_v10_run_block=True, timeout_never_accepted=True,
        trace_availability_schema2=True, helper_barrier_hook_unavailable=True)
    review["watchdog_origin"] = str(origin)
    review["watchdog_origin_sha256"] = hashlib.sha256(origin.read_bytes()).hexdigest()
    (C / "review.json").write_text(json.dumps(review, indent=2) + "\n")

finalize_build_review()
