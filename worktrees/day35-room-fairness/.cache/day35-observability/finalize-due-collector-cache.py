from pathlib import Path
import re,json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/due-cohort-collector'
header=out/'DueCohortCollector.candidate.h'
text=header.read_text()
text=text.replace('static_assert(expected <= std::numeric_limits<std::uint64_t>::max() - 63);',
                  'static_assert(expected <= std::numeric_limits<std::size_t>::max() - 63);')
# clang-format currently splits this static_assert across lines; replace by regex too.
text=re.sub(r'static_assert\(\s*expected <= std::numeric_limits<std::uint64_t>::max\(\) - 63\s*\);',
            'static_assert(expected <= std::numeric_limits<std::size_t>::max() - 63);',text)
text=text.replace('now >= start || !elapsed', 'now < warmupStart_ || now >= start || !elapsed')
header.write_text(text)
test=out/'DueCohortCollectorTest.candidate.cpp'
text=test.read_text().replace('#include <cassert>\n','')
text=text.replace('using H = C::Histogram;', 'using H = C::Histogram;\nvoid check(bool condition) noexcept { if (!condition) std::abort(); }')
text=re.sub(r'\bassert\(', 'check(',text)
test.write_text(text)
for path in [header,test]:
    proc=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
        '--assume-filename='+str(root/'tests/lobby'/path.name)],input=path.read_text(),text=True,capture_output=True,check=True)
    path.write_text(proc.stdout)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
plan=json.loads((out/'plan.json').read_text())
plan['actual_source_head']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
plan['actual_source_status']=subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).splitlines()
plan['candidates']={p.name:sha(p) for p in [header,test]}
plan['memory_formula']['rows']='R*sizeof(Row); expected GCC15 LP64 Row64B =>64000B, sizeof still uncompiled/unverified'
plan['memory_formula']['total']='150000 +1000*sizeof(Row)+992+O(1); expected~214992B+fixed fields, NOT measured RSS and not Worker/WAL/replay capacity proof'
plan['gaps'][1]='Re-pin final Root-approved committed clean Fairness HEAD and exact four source SHA after all normal integration; currently66a actualsourceSHA pinned.'
plan['candidate_test_cases'].append('Standalone checks use explicit aborting check(), not assert/NDEBUG; no Release test disabling.')
plan['runner_requirements']=[
'Use actual one Authority instance; install callback before first io pump, establish collector pointer/storage beforehand, no restart/address reuse.',
'Original real warmupStart captured once before real warmup; every expected normal room must ACK by original10s. Choose T0<=warmupStart+10s and complete arm beforeT0; no extending or reanchoring a late run.',
'Caller must enforce the unchanged original absolute completion/teardown guards; collector never lengthens them. Reaching cohort complete does not authorize discarding unrelated owed due.',
'Run unmodified automatic scheduler and actual hot100k workload beyondT1 until target closure or originaldeadlineFAIL; finalize only after normal physical shutdown/callback drain and final observationFailures read.',
'Any callback must remain owner-only and no allocation/I/O; setup lambda/storage can allocate before measurement. Do not concurrently read mutable collector fields from the main/driver thread.',
'One isolated unit candidate can compile with actualnormalflags and requiredinclude/generated deps after Root releases window. It is not attached to CMake/product, no1.2M event simulation.',
]
plan['preparation_tool_error']='Initial clang-format-14 invocation pointed at nonexistent worktree .clang-format and failed before candidate write; corrected to actual /home/wzt/ArenaServer/.clang-format. No build/test/runtime invoked.'
plan['format']='clang-format14 applied to cache candidates with main project .clang-format; no product file edited.'
(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
runtime=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime')
summary=runtime/'.cache/archive-service/export-callers/final-process-snapshot.json'
data=json.loads(summary.read_text())
data['graph']='Root owns graph synchronization. Previous a7 strict preflight failed/last valid b519 retained; child makes no new graph-current claim.'
data['process_replay_validation']={'durable_final_tick':404,'replay_checksums_verified':404,
'live_and_replay_final_checksum':'11768802231683995514','real_postgres_settlement_ack':True,
'source_commit':'ea5f0c4c9ecb5071e74e8e01b26fcbadbc6e6cdc'}
summary.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
baseline=runtime/'.cache/archive-component-baseline'
p=json.loads((baseline/'plan.json').read_text())
p['future_fairness_source_review']={'head':plan['actual_source_head'],'owned_api_sha256':plan['actual_source_sha256'],
'authority_callback':'Config.onAutoAck exists and defaults empty; manual2s helper deliberately leaves it nil.',
'observation_failure_stats':'Stats.autoAckObservationFailures added; if separately logged treat as diagnostic only, not automatic cohort sample count.',
'helper_status':'existing native-stage3-manual2s.cpp bytes unchanged; no histogram/automatic cohort retrofit; P99 unavailable.',
'run_gate':'Re-pin final clean committed Root approved Fairness source archive before any Release build; currentruntime proof/nativeobjects froma7/ea5 are NOT currentFairness Release build proof.',
'final_source_commit_required':True}
(baseline/'plan.json').write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n')
p=json.loads((baseline/'build-audit-workflow.json').read_text())
p['fairness_adapter_review']=json.loads((baseline/'plan.json').read_text())['future_fairness_source_review']
p['no_execution']=True
(baseline/'build-audit-workflow.json').write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'collector_cache':str(out),'candidate_sha':plan['candidates'],
'line_counts':{p.name:len(p.read_text().splitlines()) for p in [header,test]},
'head':plan['actual_source_head'],'source_clean':not plan['actual_source_status'],
'manual2s_helper_sha_unchanged':sha(baseline/'native-stage3-manual2s.cpp'),
'no_build_no_test_no_native':True},indent=2))
