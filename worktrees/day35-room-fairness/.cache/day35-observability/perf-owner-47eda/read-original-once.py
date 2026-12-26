from pathlib import Path
import importlib.util,json,hashlib,subprocess,time,os,signal,traceback
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
cache=root/'.cache/day35-observability/perf-owner-47eda';out=cache/'sample-20261105-205900'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
evidence=out/'evidence.json';data=out/'perf.data'
e=json.loads(evidence.read_text());before=sha(data);e_before=sha(evidence)
a={'state':'PARTIAL_OFFLINE_STARTED_ORIGINAL_TOOL_FAILURE_RETAINED','original_perf_exit':e['perf_exit'],'original_state':e['state'],'original_evidence_sha':e_before,'record_sha_before':before,'source_commit':e['source_commit'],'formal_slo':False,'no_native_rerun':True,'no_record_fix':True}
spec=importlib.util.spec_from_file_location('approved_sampler',cache/'sample-once.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
try:
 a['record_structure']=m.records(data)
 command=['/usr/local/bin/perf','script','--ns','--show-lost-events','-F','+period','-i',str(data)]
 begin=time.monotonic()
 with (out/'perf-script.partial.log').open('w') as log:
  reader=subprocess.Popen(command,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':'authorized offline read of original data','reader_pid':reader.pid,'out':str(out)}),flush=True)
  try:rc=reader.wait(timeout=60)
  except subprocess.TimeoutExpired:
   a['reader_forced']=True;os.killpg(reader.pid,signal.SIGTERM)
   try:reader.wait(timeout=3)
   except subprocess.TimeoutExpired:os.killpg(reader.pid,signal.SIGKILL);reader.wait()
   rc=124
 a['reader']={'command':command,'exit':rc,'elapsed_seconds':time.monotonic()-begin,'pid':reader.pid,'pid_gone':not Path(f'/proc/{reader.pid}').exists(),'group_gone':m.group_gone(reader.pid)}
 assert rc==0 and a['reader']['pid_gone'] and a['reader']['group_gone']
 s=m.decode(out/'perf-script.partial.log',e['native_pid'],e['derived_window']['start_ns'],e['derived_window']['end_ns'])
 assert s['decoded_samples']==a['record_structure']['sample_records']
 assert not a['record_structure']['lost_total'] and not s['lost_text']
 assert s['derived_measure_anchor_to_capture_request']['samples']>0
 a['summary']=s
 a['state']='PARTIAL_SCRIPT_DECODED_NOT_FULL_TOOL_SUCCESS'
 a['limits']=['Original perf record terminated -15, unknown origin, and original tool-gap evidence are unchanged; record/read success is only an independent partial result.','User cycles only, not exact per-function or total ownerCPU/kernel milliseconds.','Inclusive callchain memberships overlap; only leaf/nearest-ancestor categories are disjoint.','Derived anchor/capture-request boundaries are not original phase cold S0/S1 or exact snapshot loads.','No unprofiled performance comparison or formalSLO/P99 claim.']
except Exception as exc:
 a.update(state='PARTIAL_OFFLINE_READ_OR_DECODER_GAP',error=repr(exc));(out/'partial-error.log').write_text(traceback.format_exc())
finally:
 a['record_sha_after']=sha(data);a['original_evidence_sha_after']=sha(evidence)
 assert a['record_sha_after']==before and a['original_evidence_sha_after']==e_before
 (out/'partial-analysis.json').write_text(json.dumps(a,indent=2)+'\n')
 print(json.dumps({'state':a['state'],'samples':a.get('summary',{}).get('decoded_samples'),'window_samples':a.get('summary',{}).get('derived_measure_anchor_to_capture_request',{}).get('samples'),'error':a.get('error'),'partial_analysis_sha':sha(out/'partial-analysis.json')}),flush=True)