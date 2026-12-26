from pathlib import Path
import os,sys,time,subprocess,signal,hashlib,json,re,xml.etree.ElementTree as ET,collections,difflib
if sys.argv[1:]!=['--run']:raise SystemExit('Only --run after root one-pattern approval')
root=Path.cwd();cache=root/'.cache/day35-observability';prior=cache/'green-resume-20261105-213057';out=cache/('boundary-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();base='91c10856a44fccbf78211967480ecabf60bb252d'
paths=['shared/proto/room.proto','services/room/worker/src/RoomWorker.cpp','tests/room/RoomWorkerTest.cpp','tests/architecture/BoundaryContractTest.py'];e={'stage':'preflight','directory':str(out),'commands':[]}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
try:
 old=json.loads((prior/'evidence.json').read_text());audit=json.loads((prior/'green/compiled-scope-audit.json').read_text());assert old['green_failed']==['ArchitectureBoundaryContract'] and old['green_cases']==30 and not old['green_skipped'] and all(old['green_stability'].values())
 assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
 assert all(sha(root/p)==h for p,h in old['green_source'].items());assert all(sha(p)==h for p,h in audit['artifacts'].items()) and all(sha(p)==v['sha256'] for p,v in audit['generated_files'].items())
 target=root/paths[3];before=target.read_text();candidate=(cache/'BoundaryContract.whitespace.py').read_text();pattern=r'check\(\s*bool\(wire::parseMessage\(job->request.payload\(\), request\)\)\s*\);';replacement=r'check\(\s*bool\(wire::parseMessage\(job->request.payload\(\), request\)\s*\)\s*\);'
 assert before.count(pattern)==1 and before.replace(pattern,replacement)==candidate
 assert "check(count == 1" in candidate and "'contract_registration_dynamic')" in candidate
 e['source_before']={p:sha(root/p) for p in paths};e['prior_failed_30_evidence']=str(prior/'evidence.json');e['native_artifacts_before']=audit['artifacts'];e['generated_before']=audit['generated_files']
 (out/'original-BoundaryContractTest.py').write_text(before);(out/'fixture.patch').write_text(''.join(difflib.unified_diff(before.splitlines(True),candidate.splitlines(True),fromfile='a/'+paths[3],tofile='b/'+paths[3])))
 target.write_text(candidate);os.utime(target,None);e['source_after']={p:sha(root/p) for p in paths}
 for p in paths:
  q=out/'source'/p;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes((root/p).read_bytes())
 save();inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));names=['ArchitectureBoundaryLint','ArchitectureBoundaryContract'];assert set(names).issubset({t['name'] for t in inv['tests']})
 selected=[t for t in inv['tests'] if t['name'] in names];(out/'inventory.json').write_text(json.dumps(selected,indent=2)+'\n')
 for t in selected:
  if t['name']=='ArchitectureBoundaryContract':assert any(p['name']=='TIMEOUT' and float(p['value'])==60 for p in t['properties'])
 args=['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'focused.xml'),'-R','^('+'|'.join(names)+')$'];start=time.monotonic()
 with (out/'ctest.log').open('w') as log:
  p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);print(json.dumps({'stage':'boundary2','pid':p.pid,'directory':str(out)}),flush=True)
  try:rc=p.wait(timeout=180)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row={'command':args,'exit_code':rc,'elapsed_seconds':time.monotonic()-start,'pid':p.pid,'pid_gone':not Path('/proc/'+str(p.pid)).exists()};e['commands'].append(row)
 cases=ET.parse(out/'focused.xml').getroot().findall('.//testcase');assert collections.Counter(c.attrib['name'] for c in cases)==collections.Counter(names)
 e['failed']=[c.attrib['name'] for c in cases if c.find('failure') is not None or c.find('error') is not None];e['skipped']=[c.attrib['name'] for c in cases if c.find('skipped') is not None];e['cases']=[c.attrib for c in cases]
 e['source_stable']=all(sha(root/p)==h for p,h in e['source_after'].items());e['native_closure_identical_to_passed_worker28']=all(sha(p)==h for p,h in audit['artifacts'].items());e['generated_proto_stable']=all(sha(p)==v['sha256'] for p,v in audit['generated_files'].items());e['diff_check']=subprocess.run(['git','diff','--check'],capture_output=True,text=True).returncode
 e['pass']=not rc and not e['failed'] and not e['skipped'] and e['source_stable'] and e['native_closure_identical_to_passed_worker28'] and e['generated_proto_stable'] and not e['diff_check'] and row['pid_gone'];e['stage']='terminal Boundary2GREEN plus preserved Worker28GREEN' if e['pass'] else 'terminal boundary failure; preserve and diagnose';save();print(json.dumps(e,indent=2),flush=True)
 if not e['pass']:raise RuntimeError('Boundary2 not GREEN')
except BaseException as ex:
 e['stage']='terminal failure; no complete acceptance claim';e['error']=repr(ex);save();print(json.dumps({'directory':str(out),'error':repr(ex)}),flush=True);raise