from pathlib import Path
import json,csv,re
run=Path('.cache/day35-fairness/current3ace-before-20261104-214249');e=json.loads((run/'evidence.json').read_text());w=e['epoch_churn']
rows=list(csv.DictReader((run/'raw-clocks.csv').open()))
steps=[]
for a,b in zip(rows,rows[1:]):
 jump=int(b['rt_minus_mono_ns'])-int(a['rt_minus_mono_ns'])
 if abs(jump)>1_000_000:steps.append(dict(monotonic_ns=int(b['monotonic_ns']),jump_ns=jump,realtime_ns=int(b['realtime_ns'])))
summary=dict(native_pid=e['native_pid'],native_exit_code=e['native_exit_code'],warmup_passed=e['warmup_passed'],measurement_started=e['measurement_started'],summary_lines=e['summary_lines'],clock_steps_over1ms=steps,wal={k:w[k] for k in ('frames','final_revision','rooms','room_epoch_histogram','room_owner_histogram','logical_histogram','physical_histogram','handoff_phase_histogram','historical_handoff_starts','owner_epoch_changes','actual_owner_name_changes','handoff_phase_transitions','receipt_shrink_writes','logical_advances_in_retained_history')},safe=e['diagnostic_completed_safely'])
(run/'before-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
