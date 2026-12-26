#!/usr/bin/env python3
"""Generate cache-only ACK diagnostics; stripping insertion blocks restores source bytes."""
from pathlib import Path
import hashlib, json, re, subprocess, difflib
ROOT = Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE = Path(__file__).resolve().parent
COMMIT = '4d47b622a4c196221d6cfcce172e9095d4a0d26c'
HEADER = CACHE / 'AckBatchCounts.private.h'
def sha(value): return hashlib.sha256(value).hexdigest()
def block(name, code):
    return '/* ACK-DIAG-BEGIN:' + name + ' */' + code + '/* ACK-DIAG-END:' + name + ' */'
def before(s, anchor, name, code):
    assert s.count(anchor) == 1, (name, s.count(anchor))
    return s.replace(anchor, block(name, code) + anchor, 1)
def after(s, anchor, name, code):
    assert s.count(anchor) == 1, (name, s.count(anchor))
    return s.replace(anchor, anchor + block(name, code), 1)
# Includes can occur many times; inject before the first include explicitly.
def common(s, kind, state):
    at=s.index('#include ')
    s=s[:at]+block(kind+'-include','\n#include "'+str(HEADER)+'"\n')+s[at:]
    return after(s,state+'\n{',kind+'-counts','\n    ack_batch_diag::'+kind+' diagAck;\n')

def authority(s):
    s=common(s,'Ah','struct LobbyAuthority::State : std::enable_shared_from_this<State>')
    s=after(s,'    struct Batch\n    {','AH-batch-scalars','\n        std::size_t diagClass{2}, diagCommands{0}, diagTicks{0}, diagApplies{0};\n')
    s=after(s,'            batch->jobs = jobs;','AH-final-shape',r"""
            // Closed request family, independent of fast/full implementation mode.
            batch->diagClass = jobs.empty() ? 3 : ingressBatch ? 0
                : std::all_of(jobs.begin(), jobs.end(), [](const auto& job) {
                    return bool(job->roomBuilder); }) ? 1 : 2;
            batch->diagCommands = changes.size();
            for (const auto& command : changes)
            {
                if (const auto* accepted = std::get_if<RoomAccept>(&command))
                    batch->diagTicks += accepted->operation.kind == RoomIngressKind::Tick;
                batch->diagApplies += std::holds_alternative<RoomApply>(command);
            }
""")
    s=before(s,'                    if (!self->completeScheduling(','AH-success-ACK',r"""
                    self->diagAck.ack(batch->diagClass, batch->jobs.size(),
                        batch->diagCommands, batch->diagTicks, batch->diagApplies);
""")
    for name,anchor in [('AH-no-store','        if (!store)\n        {'),('AH-closed','        if (store->stats().closed && recovered)\n        {')]:
        s=after(s,anchor,name+'-unlock-open','\n            {\n')
        # Scope exact original lines separately for the two matching stop blocks.
        start=s.index(anchor); pos=s.index('            counts.stopped = true;',start)+len('            counts.stopped = true;')
        s=s[:pos]+block(name+'-footer','\n            }\n            diagAck.dump("AH", "OWNER_STOPPED");\n')+s[pos:]
    return s

