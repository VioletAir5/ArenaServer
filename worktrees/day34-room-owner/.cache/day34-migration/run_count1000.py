import os,sys,time,json,shutil,hashlib,subprocess,signal,xml.etree.ElementTree as ET
from pathlib import Path
root=Path.cwd();out=root/'.cache/day34-migration'/('real-count1000-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def sources():
 r=subprocess.run(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','CMakeLists.txt','.clang-format'],text=True,capture_output=True,check=True)
 return {name:sha(root/name) for name in sorted(set(r.stdout.splitlines())) if (root/name).is_file()}
names=['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/room/arena_replay','services/lobby/arena_replay_export','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc']
binaries={name:sha(root/'build'/name) for name in names}; before=sources(); (out/'sources-before.json').write_text(json.dumps(before,indent=2)+'\n'); (out/'binaries-before.json').write_text(json.dumps(binaries,indent=2)+'\n'); (out/'boot-before.txt').write_text(Path('/proc/sys/kernel/random/boot_id').read_text()); start=time.monotonic()
cmd=['ctest','--test-dir','build','-R','^RoomMigrationProcessAcceptance$','--verbose','--output-on-failure','--output-junit',str(out/'junit.xml')]
print(json.dumps(dict(starting='full1000normalgate',output=str(out))),flush=True)
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
with (out/'ctest.log').open('w') as log:
 child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 (out/'process.json').write_text(json.dumps(dict(pid=child.pid,pgid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\n')
 try: rc=child.wait(timeout=1450)
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try: child.wait(timeout=20)
  except subprocess.TimeoutExpired: os.killpg(child.pid,signal.SIGKILL); child.wait()
  rc=124
p=root/'build/tests/lobby/room-migration-process-report.json'; report={}
if p.is_file(): shutil.copy2(p,out/'report.json'); report=json.loads(p.read_text())
count=len(ET.parse(out/'junit.xml').getroot().findall('.//testcase')) if (out/'junit.xml').is_file() else 0
after=sources(); afterbin={name:sha(root/'build'/name) for name in names}
latency=report.get('latency',{}); stale=report.get('stale_epoch',{})
accepted=bool(rc==0 and count==1 and before==after and binaries==afterbin and report.get('passed') and report.get('full_count_gate') and report.get('unique_room_count')==1000 and report.get('migration_count')==1000 and len(report.get('replay_verified',[]))==1000 and report.get('applied_controls')==4000 and report.get('duplicate_attempts_preserved')==2000 and report.get('lost_controls')==report.get('duplicated_applications')==0 and latency.get('population')==1000 and latency.get('p99_ms',2001)<=2000 and stale.get('admin_attempts')==stale.get('admin_rejected')==1000 and len(report.get('migration_directions',{}))==2 and not report.get('remaining_owned_pids') and report.get('forced_kills')==0)
evidence=dict(accepted=accepted,exit_code=rc,test_count=count,elapsed_seconds=time.monotonic()-start,source_hashes=before,binary_hashes=binaries,sources_unchanged=before==after,binaries_unchanged=binaries==afterbin,changed_sources=sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)),report=str(out/'report.json'),failure_invariant=report.get('invariant'),failure_locations=report.get('failure_locations'),rooms=report.get('migration_count'),latency=latency)
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps(dict(accepted=accepted,exit_code=rc,evidence=str(out/'evidence.json'),rooms=report.get('migration_count'),latency=latency,failure=report.get('invariant'))),flush=True)
sys.exit(0 if accepted else 1)