from pathlib import Path
import hashlib,json
c=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/receipt-visit-causal');out=c/'validation-20261105-221354';ep=out/'evidence.json';e=json.loads(ep.read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();before=sha(ep)
assert e['state']=='REFERENCE_TWO_CAUSAL_FAILS_ENABLED_PASS_NO_FORMAL_ARTIFACT_WRITES'
dsos={p:v for row in e['links'] for p,v in row['dsos'].items()};assert all(sha(p)==v for p,v in dsos.items())
observed=e['actual_compilations'][0];assert observed['source'].endswith('RoomCoordinatorTest.observed.cpp')
assert all(observed['object'] in row['argv'] for row in e['links'])
headers=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomJobIndex.h']
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');header_shas={name:sha(r/name) for name in headers}
for row in e['actual_compilations']:
 assert all(row['actual_dependencies'][str(r/name)]==v for name,v in header_shas.items())
summary={'status':'DERIVED_READ_ONLY_CAUSAL_AUDIT','original_evidence_sha':before,'source_no_changes':e['source_stable'],'formal_artifacts_no_changes':e['formal_artifacts_stable'],'fresh_private_tus':len(e['actual_compilations']),'actual_private_objects':[{'source':row['source'],'source_sha':row['source_sha'],'object_sha':row['object_sha'],'dep_sha':row['dep_sha'],'actual_dependency_count':len(row['actual_dependencies'])} for row in e['actual_compilations']],'header_shas_in_all_actual_deps':header_shas,'same_observed_test_object':observed['object_sha'],'explicit_dso_prepost_stable_count':len(dsos),'formal_artifact_input_count':len(e['formal_before']),'fd':[e['fd_before'],e['fd_after']],'threads':[e['threads_before'],e['threads_after']],'forced':e['forced'],'all_child_and_processgroups_gone':all(x['pid_gone'] and x['group_gone'] for x in e['commands']),'live_owned_elfs':e['live_owned_elfs'],'results':{k:{'cases_run':v['cases_run'],'cases_passed':v['cases_passed'],'failure_count':v['failure_count'],'properties':v['properties']} for k,v in e['results'].items()},'scope':'Real3noOpWAL canonical ACKs same-case causal receipt-loop proof, not throughput/P99/SLO.'}
assert sha(ep)==before
(out/'cold-audit.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2));print('COLD_AUDIT_SHA',sha(out/'cold-audit.json'))