def coordinator(s):
    s=common(s,'Co','struct RoomCoordinator::State : std::enable_shared_from_this<State>')
    s=after(s,'    struct Submission\n    {','Co-submission-scalars','\n        std::size_t diagLane{0}, diagCommands{0};\n        bool diagCommandsValid{false};\n')
    s=after(s,'        auto batch = std::make_shared<Submission>();','Co-lane','\n        batch->diagLane = selected == &dataActions ? 0 : 1;\n')
    s=before(s,'                Authority::RoomDelta delta;','Co-builder-reset','\n                batch->diagCommandsValid = false;\n')
    s=before(s,'                arena::protocol::Envelope reply;\n                reply.set_msg_id(arena::protocol::MSG_PONG);\n                reply.mutable_pong();\n                delta.reply', 'Co-builder-count','\n                batch->diagCommands = delta.commands.size();\n                batch->diagCommandsValid = true;\n')
    s=after(s,'            mutation = [batch](Work& work, Authority::Capture capture)\n            {','Co-generic-before','\n                const auto diagBefore = work.roomChanges.size();\n                batch->diagCommandsValid = false;\n')
    s=before(s,'                arena::protocol::Envelope reply;\n                reply.set_msg_id(arena::protocol::MSG_PONG);\n                reply.mutable_pong();\n                capture(', 'Co-generic-after',r"""
                const auto diagAfter = work.roomChanges.size();
                if (diagAfter >= diagBefore)
                {
                    batch->diagCommands = diagAfter - diagBefore;
                    batch->diagCommandsValid = true;
                }
""")
    s=before(s,'            for (std::size_t index = 0; index < batch->actions.size();\n                 ++index)\n                try','Co-success-ACK',r"""
            if (batch->committed)
            {
                if (!batch->diagCommandsValid)
                    diagAck.header.flags |= ack_batch_diag::Incomplete;
                // Invalid generic deltas have no command-sum claim.
                diagAck.ack(batch->diagLane, batch->actions.size(),
                    batch->diagCommandsValid ? batch->diagCommands : 0);
            }
""")
    s=before(s,'        std::lock_guard lock(mutex);\n        counts.rpcInflight', 'Co-seal-open','\n        bool diagStopped = false;\n        {\n')
    s=after(s,'        if (counts.stopping && !counts.stopped && !timerPending)\n            arm(true);','Co-seal-footer','\n        diagStopped = counts.stopped;\n        }\n        if (diagStopped)\n            diagAck.dump("Co", "OWNER_STOPPED");\n')
    return s

def worker(s):
    s=common(s,'Worker','struct RoomWorker::State : std::enable_shared_from_this<State>')
    s=after(s,'[self = shared_from_this(), recovery', 'Worker-bootstrap-capture', ', diagCount = count')
    s=before(s,'                        if (!result)\n                            self->recoveryFailed();','Worker-bootstrap-ACK','\n                        if (result)\n                            self->diagAck.ack(6, diagCount, 0);\n')
    s=before(s,'        const bool accepted = journal->commit(','Worker-mutation-count','\n        const auto diagCount = mutations.size();\n')
    s=after(s,'             job,\n             next,\n             candidate,','Worker-job-capture','\n             diagCount,')
    s=after(s,'                    self->values.swap(*candidate);','Worker-success-ACK','\n                    self->diagAck.ack(\n                        ack_batch_diag::workerMethod(job->request.method()),\n                        diagCount, job->operations);\n')
    s=after(s,'            poolStopped.store(true);','Worker-owner-drained','\n            // ACK counters are sealed; physical closure is a separate barrier.\n            diagAck.dump("Worker", "ACK_OWNER_DRAINED");\n')
    return s

assert subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()==COMMIT
files=[('services/lobby/src/LobbyAuthority.cpp','LobbyAuthority.diag.cpp',authority),('services/lobby/src/RoomCoordinator.cpp','RoomCoordinator.diag.cpp',coordinator),('services/room/worker/src/RoomWorker.cpp','RoomWorker.diag.cpp',worker)]
proof=[]
for source,target,transform in files:
    raw=(ROOT/source).read_bytes()
    committed=subprocess.check_output(['git','-C',str(ROOT),'show',COMMIT+':'+source])
    assert raw == committed, 'original source differs from pinned commit: '+source
    original=raw.decode(); derived=transform(original)
    stripped=re.sub(r'/\* ACK-DIAG-BEGIN:([^ ]+) \*/.*?/\* ACK-DIAG-END:\1 \*/','',derived,flags=re.S)
    assert stripped.encode()==raw,source
    (CACHE/(target+'.original')).write_bytes(raw)
    (CACHE/target).write_text(derived)
    (CACHE/(target+'.patch')).write_text(''.join(difflib.unified_diff(original.splitlines(True),derived.splitlines(True),fromfile=source,tofile=target)))
    proof.append({'source':source,'original_sha256':sha(raw),'derived':str(CACHE/target),'derived_sha256':sha(derived.encode()),'inverse_sha256':sha(stripped.encode()),'inverse_byte_equal':True,'insertions':len(re.findall(r'/\* ACK-DIAG-BEGIN:',derived))})
report={'source_commit':COMMIT,'generator_sha256':sha(Path(__file__).read_bytes()),'header_sha256':sha(HEADER.read_bytes()),'files':proof,'compile':None,'run':None,'static_only':True}
(CACHE/'inverse-byte-proof.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
