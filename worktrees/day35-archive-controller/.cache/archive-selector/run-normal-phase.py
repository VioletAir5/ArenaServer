from pathlib import Path
import argparse,hashlib,json,os,signal,subprocess,time,xml.etree.ElementTree as ET
from collections import Counter
parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['buggy','green'],required=True);parser.add_argument('--new',type=int,required=True);parser.add_argument('--failed',type=int,required=True);parser.add_argument('--freeze',type=Path,required=True);args=parser.parse_args()
root=Path.cwd();build=root/'build';out=root/'.cache/archive-selector'/time.strftime('normal-'+args.mode+'-%Y%m%d-%H%M%S');out.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
exec((root/'.cache/archive-selector/phase-artifacts-v2.py').read_text())
os.environ['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
assert not os.environ.get('LD_PRELOAD')
inputs=['services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomMigration.cpp','tests/lobby/RoomArchiveMigrationTest.cpp'];frozen=json.loads(args.freeze.read_text())
assert frozen['source_sha256']=={f:sha(root/f) for f in inputs},'source differs from reviewed freeze'
tracked=subprocess.check_output(['git','ls-files','-z'],text=True).split('\0');paths=[p for p in tracked if p and (Path(p).suffix in ('.h','.hpp','.cpp','.c','.proto','.py') or Path(p).name=='CMakeLists.txt')];before={p:sha(root/p) for p in paths}
assert set(subprocess.check_output(['git','diff','--name-only'],text=True).splitlines())==set(inputs)
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()=='aa2c3b855edd466be59e82a6e9ba69b353c61ff9'
binary_specs=target_specs=[('tests/lobby','arena_room_archive_migration_tests')]
if args.mode=='green':binary_specs=target_specs=binary_specs+[('tests/lobby','arena_room_migration_tests'),('tests/lobby','arena_lobby_replay_tests'),('tests/lobby','arena_lobby_replay_store_tests')]
evidence={'scope':'normal gcc15 Debug UBSan selector '+args.mode+' phase; no ASan/TSan/performance or end-to-endController claim','source_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'source_hashes_before':before,'freeze':frozen,'changed_inputs':inputs,'prior_objects':{o:sha(o) for o in parsed_compile_entries() if Path(o).is_file()},'stage':'started','expected':{'old_passed':13,'new':args.new,'new_failed':args.failed,'new_passed':args.new-args.failed},'forced':False,'accepted':False,'fd_before':len(list(Path('/proc/self/fd').iterdir())),'threads_before':len(list(Path('/proc/self/task').iterdir())),'compiler':subprocess.check_output(['/usr/bin/g++-15','--version'],text=True),'cache_configuration':(build/'CMakeCache.txt').read_text(),'helper_sha256':sha(root/'.cache/archive-selector/phase-artifacts-v2.py')}
base_evidence=json.loads((root/'.cache/archive-selector/normal-red-20261105-203404/evidence.json').read_text())
evidence['generated_proto_changed']=False
evidence['inherited_generated_proto']={'evidence_path':str(root/'.cache/archive-selector/normal-red-20261105-203404/evidence.json'),'generated_proto':base_evidence['artifacts_after_tests']['generated_proto'],'original_actual_protoc_commands':base_evidence['artifacts_after_tests']['proto_generation_commands']}
def save():(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
def run(label,command,timeout):
 t=time.monotonic();owned={}
 with (out/(label+'.log')).open('w') as log:
  child=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps({'stage':label,'pid':child.pid,'out':str(out)}),flush=True)
  while child.poll() is None:
   owned_snapshot(child.pid,owned)
   if time.monotonic()-t>timeout:
    evidence['forced']=True;os.killpg(child.pid,signal.SIGTERM)
    try:child.wait(timeout=5)
    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
    break
   time.sleep(.1)
  rc=child.wait()
 remaining=owned_snapshot(child.pid,owned);deadline=time.monotonic()+2
 while remaining and time.monotonic()<deadline:
  time.sleep(.02);remaining=owned_snapshot(child.pid,owned)
 evidence[label]={'argv':command,'rc':rc,'seconds':time.monotonic()-t,'owned_pids':sorted(owned),'all_owned_pids_gone':not remaining,'remaining':remaining};save();assert not remaining
 return rc
save()
try:
 evidence['mtime_refresh']={}
 for f in inputs:
  p=root/f;old=p.stat().st_mtime_ns;os.utime(p,None);evidence['mtime_refresh'][f]={'old':old,'new':p.stat().st_mtime_ns,'sha256':sha(p)}
 assert run('build',['cmake','--build',str(build),'--parallel','2','--verbose','--target']+[name for _,name in binary_specs],1800)==0
 inventory=subprocess.run(['ctest','--test-dir',str(build),'--show-only=json-v1'],capture_output=True,text=True,check=True);(out/'inventory.json').write_text(inventory.stdout);(out/'inventory.stderr').write_text(inventory.stderr);data=json.loads(inventory.stdout)
 expected_by_bin={str(build/base/name):n for (base,name),n in zip(binary_specs,[22,33,14,19])};registered=[t for t in data['tests'] if t.get('command') and t['command'][0] in expected_by_bin];actual=Counter(t['command'][0] for t in registered);assert actual==expected_by_bin,(actual,expected_by_bin)
 all_names=[t['name'] for t in registered];assert len(all_names)==len(set(all_names))
 selected=[frozen['expected_single_case']] if args.mode=='buggy' else all_names
 assert all(n in all_names for n in selected)
 evidence['registered_by_binary']=expected_by_bin;evidence['selected_tests']=selected;evidence['artifacts_before_tests']=validation_artifacts();save()
 import re
 rc=run('ctest',['ctest','--test-dir',str(build),'--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in selected)+')$'],180)
 tests=ET.parse(out/'junit.xml').getroot().findall('.//testcase');assert Counter(t.attrib['name'] for t in tests)==Counter(selected)
 failed=[t.attrib['name'] for t in tests if t.find('failure') is not None or t.find('error') is not None];skipped=[t.attrib['name'] for t in tests if t.find('skipped') is not None];passed=[t.attrib['name'] for t in tests if t.attrib['name'] not in failed+skipped]
 evidence['junit']={'tests':len(tests),'passed':passed,'failed':failed,'skipped':skipped,'exact_registered_identity':True}
 evidence['artifacts_after_tests']=validation_artifacts();evidence['artifacts_stable']=evidence['artifacts_before_tests']==evidence['artifacts_after_tests'];assert evidence['artifacts_stable']
 evidence['source_hashes_after']={p:sha(root/p) for p in paths};evidence['sources_stable']=before==evidence['source_hashes_after'];assert evidence['sources_stable']
 evidence['fd_after']=len(list(Path('/proc/self/fd').iterdir()));evidence['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert evidence['fd_before']==evidence['fd_after'] and evidence['threads_before']==evidence['threads_after']
 if args.mode=='buggy':
  evidence['expected_runtime_red']=rc==8 and failed==selected and not skipped;assert evidence['expected_runtime_red']
  body=tests[0].findtext('system-out') or '';assert 'first->after' in body and 'second->groups[0].room' in body and 'second->groups[0].firstTick' in body
  evidence['stage']='genuine_byte_fairness_red_terminal'
 else:
  assert rc==0 and len(tests)==88 and len(passed)==88 and not failed and not skipped
  evidence['stage']='normal88_green_terminal';evidence['accepted']=True
 assert not evidence['forced'];save();print(json.dumps({'out':str(out),'stage':evidence['stage'],'counts':{'tests':len(tests),'failed':len(failed),'passed':len(passed),'skipped':0},'source_stable':True,'artifacts_stable':True,'forced':False,'fd':[evidence['fd_before'],evidence['fd_after']],'threads':[evidence['threads_before'],evidence['threads_after']]}),flush=True)
except Exception as error:
 evidence['stage']='unexpected_failure';evidence['error']=repr(error);evidence['source_hashes_on_failure']={p:sha(root/p) for p in paths};save();raise
