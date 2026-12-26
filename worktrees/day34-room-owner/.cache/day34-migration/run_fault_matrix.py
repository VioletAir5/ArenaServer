import os,sys,time,json,shutil,hashlib,subprocess,signal,xml.etree.ElementTree as ET
from pathlib import Path
root=Path.cwd();out=root/'.cache/day34-migration'/('real-fault-matrix-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def sources():
    result=subprocess.run(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','CMakeLists.txt','.clang-format'],text=True,capture_output=True,check=True)
    return {name:sha(root/name) for name in sorted(set(result.stdout.splitlines())) if (root/name).is_file()}
binpaths=['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/room/arena_replay','services/lobby/arena_replay_export','tests/lobby/libarena_room_fsync_fault.so','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc']
binaries={name:sha(root/'build'/name) for name in binpaths}
before=sources();(out/'source-before.json').write_text(json.dumps(before,indent=2)+'\n');(out/'binaries-before.json').write_text(json.dumps(binaries,indent=2)+'\n');started=time.monotonic();print(json.dumps(dict(starting='full12phasefaultgate',output=str(out))),flush=True)
command=['ctest','--test-dir','build','-R','^RoomMigrationFaultAcceptance$','--verbose','--output-on-failure','--output-junit',str(out/'junit.xml')]
(out/'command.json').write_text(json.dumps(command,indent=2)+'\n')
with (out/'ctest.log').open('w') as log:
    child=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    (out/'process.json').write_text(json.dumps(dict(pid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\n')
    try:rc=child.wait(timeout=720)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid,signal.SIGTERM)
        try:child.wait(timeout=20)
        except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
        rc=124
reportpath=root/'build/tests/lobby/room-migration-fault-report.json'
report={}
if reportpath.is_file():
    shutil.copy2(reportpath,out/'report.json');report=json.loads(reportpath.read_text())
count=0
if (out/'junit.xml').is_file():count=len(ET.parse(out/'junit.xml').getroot().findall('.//testcase'))
after=sources();afterbin={name:sha(root/'build'/name) for name in binpaths}
cases=report.get("phase_crash",{}).get("cases",[])
matrix_exact=len(cases)==12 and {(c.get("phase"),c.get("victim")) for c in cases}=={(p,v) for p in ("PREPARING","FROZEN","TRANSFERRED","COMMITTED") for v in ("source","target","coordinator")} and all(c.get("passed") and c.get("recovery_ms",10001)<=10000 for c in cases)
late=report.get("late_reply",{})
splitbrain_exact=all(late.get(k) is True for k in ("passed","canonical_history_verified_after_cleanup","partitioned_old_owner_real_execute_succeeded","source_hints_partitioned","repeated_committed_start")) and late.get("held_ms",1000)<950 and late.get("old_execute_rejected")==1 and late.get("old_execute_attempted",0)>=1
timeline_ok=False
timeline_files=[]
for suffix in ('.phases.svg','.phases.json'):
    artifact=reportpath.with_suffix(suffix)
    if artifact.is_file():
        destination=out/('phase-timeline'+artifact.suffix)
        shutil.copy2(artifact,destination)
        timeline_files.append(destination.name)
try:
    ET.parse(out/'phase-timeline.svg')
    timeline=json.loads((out/'phase-timeline.json').read_text())
    timeline_ok=len(timeline.get('rows',[]))==12 and all(row.get('observations') for row in timeline['rows'])
except (OSError,ValueError,ET.ParseError):
    timeline_ok=False
accepted=bool(timeline_ok and matrix_exact and splitbrain_exact and rc==0 and count==1 and before==after and binaries==afterbin and report.get('passed') and report.get('phase_fault_gate') and report.get('phase_crash',{}).get('executed')==12 and len(report.get('replay_verified',[]))==13 and report.get('late_reply',{}).get('canonical_history_verified_after_cleanup') and not report.get('remaining_owned_pids') and report.get('forced_kills')==0)
evidence=dict(timeline_ok=timeline_ok,timeline_files=timeline_files,accepted=accepted,exit_code=rc,test_count=count,elapsed_seconds=time.monotonic()-started,source_hashes=before,binary_hashes=binaries,sources_unchanged=before==after,binaries_unchanged=binaries==afterbin,changed_sources=sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)),report=str(out/'report.json'),phase_crash_executed=report.get('phase_crash',{}).get('executed'),replay_verified=len(report.get('replay_verified',[])),failure_invariant=report.get('invariant'),failure_locations=report.get('failure_locations'))
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps(dict(accepted=accepted,exit_code=rc,test_count=count,evidence=str(out/'evidence.json'),failure=report.get('invariant'),locations=report.get('failure_locations'))));sys.exit(0 if accepted else 1)