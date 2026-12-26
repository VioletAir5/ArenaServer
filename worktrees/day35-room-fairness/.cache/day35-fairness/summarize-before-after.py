from pathlib import Path
import json,csv,re
root=Path.cwd();after=root/'.cache/day35-fairness/current4dea-after-20261104-215648';ea=json.loads((after/'evidence.json').read_text())
eb=json.loads(Path(ea['paired_before_evidence']['evidence']).read_text());before=Path(eb['run_dir'])
def summarize(e,run):
 rows=list(csv.DictReader((run/'raw-clocks.csv').open()));process=next(s for s in e['summary_lines'] if s.startswith('PROCESS '))
 origin=int(re.search(r'mono_now_ns=(\d+)',process)[1]);steps=[]
 for a,b in zip(rows,rows[1:]):
  jump=int(b['rt_minus_mono_ns'])-int(a['rt_minus_mono_ns'])
  if abs(jump)>1_000_000:steps.append(dict(monotonic_ns=int(b['monotonic_ns']),seconds_from_process=(int(b['monotonic_ns'])-origin)/1e9,jump_ns=jump))
 actual=next(s for s in e['summary_lines'] if s.startswith('ACTUAL_STATE '))
 fields=dict(re.findall(r'(\w+)=([^\s]+)',actual));w=e['epoch_churn']
 return dict(source_commit=e['base_commit'],run_dir=str(run),warmup_passed=e['warmup_passed'],measurement_started=e['measurement_started'],actual_state=fields,clock_steps_over1ms=steps,result=e['result'],wal={k:w[k] for k in ('frames','final_revision','rooms','room_epoch_histogram','logical_histogram','physical_histogram','historical_handoff_starts','owner_epoch_changes','actual_owner_name_changes','handoff_phase_transitions','receipt_shrink_writes')},safe=e['diagnostic_completed_safely'])
summary=dict(before=summarize(eb,before),after=summarize(ea,after),identical_helper=eb['harness_sha256']==ea['harness_sha256'],identical_flags=eb['normal_flags']==ea['normal_flags'],identical_configuration=eb['configuration']==ea['configuration'],only_commit_source_difference=ea['only_source_difference_between_commits'],only_changed_library=ea['only_changed_library_vs_before'],p99_canonical_ack_ms=None,performance_acceptance=False,caveat='Both fixed45s warmups failed; original2s40000due measurement never started. Clock steps differ, so no clean exact speedup. Component Debug+UBSan only, not final Release hot100k+1000/60s acceptance.')
(after/'paired-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
