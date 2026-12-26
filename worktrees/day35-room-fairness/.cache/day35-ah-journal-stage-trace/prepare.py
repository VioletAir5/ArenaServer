from pathlib import Path
import difflib, hashlib, json, subprocess
root=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
cache=Path(__file__).resolve().parent
def replace(text, old, new, count=1):
    actual=text.count(old)
    if actual!=count: raise RuntimeError(f"anchor expected {count}, got {actual}: {old[:100]}")
    return text.replace(old,new)
def instrument_journal(original):
    x=replace(original,'#include "persistence/AtomicJournal.h"','#include "persistence/AtomicJournal.h"\n#include "trace.h"')
    x=replace(x,'    Result process(Job& job)\n    {','''    Result process(Job& job, const day35trace::JobInfo& traceJob)
    {
        day35trace::Span tracePrepare(day35trace::JournalPrepare,
            traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job);''')
    x=replace(x,'        std::size_t offset;\n','        tracePrepare.finish();\n        std::size_t offset;\n')
    x=replace(x,'        if (bytes.size() > config.maxBytes - offset)\n        {','''        if (bytes.size() > config.maxBytes - offset)
        {
            day35trace::Span traceCompact(day35trace::JournalCompact,
                traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job);''')
    x=replace(x,'''        if (!writeAll(journal.get(), bytes, offset) ||
            !syncFile(journal.get()))''','''        if (![&]() {
                day35trace::Span traceWrite(day35trace::JournalWrite,
                    traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job);
                return writeAll(journal.get(), bytes, offset);
            }() ||
            ![&]() {
                day35trace::Span traceSync(day35trace::JournalSync,
                    traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job);
                return syncFile(journal.get());
            }())''')
    x=replace(x,'''        published.store(std::move(next), std::memory_order_release);
        {''','''        day35trace::Span tracePublish(day35trace::JournalPublish,
            traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job);
        published.store(std::move(next), std::memory_order_release);
        {''')
    x=replace(x,'    void deliver(Job job, Result result) noexcept\n    {','''    void deliver(Job job, Result result, day35trace::JobInfo traceJob) noexcept
    {
        day35trace::jobOutcome(traceJob, result ? 0 : 1 + static_cast<std::uint64_t>(result.error()));
        const auto tracePosted = day35trace::stamp().wall;
        const auto traceIndex = traceJob.index;''')
    x=replace(x,'''                 result,
                 charge]() mutable
                {
                    try''','''                 result,
                 charge, traceIndex, tracePosted]() mutable
                {
                    const auto traceJob = day35trace::jobInfo(traceIndex);
                    day35trace::waitRow(day35trace::JournalDeliveryQueue, traceJob, tracePosted);
                    day35trace::Span traceDeliver(day35trace::JournalDeliver,
                        traceJob.transaction, traceJob.revision, traceJob.journal, traceJob.job,
                        result ? 0 : 1 + static_cast<std::uint64_t>(result.error()));
                    try''')
    x=replace(x,'            Job job;\n','            Job job;\n            day35trace::JobInfo traceJob;\n')
    x=replace(x,'''                    queue.pop_front();
                    preferReclaim''','''                    queue.pop_front();
                    traceJob = traceLinks.pop();
                    preferReclaim''')
    x=replace(x,'            Result result = std::unexpected(Error::Capacity);\n','''            day35trace::waitRow(day35trace::JournalQueue, traceJob, traceJob.enqueue);
            Result result = std::unexpected(Error::Capacity);
''')
    x=replace(x,'                result = process(job);','                result = process(job, traceJob);')
    x=replace(x,'            deliver(std::move(job), result);','            deliver(std::move(job), result, traceJob);')
    x=replace(x,'''            counts.writerStopped = true;
        }''','''            counts.writerStopped = true;
            day35trace::journalClosed(traceJournal, counts.conflicts,
                counts.rejected, counts.ioFailures);
        }''')
    x=replace(x,'    std::deque<Job> queue;\n','''    std::deque<Job> queue;
    // Private diagnostic linkage only; Job layout/admission charge is unchanged.
    std::uint64_t traceJournal{};
    day35trace::QueueLinks traceLinks;
''')
    x=replace(x,'''{
    m_state->writer = std::thread([state = m_state] { state->run(); }''','''{
    m_state->traceJournal = day35trace::registerJournal(
        this, m_state.get(), m_state->config.directory.native(),
        m_state->config.maxPending);
    m_state->writer = std::thread([state = m_state] { state->run(); }''')
    x=replace(x,'''    ++state->counts.pending;
    state->counts.pendingBytes += charge;''','''    state->traceLinks.push(state->traceJournal, expectedRevision);
    ++state->counts.pending;
    state->counts.pendingBytes += charge;''')
    for field in ["conflicts", "ioFailures"]:
        x=replace(x, "        ++counts."+field+";",
            "        ++counts."+field+";\n        day35trace::journalIncrement(traceJournal, "+("0" if field=="conflicts" else "2")+");")
    x=replace(x,"        ++state->counts.rejected;",
        "        ++state->counts.rejected;\n        day35trace::journalIncrement(state->traceJournal, 1);",count=2)
    return x
