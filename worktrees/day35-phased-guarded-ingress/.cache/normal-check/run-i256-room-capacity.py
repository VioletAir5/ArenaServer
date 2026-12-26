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

enlarged=read(pointer)
assert read(Path(enlarged['run'])/'evidence.json')['controller_reaped']
prior=read(out/'public-candidate.json')
before_run=Path(prior['run'])
terminal=read(before_run/'evidence.json')
assert terminal['controller_reaped'] and terminal['public_result']['phases'][-1]=='tail-complete'
smoke_path=out/'ordinary-production-flat-room-index-result.json'
smoke=read(smoke_path)
release=read(out/'latest-release.json')
release_path=Path(release['evidence'])
assert pin(release_path)['sha256']==release['sha256']
commit=read(release_path)['source_commit']
assert commit==smoke['source_commit'] and len(commit)==40
previous=out/'pre-i256-room-capacity-candidate.json'
assert not previous.exists()
put(previous,prior)
subprocess.run([str(python),'-B',str(out/'materialize-i256-room-capacity.py')],cwd=worktree,check=True)
current=read(pointer)
run=Path(current['run'])
fixture=Path(current['root'])
before,after=(read(Path(x['spec'])) for x in (prior,current))
prior_capacity=before['fixture']['capacity_environment']
next_capacity=after['fixture']['capacity_environment']
expected_profiles=json.loads(prior_capacity['ARENA_ROOM_WORKER_PROFILES'])
assert prior_capacity['ARENA_ROOM_MAX_INFLIGHT']=='64'
for profile in expected_profiles:
    profile['maxInflight']=128
assert next_capacity==dict(prior_capacity,ARENA_ROOM_MAX_INFLIGHT='128',
                           ARENA_ROOM_WORKER_PROFILES=json.dumps(expected_profiles,separators=(',',':')))
for key in ('max_run_seconds','input_mux_enabled','startup_timeout','stop_timeout','storage_workers'):
    assert before['fixture'][key]==after['fixture'][key],key
for key in ('playing_workers','measurement_setup_seconds'):
    assert before[key]==after[key],key
assert after['fixture']['source_commit']==commit
progress_path=root/'.cache/64day-progress.json'
progress=read(progress_path)
group=progress['day35_phased_guarded_ingress']
assert group['flat_room_index']['controller']['status']=='terminal-and-reaped'
assert progress['latest_verified_slice']==34
progress['last_goal_turn_classification']='progress: Contiguous Lobby indices verified at original W256; matching I256 worker concurrency candidate bound.'
group['i256_room_capacity']={
    'source_commit':commit,'scope':'Same contiguous-index W256 binary; two Room workers at I128 each, capture bytes and actual checks unchanged',
    'normal_test_total':read(release_path)['normal_test_total'],'release':pin(release_path),
    'six_role_smoke':pin(smoke_path),'graph_preflight':pin(out/'graph-preflight-flat-room-index.json'),
    'prior_candidate':pin(previous),'prior_formal_comparison':pin(out/'day35-flat-room-index-comparison.json'),
    'capacity_model':pin(out/'day35-i256-room-capacity-model.json'),
    'large_window_transport_failure':pin(out/'day35-large-mux-window-public-stop.json'),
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
print('I256_ROOM_CAPACITY_CANDIDATE',current,flush=True)
try:
    rc=subprocess.run([str(python),'-B',str(out/'run-public-coordinator-executor-confirmation.py')],cwd=worktree).returncode
finally:
    stop.set()
    thread.join()
sys.exit(rc)
