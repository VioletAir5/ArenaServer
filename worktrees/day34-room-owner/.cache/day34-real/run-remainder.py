from pathlib import Path
import hashlib,json,subprocess,time,os,signal,re,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-real'/('interrupted-remainder-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
old=json.loads((root/'.cache/day34-real/normal-full-20261104-005209/inventory.json').read_text()); wanted={t['name'] for t in old['tests'][1009:]}
current=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));names={t['name'] for t in current['tests']}
assert len(wanted)==51 and wanted<=names
assert not any(p['name']=='DISABLED' and p['value'] for t in current['tests'] if t['name'] in wanted for p in t.get('properties',[]))
(out/'inventory.json').write_text(json.dumps(current,indent=2)+'\n')
def sources():
 result=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True)
 return {n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in sorted(set(result.splitlines())) if (root/n).is_file()}
def binaries():
 paths=set()
 for t in current['tests']:
  if t.get('command') and str(t['command'][0]).startswith(str(root/'build')):paths.add(Path(t['command'][0]))
 paths.update(root/'build'/n for n in ['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/room/arena_replay','services/lobby/arena_replay_export','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc','services/lobby/generated/lobby-private.desc'])
 return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths) if p.is_file()}
before=sources();bin_before=binaries();(out/'source-before.json').write_text(json.dumps(before,indent=2)+'\n');(out/'binary-before.json').write_text(json.dumps(bin_before,indent=2)+'\n')
cmd=['ctest','--test-dir','build','-R','^('+'|'.join(re.escape(n) for n in sorted(wanted))+')$','--output-on-failure','--output-junit',str(out/'junit.xml')];(out/'command.json').write_text(json.dumps(cmd,indent=2)+'\n');start=time.monotonic();print(json.dumps(dict(starting='51unfinishednormaltests',out=str(out))),flush=True)
with (out/'ctest.log').open('w') as log:
 child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 (out/'process.json').write_text(json.dumps(dict(pid=child.pid,pgid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\n')
 try:rc=child.wait(timeout=700)
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=20)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
rows=[]
if (out/'junit.xml').exists():
 for t in ET.parse(out/'junit.xml').getroot().findall('.//testcase'): rows.append(dict(name=t.attrib.get('name'),seconds=t.attrib.get('time'),status=t.attrib.get('status'),failure=t.find('failure') is not None,skipped=t.find('skipped') is not None))
after=sources();bin_after=binaries();actual={r['name'] for r in rows};failed=[r for r in rows if r['failure'] or r['skipped'] or r['status'] not in (None,'run')]
evidence=dict(accepted=rc==0 and len(rows)==51 and actual==wanted and not failed and before==after and bin_before==bin_after,scope='51 ordinary tests unfinished by interrupted run; separate execution, not an all-green full-suite claim',exit_code=rc,count=len(rows),expected=51,failed=failed,missing=sorted(wanted-actual),unexpected=sorted(actual-wanted),sources_unchanged=before==after,binaries_unchanged=bin_before==bin_after,elapsed_seconds=time.monotonic()-start)
for p in (root/'build/tests').rglob('*report.json'):
 if p.is_file():q=out/'reports'/p.relative_to(root/'build/tests');q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(p.read_bytes())
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps(evidence),flush=True);print(out/'evidence.json',flush=True)
raise SystemExit(0 if evidence['accepted'] else 1)