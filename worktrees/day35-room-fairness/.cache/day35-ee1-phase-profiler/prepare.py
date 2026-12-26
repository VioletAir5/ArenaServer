#!/usr/bin/env python3
# Cache-only preparation: owns no build, observer or analysis files.
from pathlib import Path
import ast,difflib,hashlib,json,subprocess
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
C=Path(__file__).resolve().parent
BASE="ee1ef5b19c94d7eaa0058d1145df98eff12c94db"
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=R,text=True).strip()==BASE
assert not subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],cwd=R,text=True).strip()
helper=R/".cache/day35-ingress-batch-lookup-formal-v13/managed-hot-entry.cpp"
assert sha(helper)=="cccd71ba224a830c5545c46a45d7da0e19b6a280a2701fb1249681863cd1832f"
def replace(text,old,new,count=1):
    assert text.count(old)==count,(old[:100],text.count(old))
    return text.replace(old,new)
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
    section=replace(section,
        '    {\n        if ((!allowPendingMaintenance',
        '    {\n        traceEligibilityReason = 0;\n        day35trace::EligibilityCall traceEligibilityCall{\n            day35trace::thread.transaction,current.revision,\n            std::uint64_t(allowPendingMaintenance),traceEligibilityReason};\n        if ((!allowPendingMaintenance')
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
    x=replace(x,'''            if (ingressOnly || queueLocalMaintenance)
            {
                try''','''            if (ingressOnly || queueLocalMaintenance)
            {
                traceIngressPlan.start(day35trace::AhIngressPlan,
                    traceTransaction,source->revision);
                try''')
    x=replace(x,'''            const bool roomOnly = roomBuildersOnly || ingressOnly ||
                                  queueLocalMaintenance;
            std::unique_ptr<WorkingState> candidate;''','''            traceIngressPlan.finish();
            const bool roomOnly = roomBuildersOnly || ingressOnly ||
                                  queueLocalMaintenance;
            const auto traceMode=std::uint64_t(roomOnly) |
                (std::uint64_t(ingressOnly)<<1) |
                (std::uint64_t(roomBuildersOnly)<<2) |
                (std::uint64_t(maintenance)<<3) |
                (std::uint64_t(tick)<<4) |
                (std::uint64_t(ingressBatch)<<5) |
                (std::uint64_t(traceIngressAttempted)<<6) |
                (std::uint64_t(queueLocalMaintenance)<<7);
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
    x=replace(x,'''                    ingressDomain
                );
                if (queueLocalMaintenance)
                {
                    mutations.reserve(''','''                    ingressDomain
                );
                tracePhase.finish();
                tracePhase.start(day35trace::AhEncode,traceTransaction,source->revision);
                if (queueLocalMaintenance)
                {
                    mutations.reserve(''')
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
    # A separate natural-scope span owns helper cleanup; draft planning ends first.
    x=replace(x,'''                    if (queueLocalMaintenance)
                        prepareQueueMaintenance(
                            *source,
                            *ingressDomain,
                            frozen.now,
                            frozen.wall
                        );''','''                    if (queueLocalMaintenance)
                    {
                        traceIngressPlan.finish();
                        prepareQueueMaintenance(
                            *source,
                            *ingressDomain,
                            frozen.now,
                            frozen.wall
                        );
                    }''')
    x=replace(x,'''        auto auxiliary = std::make_shared<WorkingState::Auxiliary>();
        auxiliary->now = now;''','''        day35trace::Span traceQueueMaintenance(
            day35trace::AhQueueMaintenance,day35trace::thread.transaction,source.revision);
        auto auxiliary = std::make_shared<WorkingState::Auxiliary>();
        auxiliary->now = now;''')
    x=replace(x,'''        auto encoded = encodeCoreCheckpoint(core->core);''','''        day35trace::Span traceQueueCoreEncode(
            day35trace::AhCoreEncode,day35trace::thread.transaction,source.revision+1);
        auto encoded = encodeCoreCheckpoint(core->core);
        traceQueueCoreEncode.finish();''')
    # Nested freeze subphases retain original errors and are never top-level CPU.
    x=replace(x,'''        auto planned = migration.plan(
            *source->directory,
            changes,
            nanos(now)
        );''','''        day35trace::Span traceMigrationPlan(
            day35trace::AhMigrationPlan,day35trace::thread.transaction,source->revision);
        auto planned = migration.plan(
            *source->directory,
            changes,
            nanos(now)
        );
        traceMigrationPlan.finish();''')
    x=replace(x,'''        auto planned = migration.plan(
            *baseDirectory,
            candidate.roomChanges,
            nanos(candidate.now)
        );''','''        day35trace::Span traceMigrationPlan(
            day35trace::AhMigrationPlan,day35trace::thread.transaction,revision-1);
        auto planned = migration.plan(
            *baseDirectory,
            candidate.roomChanges,
            nanos(candidate.now)
        );
        traceMigrationPlan.finish();''')
    x=replace(x,'''        result->roomImages = projectImages(
            planned->planned(),
            source.get()
        );''','''        result->roomImages = [&](){
            day35trace::Span traceProjection(
                day35trace::AhImageProjection,day35trace::thread.transaction,source->revision);
            return projectImages(planned->planned(),source.get());
        }();''')
    x=replace(x,'''        result->roomImages = projectImages(
            planned->planned(),
            candidate.base.get()
        );''','''        result->roomImages = [&](){
            day35trace::Span traceProjection(
                day35trace::AhImageProjection,day35trace::thread.transaction,revision-1);
            return projectImages(planned->planned(),candidate.base.get());
        }();''')
    x=replace(x,'''        if (!validMetadata(*result, config, &planned->planned()))''','''        if (![&](){
            day35trace::Span traceMetadata(
                day35trace::AhMetadataValidation,day35trace::thread.transaction,source->revision);
            return validMetadata(*result,config,&planned->planned());
        }())''')
    x=replace(x,'''        if (!validMetadata(
                *result,
                config,
                &candidate.m_aux->directoryCandidate->planned()
            ))''','''        if (![&](){
            day35trace::Span traceMetadata(
                day35trace::AhMetadataValidation,day35trace::thread.transaction,revision-1);
            return validMetadata(
                *result,config,&candidate.m_aux->directoryCandidate->planned());
        }())''')
    return x

reference=R/".cache/day35-a939-phase-profiler-v2"
header=(reference/"trace.h").read_text()
header=replace(header,"    JournalCompact\n","    JournalCompact,\n    AhQueueMaintenance = 41,\n    AhEligibilityCall,\n    AhMigrationPlan,\n    AhImageProjection,\n    AhMetadataValidation\n")
header=replace(header,"if (k < JournalEnqueue && !tx)","if (!tx && (k < JournalEnqueue || k > JournalCompact))")
header=header.replace("[DEBUG-DAY35-A939]","[DEBUG-DAY35-EE1]").replace("schema=2","schema=3")
header=replace(header,"struct Span\n", """struct EligibilityCall
{
    std::uint64_t transaction{}, revision{}, allowPending{};
    const std::uint64_t& reason;
    ~EligibilityCall() noexcept
    {
        point(AhEligibilityCall, transaction, revision, allowPending, reason);
    }
};
struct Span
""")
(C/"trace.h").write_text(header)
subprocess.run(["/usr/bin/clang-format-14","-i",str(C/"trace.h")],check=True,cwd=R)
patch=[];sources={}
for source,target,transform in [
    ("services/lobby/src/LobbyAuthority.cpp","LobbyAuthority.trace.cpp",authority),
    ("shared/src/persistence/AtomicJournal.cpp","AtomicJournal.trace.cpp",scope["instrument_journal"])]:
    original=(R/source).read_text()
    (C/target).write_text(transform(original))
    subprocess.run(["/usr/bin/clang-format-14","-i",str(C/target)],check=True,cwd=R)
    private=(C/target).read_text()
    sources[source]={"original_sha256":sha(R/source),"private":target,"private_sha256":sha(C/target)}
    patch+=difflib.unified_diff(original.splitlines(True),private.splitlines(True),fromfile=source,tofile=str(C/target))
(C/"instrumentation.patch").write_text("".join(patch))
schema=json.loads((reference/"schema.json").read_text())
schema.update(tag="[DEBUG-DAY35-EE1]",schema=3,row_capacity=524288,static_memory_bound_bytes=67108864)
schema.pop("future_version",None)
schema["kind"].update({"41":"prepareQueueMaintenance natural scope including all local cleanup (top-level disjoint)",
 "42":"Every actual canUseRoomOnly invocation: arg0=allowPendingMaintenance, arg1=original reject reason0..8; repeated calls retain order"})
schema["kind"]["24"]="One closed-draft planning interval per actual ingressOnly OR queueLocal attempt, including empty queueLocal metadata copy; ends BEFORE41 if helper runs, otherwise after needsFull/early-exception draft cleanup"
schema["kind"]["22"]="Core serialization nested in41 for queue-local (may precede eventual fallback), or9 for original full path"
schema["kind"].update({
 "43":"migration.plan only, nested stage8",
 "44":"projectImages only, nested stage8; map move assignment outside is residual",
 "45":"validMetadata only, nested stage8"})
schema["freeze_subphase_contract"]={
 "parent_kind":8,"children":[43,44,45],"revision":"sameTX/sourcebase",
 "successful_freeze":"one each, disjoint, totalCPU<=stage8CPU",
 "partial_failure":"only reached calls exist; do not invent absent later phases",
 "stage8_residual":"lifecycle/retirement/proofs/validateFrozen and unclassified cleanup remain",
 "Whole_rule":"nested detail only; never add43/44/45 to Whole or top-level phase sum"}
schema["mode_flags"]["7"]="queueLocalMaintenance final selected mode"
schema["eligibility_reason"]["0"]="not evaluated in kind19; kind42 zero only if call exits before any original return"
schema["common_cohort"]="Complete AHWhole transactions wholly inside original[T0,T1), one identical TX set for every phase total/share. Top5..10 plus optional24 and41; early/error/cancelled partial separately. Split full, ingressOnly, buildersOnly and queueLocalMaintenance (bit7), including actual queue-local attempt fallback where41 exists but finalbit7=0."
schema["cpu_nesting"]="Disjoint top5,6,7,8,9,10,optional24,optional41 sum<=sameTXWhole THREAD_CPU. 24 ends before41. Nested22 lies inside41 or9;23 only9;43/44/45 only8 with disjoint sum<=8. Do not add ANY nested CPU again to Whole.41 natural scope includes helper cleanup; fallback cleanup after helper returns isWhole remainder."
schema["validity"]=schema["validity"].replace("schema2","schema3")
schema["bounds"]="524288rows*104bytes plusready32instances/FIFOs/two extra callback scalars<64MiB static assertions; no peroffer records or per-event I/O; unchanged original stdout physical barriers; one stderr dump only at normalreturn."
(C/"schema.json").write_text(json.dumps(schema,indent=2)+"\n")
manifest={"status":"PREPARED_NOT_BUILT_NOT_RUN","source_commit":BASE,"sources":sources,
 "public_header_or_Stats_edits":False,"helper":str(helper),"helper_sha256":sha(helper),
 "helper_barrier_hook":"UNAVAILABLE; external unchanged OWNERS_BARRIER(s)/PHYSICAL_BARRIER required",
 "trace_header_sha256":sha(C/"trace.h"),"schema_sha256":sha(C/"schema.json")}
(C/"source-manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
journal=(R/"shared/src/persistence/AtomicJournal.cpp").read_text()
private=(C/"AtomicJournal.trace.cpp").read_text()
def job_definition(t):
    a=t.index("    struct Job\n");b=t.index("    static_assert",a);return t[a:b]
assert job_definition(journal)==job_definition(private)
assert "std::optional<detail::RoomIngressLookup>" in (C/"LobbyAuthority.trace.cpp").read_text()
assert sha(R/"services/lobby/src/LobbyAuthority.cpp")=="6704bd57ee54304f58ced734af130adb3147a019724467f364763436763a4903"
assert "constexpr std::uint32_t capacity = 524288;" in (C/"trace.h").read_text()
assert "sizeof(Storage) + 32ULL * (sizeof(QueueLinks) + 4096ULL * 16)" in (C/"trace.h").read_text()
review={"status":"SOURCE_ONLY_READY_NOT_BUILT_NOT_RUN","source_commit":BASE,"sources":sources,
 "frozen":{n:sha(C/n) for n in ["prepare.py","trace.h","LobbyAuthority.trace.cpp","AtomicJournal.trace.cpp","schema.json","instrumentation.patch","source-manifest.json"]},
 "helper_sha256":sha(helper),"Job_definition_and_sizeof_charge_unchanged":True,
 "static_memory_bound_bytes":67108864,"row_capacity":524288,
 "row_schema":3,"tag":"[DEBUG-DAY35-EE1]","native_activity":[],
 "scope":"Only cache-owned diagnostic source/header/schema/patch/manifest/review; production/header/Stats/ABI unchanged; no build/observer/analyzer mutation."}
(C/"review.json").write_text(json.dumps(review,indent=2)+"\n")
print(json.dumps(review,indent=2))
