from pathlib import Path
import json,hashlib,difflib
c=Path(__file__).resolve().parent;r=c.parents[1];parent=c/'release66-20261106-005457'
e=json.loads((parent/'evidence.json').read_text());rooms=json.loads((parent/'measurement/offline-wal-rooms.json').read_text())
summary={'classification':'diagnostic counter target unmet, graceful physical close proved','helper_ran':1,'helper_exit_code':2,'python_runner_requested_exit_code':2,'observed_powershell_tool_exit_code':1,'why_nonzero':'38153/40000 expected dues remained unacknowledged at the2s snapshot; not a compile/assert/crash failure','unexpected_crash':False,'forced_termination':False,'close_proven':True,'pid_gone':True,'expected_due':40000,'acknowledged_at_capture':1847,'unacknowledged_at_capture':38153,'measurement_physical_equals_logical':True,'captured_revision':871,'final_wal_revision':e['wal_audit']['final_revision'],'final_total_physical_ticks':sum(v['physical'] for v in rooms),'late_shutdown_ack_not_backfilled':True,'final_canonical_inbox':sum(v['inbox'] for v in rooms),'physical_work_queues_zero_does_not_mean_canonical_inbox_empty':True,'fd_before':4,'fd_after':4,'threads_before':1,'threads_after':1,'p99_ms':None,'formal_slo_acceptance':False,'raw_result':e['result'],'scope':'oneIO1000normal manual40pulses2s; no hot/no canonicalACK histogram'}
(parent/'terminal-summary.json').write_text(json.dumps(summary,indent=2))
source=(c/'native-release66-manual2s.cpp').read_bytes();assert source.count(b'co.maxInflight=16;')==1
candidate=source.replace(b'co.maxInflight=16;',b'co.maxInflight=128;',1)
(c/'native-release66-co128-manual2s.cpp').write_bytes(candidate)
assert candidate.replace(b'co.maxInflight=128;',b'co.maxInflight=16;',1)==source
(c/'co128-only.diff').write_text(''.join(difflib.unified_diff(source.decode().splitlines(True),candidate.decode().splitlines(True),fromfile='Co16',tofile='Co128')))
header=r/'services/lobby/include/lobby/RoomCoordinator.h';svc=r/'services/lobby/src/LobbyService.cpp';main=r/'services/lobby/app/main.cpp';directory=r/'services/lobby/include/lobby/RoomDirectory.h'
assert 'std::size_t maxInflight{128};' in header.read_text()
function=svc.read_text().split('coordinatorConfig(const LobbyService::Config& config)',1)[1].split('return result;',1)[0]
assert 'maxInflight' not in function and 'maxInflight' not in main.read_text()
proof={'source_commit':e['source_commit'],'production_coordinator_maxInflight':128,'constructor_source':str(header),'service_mapping_source':str(svc),'app_source':str(main),'source_sha':{str(p.relative_to(r)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [header,svc,main,directory]},'service_does_not_override_maxInflight':True,'only_parameter_difference':'co.maxInflight=16 ->128','helper_sha_before':hashlib.sha256(source).hexdigest(),'helper_sha_after':hashlib.sha256(candidate).hexdigest(),'reverse_patch_exact':True,'other_settings_unchanged':True,'current_helper_maxBatch':128,'production_service_default_maxBatch':64,'full_service_configuration_parity_claimed':False,'baseline_parent':str(parent),'no_native_executed_for_co128':True}
(c/'co128-plan.json').write_text(json.dumps(proof,indent=2));print(json.dumps(proof,indent=2))