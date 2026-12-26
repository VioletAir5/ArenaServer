from pathlib import Path
import json,csv,re
root=Path.cwd();out=root/'.cache/day35-fairness/release4dea-unscored-steady-profile-20261104-223944'
e=json.loads((out/'evidence.json').read_text());hz=e['clock_ticks_per_second'];seconds=(e['perf_sample_stop_requested_ns']-e['perf_sample_requested_start_ns'])/1e9
cpu=[]
for tid,after in e['task_cpu_after'].items():
 before=e['task_cpu_before'].get(tid)
 if before:
  user=(after['user_ticks']-before['user_ticks'])/hz;system=(after['system_ticks']-before['system_ticks'])/hz
  cpu.append(dict(tid=int(tid),name=after['name'],user_seconds=user,system_seconds=system,cpu_percent_one_core=100*(user+system)/seconds,owner=int(tid)==e['native_pid']))
rows=list(csv.DictReader((out/'raw-clocks.csv').open()));steps=[]
for a,b in zip(rows,rows[1:]):
 step=int(b['rt_minus_mono_ns'])-int(a['rt_minus_mono_ns'])
 if abs(step)>=1000000:steps.append(dict(monotonic_ns=int(b['monotonic_ns']),rt_minus_mono_step_ns=step,relative_native_seconds=(int(b['monotonic_ns'])-e['native_started_monotonic_ns'])/1e9,relative_perf_seconds=(int(b['monotonic_ns'])-e['perf_sample_requested_start_ns'])/1e9))
resources=list(csv.DictReader((out/'resources.csv').open()))
for step in steps:
 stamp=step['monotonic_ns'];nearest=min(resources,key=lambda r:abs(int(r['mono_ns'])-stamp))
 step['nearest_resource_phase']=nearest['phase'];step['nearest_resource_gap_ms']=abs(int(nearest['mono_ns'])-stamp)/1e6
summary=dict(source_commit=e['base_commit'],unscored=True,performance_acceptance=False,p99_canonical_ack_ms=None,cpu_window_seconds=seconds,cpu=sorted(cpu,key=lambda r:-r['cpu_percent_one_core']),thread_identity_limit='Owner TID equals process PID; remaining3 active threads are not assigned writer vs compute identity until actual successful stack read, no inference from names.',raw_clock=e['raw_clock'],clock_steps_over_1ms=steps,unscored_result=e['unscored_component_result'],summary_lines=e['summary_lines'],epoch_churn=e['epoch_churn'],perf_exit_code=e['perf_exit_code'],perf_exit_context='Explicit planned SIGINT; record prints captured+wrote and complete header, but nonzero remains preserved. No usable-profile claim pending read-tool verification.',perf_header=dict(bytes=e.get('perf_data_bytes'),data_offset=e.get('perf_header_data_offset'),data_size=e.get('perf_header_data_size'),finalized=e['perf_data_finalized']),source_unchanged=e['source_archive_files_unchanged'],closure_unchanged=e['release_closure_unchanged'],all_owned_children_terminal=e['all_owned_children_terminal'])
(out/'native-offline-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k not in ('summary_lines','epoch_churn')},indent=2))
print(json.dumps(dict(epoch_keys=list(summary['epoch_churn']),epoch_summary=summary['epoch_churn']),indent=2)[:6000])