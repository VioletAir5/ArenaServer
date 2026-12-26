from pathlib import Path
import hashlib,json,subprocess,time,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-real'/('discovery-normal-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
def sources():
 names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True)
 return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in sorted(set(names.splitlines())) if (root/name).is_file()}
def binaries():
 return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in (
  'build/services/auth/ArenaAuth','build/services/lobby/ArenaLobby','build/services/room/worker/ArenaRoom',
  'build/services/gateway/app/ArenaServer','build/shared/generated/rpc.desc',
  'build/tests/shared/clock/libarena_test_clock.so')}
before=sources();binary_before=binaries();(out/'source-before.json').write_text(json.dumps(before,indent=2)+'\n')
(out/'binary-before.json').write_text(json.dumps(binary_before,indent=2)+'\n')
cmd=['ctest','--test-dir','build','-R','^RuntimeConfigDiscovery$','--output-on-failure','--output-junit',str(out/'junit.xml')]
(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n');start=time.monotonic()
print(json.dumps(dict(starting='ordinary complete RuntimeConfigDiscovery; no debug flags',output=str(out))),flush=True)
with (out/'ctest.log').open('w') as log:result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=260)
report_path=root/'build/tests/runtime/config-discovery-report.json';report=json.loads(report_path.read_text())
(out/'report.json').write_bytes(report_path.read_bytes())
logs=Path(report['logs']);dest=out/'logs';dest.mkdir()
for p in logs.iterdir():
 if p.is_file():(dest/p.name).write_bytes(p.read_bytes())
rows=ET.parse(out/'junit.xml').getroot().findall('.//testcase');after=sources();binary_after=binaries()
proof=dict(accepted=result.returncode==0 and len(rows)==1 and rows[0].attrib.get('name')=='RuntimeConfigDiscovery' and
 rows[0].find('failure') is None and report['passed'] and len(report['cases'])==10 and not report.get('partial_debug_scope') and
 before==after and binary_before==binary_after and report['parent_fd_baseline']==report['parent_fd_final'] and
 report['cluster_cleaned'] and not report.get('forced_kills') and not report.get('cleanup_error'),
 scope='one ordinary complete integration test only; neither 1000-Room nor 90-restart gate',
 exit_code=result.returncode,elapsed_seconds=time.monotonic()-start,cases=len(report['cases']),passed=report['passed'],
 sources_unchanged=before==after,binaries_unchanged=binary_before==binary_after,
 changed_sources=[n for n in before.keys()|after.keys() if before.get(n)!=after.get(n)],
 parent_fd_baseline=report['parent_fd_baseline'],parent_fd_final=report['parent_fd_final'],cluster_cleaned=report['cluster_cleaned'],
 forced_kills=report.get('forced_kills'),error=report.get('error'),report_sha256=hashlib.sha256((out/'report.json').read_bytes()).hexdigest())
(out/'evidence.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof,indent=2),flush=True)
raise SystemExit(0 if proof['accepted'] else 1)