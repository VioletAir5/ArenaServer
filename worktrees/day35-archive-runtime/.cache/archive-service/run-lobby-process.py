from pathlib import Path
import os,sys,time,json,hashlib,subprocess,signal,xml.etree.ElementTree as ET
from audit_adapter import load_actual_audits,fresh_build_map,link_inputs,source_rebuild_plan,resolved_dsos
if sys.argv[1:]!=['--run']:raise SystemExit('Root released single LobbyProcessAcceptance only')
root=Path.cwd();build=root/'build';cache=root/'.cache/archive-service';out=cache/('lobby-process-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();base='a7ad80c86d31139e38e8412269bec49b0d3d00cb';env=dict(os.environ);env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
locations=[('services/auth','ArenaAuth'),('services/lobby','ArenaLobby'),('services/room/worker','ArenaRoom'),('services/gateway/app','ArenaServer'),('services/room','arena_replay'),('services/lobby','arena_replay_export'),('tests/shared/clock','arena_test_clock')];binaries=[build/a/b for a,b in locations[:-1]];clock=build/'tests/shared/clock/libarena_test_clock.so';targets=[b for a,b in locations]+['arena_rpc_proto'];priors=[cache/'verification-20261105-234029/compiled-scope-audit.json'];e={'stage':'preflight','directory':str(out),'commands':[],'scope':'one registered real six-role LobbyProcessAcceptance;5C++roles/1PythonStorage+privatePostgreSQL; replay tools separate; no Migration/Fault/benchmark/SAN','source_commit':base,'UBSAN_OPTIONS':env['UBSAN_OPTIONS']}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def source_snapshot():
 result={}
 for raw in subprocess.check_output(['git','ls-files','-z']).split(bytes([0])):
  if not raw:continue
  name=raw.decode();p=root/name
  if p.is_file() and (p.suffix in ['.cpp','.cc','.c','.h','.hpp','.proto','.py'] or p.name in ['CMakeLists.txt','CMakePresets.json']):result[name]=sha(p)
 return result

def run(label,cmd,timeout=900,allow_failure=False):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=env);print(json.dumps({'stage':label,'pid':p.pid,'directory':str(out)}),flush=True)
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 row={'label':label,'command':cmd,'exit_code':rc,'elapsed_seconds':time.monotonic()-start,'pid_gone':not Path('/proc/'+str(p.pid)).exists()};e['commands'].append(row);save()
 if rc and not allow_failure:raise RuntimeError(label+' failed; no acceptance claim')
 return rc
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base;assert not subprocess.check_output(['git','status','--porcelain'],text=True).strip()
 e['source_before']=source_snapshot();e['tool_sha256']={'runner':sha(Path(__file__)),'adapter':sha(cache/'audit_adapter.py')};prior,index,pre=load_actual_audits(priors);(out/'prior-preflight.json').write_text(json.dumps(pre,indent=2)+'\n');save()
 cmd=['cmake','--build','build','--parallel','2','--target']+targets+['--verbose'];run('build-verbose',cmd)
 fresh=fresh_build_map(out/'build-verbose.log',build);prior,index,old=load_actual_audits(priors);mapping=dict(prior);mapping.update(fresh);links,libraries,objects=link_inputs(build,locations);missing=sorted(objects-set(mapping));e['missing_mapping_before_repair']=missing;save()
 if missing:
  plan=source_rebuild_plan(missing,build,index,root);e['exact_source_rebuild_plan']=plan;save()
  for item in plan:assert sha(item['source'])==item['source_sha256'];os.utime(item['source'],None)
  run('build-missing-mapping',cmd);rebuilt=fresh_build_map(out/'build-missing-mapping.log',build);assert set(missing).issubset(rebuilt);fresh.update(rebuilt);prior,index,old=load_actual_audits(priors);mapping=dict(prior);mapping.update(fresh);links,libraries,objects=link_inputs(build,locations)
 assert not objects-set(mapping),sorted(objects-set(mapping))
 dsos=resolved_dsos(binaries,env);clock_dsos=resolved_dsos([clock],env,require_cpp_ubsan=False);artifacts={str(p):sha(p) for p in binaries+[clock]};generated={str(p):sha(p) for p in build.rglob('*') if p.is_file() and '/generated/' in str(p) and p.suffix in ['.h','.cc','.desc']}
 proof={'compiled_tus':[{'source':mapping[q]['source'],'source_sha':mapping[q]['source_sha256'],'object':q,'object_sha':mapping[q]['object_sha256'],'command':mapping[q]['actual_verbose_command']} for q in sorted(objects)],'actual_compile_mapping':[{'source':r['source'],'source_sha':r['source_sha256'],'object':r['object'],'object_sha':r['object_sha256'],'actual_commands':r['actual_commands']} for r in fresh.values()],'inherited_audit':[str(p) for p in priors],'objects_after':{q:mapping[q]['object_sha256'] for q in objects},'dependencies_before':{},'archives_after':{p:h for p,h in libraries.items() if p.endswith('.a')},'link_files':links,'ELF_and_clock':artifacts,'linked_library_sha256':libraries,'resolved_dsos_before':dsos,'clock_dsos_before':clock_dsos,'generated':generated,'external_scope':'Cclock not claimed C++UBSan; PythonStorage modules/PG not claimed part of6ELF ldd closure'}
 for q in objects:proof['dependencies_before'][mapping[q]['source']]=mapping[q]['source_sha256'];proof['dependencies_before'].update(mapping[q]['headers'])
 (out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\n');e['fresh_tus']=len(fresh);e['mapped_project_objects']=len(objects);save()
 inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));matches=[t for t in inventory['tests'] if t['name']=='LobbyProcessAcceptance'];assert len(matches)==1;test=matches[0];properties={p['name']:p['value'] for p in test['properties']};assert properties['TIMEOUT']==180 and properties['RUN_SERIAL'] is True;assert any('RunWithClock.py' in p for p in test['command']);e['registered_test']=test;(out/'registration.json').write_text(json.dumps(test,indent=2)+'\n');save()
 reports=[Path(test['command'][test['command'].index('--report')+1])];reportfile=reports[0]
 if reportfile.exists():(out/'preexisting-report.json').write_bytes(reportfile.read_bytes())
 parent_fd_before=len(list(Path('/proc/self/fd').iterdir()));rc=run('lobby-process',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'process.xml'),'-R','^LobbyProcessAcceptance$'],240,True);e['parent_fd_before']=parent_fd_before;e['parent_fd_after']=len(list(Path('/proc/self/fd').iterdir()))
 cases=ET.parse(out/'process.xml').getroot().findall('.//testcase');assert len(cases)==1 and cases[0].attrib['name']=='LobbyProcessAcceptance';e['ctest_pass']=not rc and cases[0].find('failure') is None and cases[0].find('error') is None and cases[0].find('skipped') is None
 report=json.loads(reportfile.read_text());(out/'process-report.json').write_bytes(reportfile.read_bytes());e['report_passed']=report.get('passed');e['cases_reported']=len(report.get('cases',[]));e['forced_kills']=report.get('forced_kills');e['report_error']=report.get('error')
 observed={}
 for sample in report.get('physical_process_samples',[]):
  for role,row in sample.get('roles',{}).items():observed[(row['pid'],row['start_ticks'])]={'role':role,**row}
 live=[]
 for (pid,birth),row in observed.items():
  p=Path('/proc')/str(pid)
  try:current=int((p/'stat').read_text().rpartition(')')[2].split()[19])
  except FileNotFoundError:continue
  if current==birth:live.append(row)
 e['observed_service_identities']=list(observed.values());e['remaining_sampled_service_identities']=live;e['reported_shutdowns']=report.get('shutdowns',[]);e['archive_shutdowns']=report.get('lobby_archive_shutdowns',[]);e['room_shutdowns']=report.get('room_shutdowns',[])
 afterdsos=resolved_dsos(binaries,env);afterclock=resolved_dsos([clock],env,require_cpp_ubsan=False);e['DSO_stable']=all(afterdsos[p]['resolved_real_paths_sha256']==row['resolved_real_paths_sha256'] for p,row in dsos.items()) and all(afterclock[p]['resolved_real_paths_sha256']==row['resolved_real_paths_sha256'] for p,row in clock_dsos.items());proof['resolved_dsos_after']=afterdsos;proof['clock_dsos_after']=afterclock;proof['dependencies_after']={p:sha(p) for p in proof['dependencies_before']}
 e['source_stable']=source_snapshot()==e['source_before'];e['ELF_stable']=all(sha(p)==h for p,h in artifacts.items());e['archives_libraries_stable']=all(sha(p)==h for p,h in libraries.items());e['generated_stable']=all(sha(p)==h for p,h in generated.items());e['TU_source_header_object_stable']=all(sha(mapping[q]['source'])==mapping[q]['source_sha256'] and sha(q)==mapping[q]['object_sha256'] and sha(mapping[q]['dependency'])==mapping[q]['dependency_sha256'] and all(sha(p)==h for p,h in mapping[q]['headers'].items()) for q in objects);(out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\n')
 e['accepted']=e['ctest_pass'] and e['report_passed'] is True and e['forced_kills']==0 and e['cases_reported']==6 and not live and e['parent_fd_before']==e['parent_fd_after'] and all(e[k] for k in ['source_stable','ELF_stable','archives_libraries_stable','generated_stable','TU_source_header_object_stable','DSO_stable'])
 e['stage']='terminal real LobbyProcessAcceptance GREEN' if e['accepted'] else 'terminal acceptance failure; inspect exact failure before any retry';save();print(json.dumps({k:e.get(k) for k in ['stage','directory','accepted','ctest_pass','report_passed','cases_reported','report_error','forced_kills','fresh_tus','mapped_project_objects','source_stable','ELF_stable','archives_libraries_stable','DSO_stable','generated_stable','TU_source_header_object_stable','remaining_sampled_service_identities','parent_fd_before','parent_fd_after']}),flush=True)
 if not e['accepted']:raise RuntimeError('single registered process acceptance not fully accepted')
except BaseException as ex:
 e['stage']='terminal tool/build/process/assertion failure; preserve artifacts, no acceptance claim';e['error']=repr(ex)
 if e.get('source_before'):e['source_stable_at_failure']=source_snapshot()==e['source_before']
 save();raise