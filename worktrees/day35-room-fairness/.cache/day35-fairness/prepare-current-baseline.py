from pathlib import Path
p=Path('.cache/day35-fairness/run-native-baseline.py')
s=p.read_text()
s=s.replace("built=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');base='377c1e9733df4b5a85838c27843688b4912dc792'", "built=root;base='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89'")
s=s.replace("('native-baseline-'+time.strftime", "('current-native-baseline-'+time.strftime")
s=s.replace("native source differs from377; refusing existing libs", "native source differs from69a3d25; refusing existing libs")
s=s.replace("('day34_built_source',built)", "('day35_built_source',built)")
s=s.replace("raise SystemExit(0 if evidence['expected_structural_red_observed'] else 1)", "raise SystemExit(0 if evidence['native_pid_gone'] and evidence['linked_libraries_unchanged'] and evidence['native_sources_unchanged'] and not evidence.get('forced_termination') and rc in (0,2) and result.get('ran')==1 and result.get('closed')==1 and result.get('fd_before')==result.get('fd_after') else 1)")
s=s.replace("normal_debug_ubsan_flags=opts['CXX_FLAGS']", "normal_debug_ubsan_flags=opts['CXX_FLAGS'],diagnostic_pulses_coalesce=True,automatic_due_slo=False")
Path('.cache/day35-fairness/run-current-native-baseline.py').write_text(s)
p=Path('/home/wzt/ArenaServer/.cache/64day-progress.json')
import json,time
x=json.loads(p.read_text());a=x['active_work']
a['current_branch_commit']='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89'
a['worker_slice'].update(status='production cb0 committed; deterministic fixture69a3 committed; final normal/ASan+UBSan+LSan/TSan27 eachPASS',tsan_status='27/27PASS; no suppression, no preload, fullyinstrumented29actualTUs',tsan_passed=27,asan_passed=27,final_triple_evidence='.cache/day35-worker/fixture-final-20261104-195857/evidence.json',fixture_commit='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89')
a['scheduler_slice'].update(status='committed d031; actual REDs fixed; fresh normal96PASS +3realRoomsmokes; test snapshot lifetimeUAF confirmed ASan and corrected',commit='d031e092f1de1c0703c1fd9f1367901d3323cfa9',source_frozen=False,asan_lifetime_red='.cache/day35-integration/coordinator-asan-red-20261104-182552/old-case.log',normal_final='.cache/day35-integration/normal-20261104-194751/evidence.json',coordinator_asan='18/19PASS; RetiredHistoryIdleDiagnostic450cleanup4s fails; no memory diagnostics, throughput diagnosis in progress')
a['scheduler_slice'].pop('suspected_cause',None)
a['normal_component_snapshot'].update(evidence='.cache/day35-integration/normal-20261104-194751/evidence.json',tests_passed=96,real_room_smoke_cases=3,limitations='final scheduler/Workerproduction; precedes testonly69a fixture, separately normal/SANWorker27 reverified; not fullDay35 orSLO')
a['graph_checkpoint']='.cache/day35-integration/graph-preflight-d031e09.json'
a['pending']=['diagnose ASan450retiredcleanup4s throughput without weakening threshold','measure actual1000-room baseline after committed changes','full-history replay capacity under sustained20Hz','actual mailbox100k offered hot+1000normal realcanonicalACK P99<=10ms withall due ticks andboundedmemory','full ordinary acceptance at finalDay35 source']
a['status']='Day35partial: boundedfairWorker andabsoluteAuthorityscheduler committed; Worker27normal/ASan/TSanPASS; integrated96+3smokePASS; fullDay35/SLO unaccepted'
x['graph_status']='failed/pending: strict synchronization preflight atclean d031 stillfails LobbyAuthority.cpp; originalb519 graph/config preserved; temporarydiagnostic source active, no current graph claim'
x['last_goal_turn_classification']='progress: d031 and69a committed locally; fixtureUAF confirmed ASan andfixed; latest Worker all27normal/ASan/TSanPASS. CoASan18/19 one4s throughputgateunderdiagnosis. NoDay35completion orSLOclaim; Days36-64remain.'
x['updated_unix_ns']=time.time_ns();p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n')
print('Prepared current native component diagnostic runner; progress updated; no load started')