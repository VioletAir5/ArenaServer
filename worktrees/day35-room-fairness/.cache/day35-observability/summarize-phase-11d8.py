from pathlib import Path
import json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/owner-phase-timing-11d8/profile-20261105-184021'
e=json.loads((out/'evidence.json').read_text())
rows=[]
for p in e['measurement_phase_deltas']:
    rows.append({'phase':p['phase'],'calls':p['calls'],'timed_samples':p['timedSamples'],
        'wall_ms':p['wall_ns']/1e6,'thread_cpu_ms':p['thread_cpu_ns']/1e6,
        'individual_inclusive_owner_cpu_share_percent':e['inclusive_phase_owner_cpu_percent'].get(p['phase']),
        'scope':p['timing_scope']})
r=e['measurement_reason_deltas']
summary={
'status':'ONE terminal valid unscored instrumentation run; due progress FAIL, P99unavailable',
'source_commit':e['source_commit'],'evidence':str(out/'evidence.json'),
'measurement':{'actual_driver_capture_ACK':1032,'expected_offered_opportunities':40000,'missing':38968,
'phase_snapshot_wall_ms':e['measurement_snapshot_wall_ns']/1e6,
'owner_thread_cpu_ms':e['measurement_owner_thread_cpu_ns']/1e6,
'owner_thread_cpu_utilization_percent':100*e['measurement_owner_thread_cpu_ns']/e['measurement_snapshot_wall_ns'],
'phase_post_return_minus_actualdrivercapture_ms':e['post_snapshot_minus_driver_capture_ns']/1e6,
'owner_cpu_snapshots':e['cold_owner_thread_cpu_snapshots'],
'capture_canonical_tick_inbox':978,'final_canonical_tick_inbox':'Not re-parsed in this report; physicalclose does not prove logicalinbox empty.'},
'ten_phase_deltas':rows,'reasons':r,
'eligibility':{'all_calls':628367,'sampled_calls':9818,'sampled_cpu_ms':6.706377,
'no_extrapolation':True,'classified_sum':sum(r[k] for k in [
'eligible.reject.duplicate','eligible.reject.capacity','eligible.reject.retry','eligible.reject.token','eligible.accepted']),
'unclassified_residual':0,'mean_running':r['eligible.running_size_sum']/628367,
'max_running_cumulative_through_post':e['eligible_running_size_max_cumulative_through_post']},
'conclusions':[
'Co.schedule remains the largest measured parent/subparent by owner CPU share37.674%; Co.pass37.968% includes schedule/eligible/flush, never add them.',
'Authority parent full11.940% and room7.354%; actualgate132=maintenance43+accepted89, allotherblockingreasons/nonTyped/noop0. Domain reuse is active, full turns caused by maintenance.',
'Project/metadata/freeze values are inclusive children and project/metadata can occur in both Authoritypaths. Do not sum allphaseCPU or derive a fullcall eligibleCPU from1/64sample.',
'~2.07sphase snapshotwindow includes9.947ms after original driver capture;1032canonicalACK is originalcapture, no closebackfill or SLOspeedup claim.',
'Rawclockstable and physicalFD/thread/PID/WAL/archive close proved, while capture978canonicalpendingticks remain logicalwork.'],
'physical':{'closed':1,'FD':'4->4','threads':'1->1','peakFD':294,'peakRSS_KiB':33344,
'PID':e['pid'],'PIDgone':e['pid_gone'],'groupGone':e['group_gone'],'forced':e['forced'],
'raw_clocks':e['raw_clocks'],'source_and_original_closure_stable':e['source_and_original_closure_stable']},
'no_further_native_or_source_edits':True}
(out/'phase-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({'summary':str(out/'phase-summary.json'),'ownerCPUms':summary['measurement']['owner_thread_cpu_ms'],
'ownerWallms':summary['measurement']['phase_snapshot_wall_ms'],'classificationResidual':0,'noMoreNative':True},indent=2))
