from pathlib import Path
import json,hashlib,xml.etree.ElementTree as ET,math,importlib.util
root=Path.cwd();base=root/'.cache/day34-migration';c=base/'real-count1000-20261103-232350';f=base/'real-fault-matrix-20261103-232031'
count=json.loads((c/'report.json').read_text());fault=json.loads((f/'report.json').read_text());timeline=json.loads((f/'phase-timeline.json').read_text());tree=ET.parse(f/'phase-timeline.svg')
rows=count['migration_cases'];assert len(rows)==452 and all(r['passed'] for r in rows)
assert len({r['room'] for r in rows})==len({r['incarnation'] for r in rows})==452
assert count['not_run_room_count']==548 and count['full_count_gate'] is False and count['passed'] is False
cases=fault['phase_crash']['cases'];assert len(cases)==12
assert {(x['phase'],x['victim']) for x in cases}=={(p,v) for p in ('PREPARING','FROZEN','TRANSFERRED','COMMITTED') for v in ('source','target','coordinator')}
assert all(x['passed'] and x['first_recovery_tick']>x['recovery_anchor_tick'] and x['recovery_ms']<=10000 for x in cases)
assert len(timeline['rows'])==12
for row,case in zip(timeline['rows'],cases):
    assert row['requested_phase']==case['phase'] and row['victim']==case['victim']
    assert row['observations']==case['observations']
    assert row['kill_started_at_ns']==case['kill_started_at_ns'] and row['recovered_at_ns']==case['recovered_at_ns']
    assert row['recovery_phase']==case['recovered']['phase']
    assert all(type(o['observed_at_ns']) is int for o in row['observations'])
text=''.join(tree.getroot().itertext());assert '10s' in text and text.count('恢复 ')==12
assert 'observer RPC decode completion' in timeline['timestamp_semantics']
assert len(fault['replay_verified'])==13
artifact_checks=[]
for entry in fault['replay_verified']:
    path=Path(fault['replay_directory'])/entry['file'];verify=path.parent/entry['verification']
    assert hashlib.sha256(path.read_bytes()).hexdigest()==entry['sha256']
    assert hashlib.sha256(verify.read_bytes()).hexdigest()==entry['verification_sha256']
    artifact_checks.append(dict(room=entry['room'],ticks=entry['ticks'],sha256_verified=True))
late=fault['late_reply'];assert late['partitioned_old_owner_real_execute_succeeded'] and late['canonical_history_verified_after_cleanup'] and late['old_execute_rejected']==1 and late['repeated_committed_start'] and late['held_ms']<950
assert fault['full_count_gate'] is False and fault['day34_hard_acceptance_complete'] is False
for report in (count,fault):
    assert report['forced_kills']==0 and report['parent_fd_baseline']==report['parent_fd_final']==5
    assert report['remaining_owned_pids']==[] and report['cluster_cleaned']
values=sorted(row['migration_latency_ms'] for row in rows)
result=dict(audit='read-only existing evidence; no business execution',
    count=dict(passed=False,actual_completed_distinct_rooms=452,not_run=548,
        completed_prefix_p99_ms=values[math.ceil(len(values)*.99)-1],prefix_is_not_full_gate=True,
        failure_stage='second proactive TOKEN renewal; login returned public ERR_UNAVAILABLE1005 in126ms',
        expiry_is_not_cause='prior renewed JWT expiry15:32:54; failed renewal15:31:55; about59s remained',
        in_room_renewal_verified=count['in_room_renewal_verified'],completed_token_renewals=count['token_renewal_count'],
        global_offline_replay_missing=True,global_P99_gate_not_reached=True,pids_joined=6,forced_kills=0,parent_fd='5->5',storage_pool_checked_out=0,storage_pool_closed=True),
    fault=dict(passed=True,exact_phase_victim_pairs=12,max_recovery_ms=max(ca['recovery_ms'] for ca in cases),
        original_and_independent_histories=13,replay_artifact_hashes_rechecked=artifact_checks,
        timeline_xml_parsed=True,timeline_rows_match_actual_samples=True,timeline_numeric_labels=12,
        timestamp_semantics=timeline['timestamp_semantics'],late_reply_held_ms=late['held_ms'],
        partition_old_cache_compute_allowed=True,canonical_stale_reply_no_rollback_verified_by_history=True,
        direct_central_private_apply_API_absent=True,healed_old_cache_execute_conflict=True,
        repeated_commit_stable=True,full_day34_complete=False,pids_joined=sum(map(len,fault['owned_child_pids'].values())),
        forced_kills=0,parent_fd='5->5'),
    overclaim_risks=['452 completed rows do not prove1000-room count or its P99; no count-run offline replay reached',
        'During partition old worker isolated computation succeeds by design; central ownership/history is fenced',
        'No network API injects a private Apply; stale proposal path is real delayed Coordinator callback, not arbitrary private Apply fuzzing',
        'Visible timeline phases are observer samples; missing phases and internal commit instants are not reconstructed'])
cairo=importlib.util.find_spec('cairosvg')
if cairo:
    import cairosvg
    preview=base/'read-only-fault-timeline-preview.png'
    cairosvg.svg2png(url=str(f/'phase-timeline.svg'),write_to=str(preview))
    result['svg_render']=dict(rendered=True,path=str(preview),engine='installed cairosvg')
else:result['svg_render']=dict(rendered=False,gap='No installed lightweight SVG renderer; XML and numeric content audited only')
out=base/'read-only-count452-fault12-audit.json';out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(dict(audit=str(out),count=result['count'],fault_summary={k:v for k,v in result['fault'].items() if k!='replay_artifact_hashes_rechecked'},svg_render=result['svg_render']),ensure_ascii=False))