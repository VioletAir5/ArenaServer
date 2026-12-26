from pathlib import Path
import hashlib,json,os,signal,subprocess,time
root=Path.cwd().resolve();evidence=root/'.cache/day34-migration/real-count1-1'
evidence.mkdir(mode=0o700,parents=True,exist_ok=False)
python=Path('/home/wzt/ArenaServer/.cache/storage-venv/bin/python');build=root/'build'
paths={'auth':build/'services/auth/ArenaAuth','lobby':build/'services/lobby/ArenaLobby',
 'gateway':build/'services/gateway/app/ArenaServer','room':build/'services/room/worker/ArenaRoom',
 'replay_export':build/'services/lobby/arena_replay_export','replay':build/'services/room/arena_replay',
 'descriptor':build/'shared/generated/rpc.desc','clock_shim':build/'tests/shared/clock/libarena_test_clock.so'}
def sha(path):
 value=hashlib.sha256()
 with Path(path).open('rb') as stream:
  for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
 return value.hexdigest()
def sources():
 files=subprocess.run(['git','ls-files','--cached','--others','--exclude-standard'],cwd=root,text=True,capture_output=True,check=True).stdout.splitlines()
 result={}
 for name in sorted(set(files)):
  path=root/name
  if path.is_file() and (name=='CMakeLists.txt' or name.startswith(('domain/','services/','shared/','tests/','tools/'))) and path.suffix in ('.cpp','.h','.proto','.py','.json','.txt'):
   result[name]=sha(path)
 return result
command=[str(python),str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(paths['clock_shim']),
 '--sanitizer-binary',str(paths['lobby']),'--',str(python),str(root/'tests/lobby/RoomMigrationProcessTest.py'),
 '--repository-root',str(root),'--pg-bin','/home/wzt/ArenaServer/.cache/postgresql14/root/usr/lib/postgresql/14/bin',
 '--pg-share','/home/wzt/ArenaServer/.cache/postgresql14/root/usr/share/postgresql/14',
 '--report',str(evidence/'report.json'),'--count','1','--diagnostic','--total-timeout','120']
for name in ('descriptor','auth','lobby','gateway','room','replay_export','replay'):
 command.extend(['--'+name.replace('_','-'),str(paths[name])])
record=dict(scope='real six-process one-distinct-Room migration diagnostic; never the full 1000-Room/phase-fault gate',
 command=command,environment_names=sorted(os.environ),wrapper_adds_environment_names=['ARENA_TEST_CLOCK_REALTIME_NS','ARENA_TEST_CLOCK_MONOTONIC_NS','LD_PRELOAD'],
 started_unix_ns=time.time_ns(),started_monotonic_ns=time.monotonic_ns(),source_before=sources(),
 binary_before={name:dict(path=str(path),sha256=sha(path),bytes=path.stat().st_size) for name,path in paths.items()},
 base_commit=subprocess.run(['git','rev-parse','HEAD'],cwd=root,text=True,capture_output=True,check=True).stdout.strip())
(evidence/'command.json').write_text(json.dumps(dict(command=command,environment_names=record['environment_names']),indent=2)+'\n')
print(json.dumps(dict(started=True,evidence=str(evidence),source_files=len(record['source_before']),artifacts=len(paths))),flush=True)
with (evidence/'run.log').open('w') as output:
 process=subprocess.Popen(command,cwd=root,stdin=subprocess.DEVNULL,stdout=output,stderr=output,start_new_session=True)
 record['harness_pid']=process.pid
 try:record['exit_code']=process.wait(timeout=240)
 except subprocess.TimeoutExpired:
  record['outer_timeout']=True;process.send_signal(signal.SIGTERM)
  try:record['exit_code']=process.wait(timeout=70)
  except subprocess.TimeoutExpired:
   os.killpg(process.pid,signal.SIGKILL);record['forced_outer_kill']=True;record['exit_code']=process.wait(timeout=10)
record.update(ended_unix_ns=time.time_ns(),ended_monotonic_ns=time.monotonic_ns(),source_after=sources(),
 binary_after={name:dict(path=str(path),sha256=sha(path),bytes=path.stat().st_size) for name,path in paths.items()})
record['sources_unchanged']=record['source_before']==record['source_after'];record['binaries_unchanged']=record['binary_before']==record['binary_after']
record['raw_run_log_sha256']=sha(evidence/'run.log')
report_path=evidence/'report.json'
if report_path.exists():
 report=json.loads(report_path.read_text());record['report_sha256']=sha(report_path)
 record['result']={name:report.get(name) for name in ('passed','full_count_gate','unique_room_count','migration_count','error','invariant','failure_locations','cleanup_errors','service_cleanup_errors','forced_kills','parent_fd_baseline','parent_fd_final','remaining_owned_pids','lost_controls','duplicated_applications','latency')}
 record['owned_pid_joins']={role:all(not Path('/proc',str(pid)).exists() for pid in pids) for role,pids in report.get('owned_child_pids',{}).items()}
 logdir=Path(report.get('logs',evidence/'missing-logs'))
 record['retained_log_sha256']={str(path.relative_to(evidence)):sha(path) for path in sorted(logdir.glob('*.log'))}
record['passed']=record['exit_code']==0 and record.get('result',{}).get('passed') is True and record['sources_unchanged'] and record['binaries_unchanged'] and all(record.get('owned_pid_joins',{}).values())
(evidence/'evidence.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(dict(passed=record['passed'],exit_code=record['exit_code'],result=record.get('result'),evidence=str(evidence/'evidence.json'))),flush=True)
raise SystemExit(0 if record['passed'] else 1)