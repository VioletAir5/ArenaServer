from pathlib import Path
import hashlib,json,subprocess,time,os,signal,sys,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-real'/('normal-full-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
def manifest():
 p=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True)
 return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in sorted(set(p.splitlines())) if (root/name).is_file()}
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
expected={t['name'] for t in inv['tests']};(out/'inventory.json').write_text(json.dumps(inv,indent=2)+'\n')
required={'InternalRpcBoundary','PersistentGatewayJourney','PostgresDeadlineCancellation','RuntimeConfigDiscovery','RuntimeConfigParity','RuntimeConfigPython','ServiceRpcMetadata','StorageRpcAcceptance','RoomMigrationProcessAcceptance','RoomMigrationFaultAcceptance','ServiceRestartAcceptance','FullJourneyProductionGateway','LobbyProcessAcceptance'}
cache=(root/'build/CMakeCache.txt').read_text();required_options=['ARENA_ENABLE_RPC_TESTS:BOOL=ON','ARENA_ENABLE_POSTGRES_TESTS:BOOL=ON','ARENA_ENABLE_UBSAN:BOOL=ON','CMAKE_BUILD_TYPE:STRING=Debug']
disabled=[t['name'] for t in inv['tests'] if any(p['name']=='DISABLED' and p['value'] for p in t.get('properties',[]))]
if len(inv['tests']) != 1068 or not required <= expected or disabled or any(line not in cache.splitlines() for line in required_options):
 raise SystemExit('normal gate inventory/configuration mismatch: '+json.dumps(dict(count=len(inv['tests']),missing=sorted(required-expected),disabled=disabled)))
def binaries():
 paths={root/'build'/n for n in ['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/room/arena_replay','services/lobby/arena_replay_export','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc','services/lobby/generated/lobby-private.desc']}
 paths.update(Path(t['command'][0]) for t in inv['tests'] if t.get('command') and str(t['command'][0]).startswith(str(root/'build')))
 return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths) if p.is_file()}
binary_before=binaries()
before=manifest();(out/'source-before.json').write_text(json.dumps(before,indent=2)+'\n');(out/'binaries-before.json').write_text(json.dumps(binary_before,indent=2)+'\n');(out/'boot-before.txt').write_text(Path('/proc/sys/kernel/random/boot_id').read_text());start=time.monotonic();cmd=['ctest','--test-dir','build','--output-on-failure','--output-junit',str(out/'junit.xml')]
print(json.dumps(dict(starting='fullnormalctest',expected=len(expected),output=str(out))),flush=True)
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n')
with (out/'ctest.log').open('w') as log:
 child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 (out/'process.json').write_text(json.dumps(dict(pid=child.pid,pgid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\n')
 try: rc=child.wait(timeout=3600)
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try: child.wait(timeout=20)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
rows=[]
if (out/'junit.xml').is_file():
 for t in ET.parse(out/'junit.xml').getroot().findall('.//testcase'):
  rows.append(dict(name=t.attrib.get('name'),status=t.attrib.get('status'),seconds=t.attrib.get('time'),failure=t.find('failure') is not None,skipped=t.find('skipped') is not None))
binary_after=binaries();after=manifest();failed=[r for r in rows if r['failure'] or r['skipped'] or r['status'] not in (None,'run')]
actual={r['name'] for r in rows};reports={}
for path in (root/'build/tests').rglob('*report.json'):
 if path.is_file():
  rel=path.relative_to(root/'build/tests');dest=out/'reports'/rel;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(path.read_bytes());reports[str(rel)]=hashlib.sha256(path.read_bytes()).hexdigest()
evidence=dict(accepted=rc==0 and len(rows)==len(expected) and actual==expected and not failed and before==after and binary_before==binary_after,normal_options=required_options,disabled=disabled,binaries_unchanged=binary_before==binary_after,binary_hashes=binary_before,exit_code=rc,expected=len(expected),actual=len(rows),missing=sorted(expected-actual),unexpected=sorted(actual-expected),failed=failed,elapsed_seconds=time.monotonic()-start,sources_unchanged=before==after,source_hashes=before,changed_sources=sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)),report_sha256=reports)
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps({k:v for k,v in evidence.items() if k not in ('source_hashes','report_sha256','binary_hashes')}),flush=True);print(str(out/'evidence.json'),flush=True)
raise SystemExit(0 if evidence['accepted'] else 1)