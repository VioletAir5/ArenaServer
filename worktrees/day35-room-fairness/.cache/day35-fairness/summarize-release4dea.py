from pathlib import Path
import json,hashlib,csv,re,subprocess
root=Path.cwd();run=root/'.cache/day35-fairness/release4dea-resume-20261104-221122';e=json.loads((run/'evidence.json').read_text());a=json.loads((run/'compiled-scope-audit.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
header_changes=[p for p,h in a['headers'].items() if sha(p)!=h]
object_changes=[t['object'] for t in a['translation_units'] if sha(t['object'])!=t['object_sha256']]
tu_source_changes=[t['source'] for t in a['translation_units'] if sha(t['source'])!=t['source_sha256']]
assert not header_changes and not object_changes and not tu_source_changes
w=e['epoch_churn']
summary=dict(source_commit=e['base_commit'],release_configuration=e['verified_release_configuration'],release_tests=e['release_cases_passed'],registered_case_identity_matches_normal19=e['registered_case_identity_matches_normal19'],tu_count=e['release_linked_tus'],headers=e['release_header_count'],libraries=len(a['libraries']),all_tu_flags='actual-O3/-DNDEBUG/noSAN verified individually',all_sources_headers_objects_stable=True,component_lines=e['component_summary_lines'],component_result=e['component_result'],component_warmup_passed=e['component_warmup_passed'],native_clock=e['native_raw_clock'],wal={k:w[k] for k in ('frames','final_revision','rooms','room_epoch_histogram','logical_histogram','physical_histogram','historical_handoff_starts','owner_epoch_changes','actual_owner_name_changes','handoff_phase_transitions','receipt_shrink_writes')},sources_unchanged=e['sources_unchanged'],libraries_unchanged=e['libraries_unchanged'],binary_unchanged=e['release_binary_unchanged'],no_forced_termination=not e.get('forced_termination',False),native_pid_gone=e['native_pid_gone'],diagnostic_binary_sha256=e['diagnostic_binary_sha256'],test_binary_sha256=e['release_test_binary_sha256'],harness_sha256=e['harness_sha256'],p99_canonical_ack_ms=None,performance_acceptance=False,scope='Different compile configuration from Debug; no algorithm speedup and not full hot100k+1000/60sSLO',preflight_note='Initial configure succeeded; runner literalOFF check rejected legitimate FALSE before anybuild/test. Boolean parser corrected and reused same configured cache without reconfigure.')
rows=list(csv.DictReader((run/'raw-clocks.csv').open()));summary['raw_clock_steps_over1ms']=[]
for p,q in zip(rows,rows[1:]):
 step=int(q['rt_minus_mono_ns'])-int(p['rt_minus_mono_ns'])
 if abs(step)>1_000_000:summary['raw_clock_steps_over1ms'].append(dict(monotonic_ns=int(q['monotonic_ns']),jump_ns=step))
summary['git_status']=subprocess.check_output(['git','status','--short'],text=True)
(run/'release-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