def instrument_authority(original):
    x=replace(original,'#include "lobby/LobbyAuthority.h"','#include "lobby/LobbyAuthority.h"\n#include "trace.h"')
    x=replace(x,'    struct Batch\n    {\n','    struct Batch\n    {\n        std::uint64_t traceTransaction{};\n')
    x=replace(x,'''    try
    {
        writing = true;''','''    try
    {
        if (!batch->traceTransaction)
            batch->traceTransaction = day35trace::newTransaction();
        day35trace::Context traceContext(batch->traceTransaction);
        day35trace::Span traceAdmit(day35trace::AhAdmit,
            batch->traceTransaction, batch->snapshot->revision);
        day35trace::point(day35trace::AhStore, batch->traceTransaction,
            batch->snapshot->revision,
            reinterpret_cast<std::uintptr_t>(store.get()),
            (std::uint64_t(batch->bootstrap) << 1) | std::uint64_t(batch->roomTurn));
        writing = true;''')
    x=replace(x,'''            {
                self->writing = false;''','''            {
                day35trace::Context traceContext(batch->traceTransaction);
                day35trace::Span traceCallback(day35trace::AhCallback,
                    batch->traceTransaction, batch->snapshot->revision);
                day35trace::point(day35trace::AhOutcome, batch->traceTransaction,
                    batch->snapshot->revision, result ? 0 : 1 + static_cast<std::uint64_t>(result.error()),
                    result ? *result : 0);
                self->writing = false;''')
    x=replace(x,'''                    self->notifyPublication();
                    logRoomPublications(batch->roomEvents);''','''                    day35trace::point(day35trace::AhAfterCanonicalSchedule,
                        batch->traceTransaction, batch->snapshot->revision,
                        batch->scheduled.size());
                    self->notifyPublication();
                    logRoomPublications(batch->roomEvents);''')
    x=replace(x,'''                self->pump();
            }
        );
        if (!accepted)''','''                traceCallback.finish();
                day35trace::Span traceCallbackTail(day35trace::AhCallbackTail,
                    batch->traceTransaction, batch->snapshot->revision);
                self->pump();
            }
        );
        traceAdmit.finish();
        day35trace::point(day35trace::AhOutcome, batch->traceTransaction,
            batch->snapshot->revision, accepted ? 100 : 101);
        if (!accepted)''')
    x=replace(x,'''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        const auto maintenanceThrough''','''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        const auto traceTransaction = day35trace::newTransaction();
        day35trace::Context traceContext(traceTransaction);
        day35trace::Span traceWhole(day35trace::AhWhole, traceTransaction);
        day35trace::Span tracePhase;
        day35trace::point(day35trace::AhShape, traceTransaction, 0, jobs.size(), 0);
        const auto maintenanceThrough''')
    x=replace(x,'''            std::unique_ptr<WorkingState> candidate;
            std::vector<RoomDirectoryCommand> roomChanges;''','''            traceWhole.revision = source->revision;
            day35trace::point(day35trace::AhMode, traceTransaction,
                source->revision, roomOnly, tick);
            std::unique_ptr<WorkingState> candidate;
            std::vector<RoomDirectoryCommand> roomChanges;
            tracePhase.start(day35trace::AhWorking, traceTransaction, source->revision);''')
    x=replace(x,'            auto& changes = roomOnly ? roomChanges','            tracePhase.finish();\n            auto& changes = roomOnly ? roomChanges')
    x=replace(x,'''            for (std::size_t index = 0; index < jobs.size(); ++index)
            {''','''            tracePhase.start(day35trace::AhBuilders, traceTransaction, source->revision);
            for (std::size_t index = 0; index < jobs.size(); ++index)
            {''')
    x=replace(x,'''            std::vector<ScheduledAdmission> scheduled;
            std::vector<RoomIdentity> blocked;''','''            tracePhase.finish();
            tracePhase.start(day35trace::AhAdvanceCutoffs, traceTransaction, source->revision);
            std::vector<ScheduledAdmission> scheduled;
            std::vector<RoomIdentity> blocked;''')
    x=replace(x,'''            if (!roomOnly)
                reconcileTransports(*candidate, registry);''','''            tracePhase.finish();
            day35trace::point(day35trace::AhShape, traceTransaction,
                source->revision, jobs.size(), changes.size());
            day35trace::point(day35trace::AhScheduled, traceTransaction,
                source->revision, scheduled.size(), blocked.size());
            if (!roomOnly)
                reconcileTransports(*candidate, registry);''')
    x=replace(x,'''            if (roomOnly)
            {
                next = freezeRooms(''','''            tracePhase.start(day35trace::AhFreeze, traceTransaction, source->revision);
            if (roomOnly)
            {
                next = freezeRooms(''')
    x=replace(x,'                mutations = roomDirectoryCandidate->mutations();','''                tracePhase.finish();
                tracePhase.start(day35trace::AhEncode, traceTransaction, source->revision);
                mutations = roomDirectoryCandidate->mutations();''')
    x=replace(x,'                mutations = encode(frozenView, candidate.get());','''                tracePhase.finish();
                tracePhase.start(day35trace::AhEncode, traceTransaction, source->revision);
                mutations = encode(frozenView, candidate.get());''')
    x=replace(x,'''            auto batch = std::make_shared<Batch>();
            batch->snapshot = next;''','''            tracePhase.finish();
            auto batch = std::make_shared<Batch>();
            batch->traceTransaction = traceTransaction;
            batch->snapshot = next;''')
    x=replace(x,'            admit(std::move(batch), std::move(mutations));\n        }\n        catch (const std::overflow_error&)','''            traceWhole.arg = 1;
            admit(std::move(batch), std::move(mutations));\n        }\n        catch (const std::overflow_error&)''')
    for kind,code in [('const std::overflow_error&',2),('const std::bad_alloc&',3),('...',4)]:
        x=replace(x,'        catch ('+kind+')\n        {\n            closeSlots(slots);',
            '        catch ('+kind+')\n        {\n            tracePhase.finish(); traceWhole.arg = '+str(code)+';\n            closeSlots(slots);')
    return x
sources={}
patch=[]
for path,out,fn in [
    ("services/lobby/src/LobbyAuthority.cpp","LobbyAuthority.trace.cpp",instrument_authority),
    ("shared/src/persistence/AtomicJournal.cpp","AtomicJournal.trace.cpp",instrument_journal)]:
    original=(root/path).read_text(); changed=fn(original)
    (cache/out).write_text(changed)
    patch.extend(difflib.unified_diff(original.splitlines(True),changed.splitlines(True),
        fromfile=path,tofile=str(cache/out)))
    sources[path]={"sha256":hashlib.sha256(original.encode()).hexdigest(),
                  "instrumented":out,"instrumented_sha256":hashlib.sha256(changed.encode()).hexdigest()}
(cache/"instrumentation.patch").write_text("".join(patch))
commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()
(cache/"source-manifest.json").write_text(json.dumps({"commit":commit,"sources":sources,
    "allowed_tracked_source_delta":[],"status":"prepare-only-not-built"},indent=2)+"\n")
print(json.dumps(sources,indent=2))
