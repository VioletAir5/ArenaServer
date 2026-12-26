#!/usr/bin/env python3
"""Prepare a private Co-only copy. No compiler/native execution; no helper/product edit."""
import argparse,ast,difflib,hashlib,json,pathlib,re,shutil,subprocess
C=pathlib.Path(__file__).resolve().parent
ap=argparse.ArgumentParser();ap.add_argument('--source-root',type=pathlib.Path,required=True);ap.add_argument('--commit',required=True);ap.add_argument('--out',type=pathlib.Path,required=True);a=ap.parse_args()
R=a.source_root.resolve();O=a.out.resolve();assert not O.exists()
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()==a.commit
assert not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=R,text=True).strip()
p=R/'services/lobby/src/RoomCoordinator.cpp';before=p.read_text();s=before
sha=lambda p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def replace(old,new):
 global s
 assert s.count(old)==1,(old,s.count(old));s=s.replace(old,new)
replace('#include "lobby/RoomCoordinator.h"\n','#include "lobby/RoomCoordinator.h"\n#define DAY35_CO_SOURCE_SHA "'+sha(p)+'"\n#define DAY35_CO_SOURCE_COMMIT "'+a.commit+'"\n#include "co-attribution.h"\n')
replace('    using Token = detail::RoomJobIndex::Token;\n','    using Token = detail::RoomJobIndex::Token;\n    unsigned diagnosticLane() const noexcept\n    {\n        const auto* key = running.find(currentJob);\n        return key ? static_cast<unsigned>(key->lane) : 2;\n    }\n')
replace('    ~State()\n    {\n','    ~State()\n    {\n        diagnostics.dump(counts.rejected, counts.stopped, sizeof(State), sizeof(Action), this, &authority);\n')
replace('    void done(RoomIdentity id, bool success = false)\n','    void done(RoomIdentity id, bool success = false,\n              std::source_location where = std::source_location::current())\n')
replace('        auto key = running.release(currentJob, id);\n        if (!key)\n            return;\n','        auto key = running.release(currentJob, id);\n        if (!key)\n        {\n            ++diagnostics.releaseMiss;\n            return;\n        }\n        const auto diagnosticReleasedLane = static_cast<unsigned>(key->lane);\n')
replace('            ++counts.rejected;\n        }\n    }\n    RoomClient& jobClient()', '            ++counts.rejected;\n            diagnostics.reject(where.line(), diagnosticReleasedLane);\n        }\n        diagnostics.finished(currentJob, success);\n    }\n    RoomClient& jobClient()')
replace('    void rpc(RoomIdentity id, Start start, Completion completion)\n','    void rpc(RoomIdentity id, Start start, Completion completion,\n             std::source_location where = std::source_location::current())\n')
replace('        const auto token = currentJob;\n        auto received =', '        const auto token = currentJob;\n        diagnostics.rpcStart(token, where.line(), diagnosticLane());\n        auto received =')
replace('                    JobScope scope(*self, token);\n                    --self->transports;', '                    JobScope scope(*self, token);\n                    day35co::Scope diagnosticScope(self->diagnostics, self->diagnostics.rpcResult(token, result ? 0u : static_cast<unsigned>(result.error())));\n                    --self->transports;')
replace('        if (!admitted)\n        {\n            --transports;', '        diagnostics.rpcAdmission(token, where.line(), diagnosticLane(), bool(admitted), admitted ? 0u : static_cast<unsigned>(admitted.error()));\n        if (!admitted)\n        {\n            --transports;\n            day35co::Scope diagnosticScope(diagnostics, {4, static_cast<unsigned>(admitted.error()), 0, where.line()});')
replace('    void enqueue(std::shared_ptr<Action> action)\n    {\n','    void enqueue(std::shared_ptr<Action> action, unsigned diagnosticKind = 0,\n                 std::source_location where = std::source_location::current())\n    {\n        diagnostics.actionStart(currentJob, where.line(), diagnosticKind, diagnosticLane());\n')
replace('            JobScope scope(*self, token);\n            completion(ok, status);','            JobScope scope(*self, token);\n            day35co::Scope diagnosticScope(self->diagnostics, self->diagnostics.actionResult(token, ok, static_cast<unsigned>(status)));\n            completion(ok, status);')
replace('                    self->writing = false;\n                    const auto status =', '                    self->writing = false;\n                    self->diagnostics.authority(false, bool(batch->front()->build), bool(result), result ? 0u : 1u + static_cast<unsigned>(result.error()));\n                    const auto status =')
replace('        if (!submitted)\n        {\n            writing = false;', '        diagnostics.authority(true, roomOnly, bool(submitted), submitted ? 0u : 1u + static_cast<unsigned>(submitted.error()));\n        if (!submitted)\n        {\n            writing = false;')
start=s.index('    void change(\n');end=s.index('    void probeNodes()',start);part=s[start:end]
needle='        const auto id = route.identity;\n';assert part.count(needle)==1;part=part.replace(needle,needle+'        const unsigned diagnosticKind = std::holds_alternative<RoomPruneReceipts>(command) ? 1u : 2u;\n');needle='        enqueue(std::move(action));';assert part.count(needle)==1;part=part.replace(needle,'        enqueue(std::move(action), diagnosticKind);');s=s[:start]+part+s[end:]
replace('    Stats counts;\n','    Stats counts;\n    day35co::Diagnostics diagnostics;\n')
# No Action field/capture is changed. New metadata uses owner-only state and stack scopes.
def action(text):
 x=text.index('    struct Action\n');return text[x:text.index('    struct Admin',x)]
assert action(s)==action(before)
assert len(s.splitlines())<65536
O.mkdir(parents=True);shutil.copyfile(C/'co-attribution.h',O/'co-attribution.h');(O/'RoomCoordinator.trace.cpp').write_text(s)
oldlines=before.splitlines();newlines=s.splitlines();mapping={}
for b in difflib.SequenceMatcher(None,oldlines,newlines,autojunk=False).get_matching_blocks():
 for i in range(b.size):mapping[str(b.b+i+1)]=b.a+i+1
(O/'instrumentation.patch').write_text(''.join(difflib.unified_diff(before.splitlines(keepends=True),s.splitlines(keepends=True),fromfile=str(p),tofile=str(O/'RoomCoordinator.trace.cpp'))))
manifest={'status':'PREPARED_NOT_BUILT_NOT_RUN','source_commit':a.commit,'source':str(p),'source_sha256':sha(p),'private_source_sha256':sha(O/'RoomCoordinator.trace.cpp'),'header_sha256':sha(O/'co-attribution.h'),'generator_sha256':sha(__file__),'Action_definition_byte_identical':True,'public_headers_edited':False,'existing_RPC_and_Action_wrapper_capture_lists_unchanged':True,'new_done_RPC_enqueue_private_args':'default std::source_location anddiagnosticonlykind, no publicAPI','source_location_line_mapping_new_to_actual_source':mapping,'native_build_or_run':False,'activation_note':'Thispreviewtargetsactualsourcecommit only. Regeneratefromthenewcleancommittedcanonicalprunefix beforev7activation; noformalhelperupdated.'}
(O/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps({k:v for k,v in manifest.items()if k!='source_location_line_mapping_new_to_actual_source'}))
