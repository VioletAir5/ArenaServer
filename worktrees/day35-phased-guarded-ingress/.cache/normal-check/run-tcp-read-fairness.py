from pathlib import Path
import hashlib
import http.client
import json
import os
import subprocess
import sys
import threading
import time

out = Path(__file__).resolve().parent
worktree = out.parents[1]
root = worktree.parents[2]
pointer = out / 'public-candidate.json'
python = root / '.cache/storage-venv/bin/python'

def read(path):
    return json.loads(path.read_bytes())

def pin(path):
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def put(path,data):
    tmp=path.with_name(path.name+'.tmp')
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+chr(10))
    os.replace(tmp,path)

prepared=read(pointer)
assert read(Path(prepared['run'])/'evidence.json')['controller_reaped']
prior=read(out/'prior-large-mux-window-attempt.json')
before_run=Path(prior['run'])
terminal=read(before_run/'evidence.json')
assert terminal['controller_reaped'] and terminal['public_result']['phases'][-1]=='tail-complete'
smoke_path=out/'ordinary-production-tcp-read-fairness-result.json'
smoke=read(smoke_path)
release=read(out/'latest-release.json')
release_path=Path(release['evidence'])
assert pin(release_path)['sha256']==release['sha256']
commit=read(release_path)['source_commit']
assert commit==smoke['source_commit'] and len(commit)==40
previous=out/'pre-tcp-read-fairness-candidate.json'
assert not previous.exists()
put(previous,prior)
subprocess.run([str(python),'-B',str(out/'materialize-large-mux-window.py')],cwd=worktree,check=True)
current=read(pointer)
run=Path(current['run'])
fixture=Path(current['root'])
before,after=(read(Path(x['spec'])) for x in (prior,current))
for key in ('max_run_seconds','input_mux_enabled','startup_timeout','stop_timeout','storage_workers'):
    assert before['fixture'][key]==after['fixture'][key],key
for key in ('playing_workers','measurement_setup_seconds'):
    assert before[key]==after[key],key
assert after['fixture']['source_commit']==commit
expected=before['fixture']['capacity_environment']
assert expected['ARENA_LOBBY_INPUT_MUX_WINDOW']=='768' and expected['ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW']=='64'
assert after['fixture']['capacity_environment']==expected
progress_path=root/'.cache/64day-progress.json'
progress=read(progress_path)
group=progress['day35_phased_guarded_ingress']
assert group['prepared_ticks']['controller']['status']=='terminal-and-reaped'
assert group['large_mux_window']['controller']['status']=='terminal-and-reaped'
assert progress['latest_verified_slice']==34
progress['last_goal_turn_classification']='progress: prepared tick comparator audited; Gateway bounded TCP turns tested with same-wide control materialized'
group['tcp_read_fairness']={
    'source_commit':commit,'scope':'Bounded owner TCP read turns with the same 768-slot configuration as the reaped public producer saturation run',
    'normal_test_total':read(release_path)['normal_test_total'],'release':pin(release_path),
    'six_role_smoke':pin(smoke_path),'graph_preflight':pin(out/'graph-preflight-tcp-read-fairness.json'),
    'prior_candidate':pin(previous),'prior_formal_comparison':pin(out/'day35-large-mux-window-comparison.json'),
    'ordinary_tick_group_evidence':pin(out/'day35-observed-durable-tick-group-sizes.json'),
    'controller':{'status':'materialized-not-yet-observed-live','spec':pin(Path(current['spec'])),
                  'evidence':str(run/'evidence.json'),'fixture':str(fixture),'read_only_health_sample_interval_ms':250}}
progress['previous_ledger_sha256']=pin(progress_path)['sha256']
progress['updated_unix_ns']=time.time_ns()
progress['updated_unix']=progress['updated_unix_ns']//10**9
put(progress_path,progress)

stop=threading.Event()
columns=('ready','alive','configured_ready','desired_ready','draining','inflight','config_version')
def health_samples():
    with (run/'read-only-health-samples.ndjson').open('w', buffering=1) as stream:
        while not stop.is_set():
            row={'monotonic_before_ns':time.monotonic_ns()}
            if (fixture/'logs').is_dir():
                for role in ('gateway','lobby'):
                    port=after['fixture']['ports'][role+'-health']
                    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=.08)
                    try:
                        sent=time.monotonic_ns()
                        conn.request('GET','/health/ready',headers={'Connection':'close'})
                        response=conn.getresponse()
                        data=json.loads(response.read(4096))
                        if data.get('service')==role:
                            row[role]={'http_status':response.status,'duration_ns':time.monotonic_ns()-sent,
                                       **{key:data[key] for key in columns if key in data}}
                    except (OSError, ValueError, http.client.HTTPException) as error:
                        row[role]={'local_error':type(error).__name__}
                    finally:
                        conn.close()
            row['monotonic_after_ns']=time.monotonic_ns()
            stream.write(json.dumps(row,separators=(',',':'))+chr(10))
            stop.wait(.25)

thread=threading.Thread(target=health_samples)
thread.start()
print('TCP_READ_FAIRNESS_CANDIDATE',current,flush=True)
try:
    rc=subprocess.run([str(python),'-B',str(out/'run-public-cutoff-fairness.py')],cwd=worktree).returncode
finally:
    stop.set()
    thread.join()
sys.exit(rc)
