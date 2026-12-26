"""Prepared only: Root releases the exact source/CPU window before --run."""
from pathlib import Path
import argparse,collections,hashlib,json,os,re,shlex,signal,subprocess,time,xml.etree.ElementTree as ET
from audit_adapter import load_actual_audits,fresh_build_map,link_inputs,source_rebuild_plan,resolved_dsos

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--run',action='store_true');parser.add_argument('--expected-head',required=True);parser.add_argument('--prior-audit',type=Path,action='append',default=[]);args=parser.parse_args()
 if not args.run:raise SystemExit('Preparation only. Root must release Authority/component gates and CPU before --run.')
 root=Path.cwd();cache=root/'.cache/archive-service';manifest=json.loads((cache/'manifest.json').read_text());build=root/'build';out=cache/('verification-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
 run_env=dict(os.environ);run_env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
 if not args.prior_audit:args.prior_audit=[root/'.cache/archive-startup/normal-20261105-231055-cross-components/scope-audit.json']
 e={'stage':'preflight','directory':str(out),'commands':[],'scope':'Service all registered cases only; no process/SAN/performance acceptance','parent_gate':'Root must confirm Authority49/cross-component terminal and release before invocation; runner does not certify that external gate'}
 def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
 def run(label,cmd,timeout=900,allow_failure=False):
  start=time.monotonic()
  with (out/(label+'.log')).open('w') as log:
   p=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=run_env);print(json.dumps({'stage':label,'pid':p.pid,'directory':str(out)}),flush=True)
   try:rc=p.wait(timeout=timeout)
   except subprocess.TimeoutExpired:
    os.killpg(p.pid,signal.SIGTERM)
    try:p.wait(timeout=5)
    except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
    rc=124
  e['commands'].append({'label':label,'command':cmd,'exit_code':rc,'elapsed_seconds':time.monotonic()-start,'pid_gone':not Path('/proc/'+str(p.pid)).exists()});save()
  if rc and not allow_failure:raise RuntimeError(label+' failed; inspect evidence, no product claim')
  return rc
 def snapshot():
  paths=subprocess.check_output(['git','ls-files','-z']).split(bytes([0]))+subprocess.check_output(['git','ls-files','--others','--exclude-standard','-z']).split(bytes([0]));result={}
  for raw in paths:
   if not raw:continue
   rel=raw.decode();p=root/rel
   if p.is_file() and (p.suffix in ['.cpp','.cc','.c','.h','.hpp','.proto','.py'] or p.name in ['CMakeLists.txt','CMakePresets.json']):result[rel]=sha(p)
  return result
 try:
  assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==args.expected_head
  conf=(build/'CMakeCache.txt').read_text()
  cfg={line.split(':',1)[0]:line.split('=',1)[1] for line in conf.splitlines() if not line.startswith(('#','//')) and ':' in line and '=' in line}
  assert cfg['CMAKE_BUILD_TYPE']=='Debug' and cfg['CMAKE_CXX_COMPILER']=='/usr/bin/g++-15'
  for name in ['ARENA_ENABLE_UBSAN','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS']:assert cfg[name].upper() in ['ON','TRUE','YES','Y','1'],(name,cfg[name])
  e['normal_config_verified']={name:cfg[name] for name in ['CMAKE_BUILD_TYPE','CMAKE_CXX_COMPILER','ARENA_ENABLE_UBSAN','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS']}
  (out/'CMakeCache.txt').write_text(conf);e['input_sha']={}
  for rel,item in manifest['files'].items():
   assert sha(cache/'green'/rel)==item['green_sha256'],rel;e['input_sha'][rel]=sha(root/rel);assert e['input_sha'][rel] in [item['source_sha256'],item['green_sha256']],('stale candidate input',rel)
  prior,index,preflight=load_actual_audits(args.prior_audit);e['prior_audit_paths']=[str(p.resolve()) for p in args.prior_audit];e['actual_mapping_preflight']=preflight;e['preflight_unmapped_indexed']=[q for q in index if q not in prior];e['UBSAN_OPTIONS']=run_env['UBSAN_OPTIONS']
  (out/'prior-mapping-preflight.json').write_text(json.dumps(preflight,indent=2)+'\n');e['source_before_apply']=snapshot();save()
  expected=set()
  for rel,item in manifest['files'].items():
   q=root/rel
   if sha(q)!=item['green_sha256']:q.write_bytes((cache/'green'/rel).read_bytes());os.utime(q,None)
   if rel.endswith('.cpp') and not any(row['source']==str(q) and row['source_sha256']==item['green_sha256'] for row in prior.values()):expected.add(str(q));os.utime(q,None)
  e['owned_cpp_needing_actual_compile']=sorted(expected)
  e['source_after_apply']=snapshot();(out/'source.patch').write_bytes(subprocess.check_output(['git','diff','--binary']));save()
  run('build-verbose',['cmake','--build','build','--parallel','2','--target','arena_lobby_service_tests','ArenaLobby','--verbose'])
  fresh=fresh_build_map(out/'build-verbose.log',build)
  assert expected.issubset({x['source'] for x in fresh.values()}),('missing changed TU actual -c',expected-{x['source'] for x in fresh.values()})
  for row in fresh.values():
   if row['source'] in expected:assert '-fsanitize=undefined' in row['actual_verbose_command']
  prior,index,prior_report=load_actual_audits(args.prior_audit);mappings=dict(prior);mappings.update(fresh)
  links,libraries,objects=link_inputs(build);missing=sorted(objects-set(mappings))
  e['missing_mapping_before_repair']=missing;save()
  if missing:
   repair=source_rebuild_plan(missing,build,index,root);e['mapping_rebuild_plan']=repair;save()
   # Planning may use compile_commands, but actual proof still comes
   # exclusively from the subsequent normal verbose compiler invocation.
   for item in repair:
    assert sha(item['source'])==item['source_sha256'];os.utime(item['source'],None)
   run('build-missing-mapping',['cmake','--build','build','--parallel','2','--target','arena_lobby_service_tests','ArenaLobby','--verbose'])
   rebuilt=fresh_build_map(out/'build-missing-mapping.log',build)
   assert set(missing).issubset(rebuilt),('missing TU did not really recompile',set(missing)-set(rebuilt))
   fresh.update(rebuilt);prior,index,prior_report=load_actual_audits(args.prior_audit);mappings=dict(prior);mappings.update(fresh)
   links,libraries,objects=link_inputs(build);missing=sorted(objects-set(mappings))
  e['unmapped_actual_linked_objects']=missing
  if missing:raise RuntimeError('TOOL mapping gap persists after exact missing-source rebuild; do not run tests or relax proof')
  binaries=[build/'tests/lobby/arena_lobby_service_tests',build/'services/lobby/ArenaLobby'];dsos=resolved_dsos(binaries,run_env)
  dependency_snapshot={}
  for obj in objects:
   row=mappings[obj];dependency_snapshot[row['source']]=row['source_sha256'];dependency_snapshot.update(row['headers'])
  proof={'fresh_compiles':list(fresh.values()),'mapped_linked_objects':[mappings[q] for q in sorted(objects)],'missing_actual_mapping':missing,'linked_libraries':libraries,'link_files':links,'binary_sha256':{str(q):sha(q) for q in binaries},'resolved_dsos_before':dsos,'external_boundary':'GTest archives hashed; both ELF complete ldd implicit/transitive real DSO paths+SHA recorded; no DSO instrumentation claim. VDSO has no disk artifact.',
   'compiled_tus':[{'source':mappings[q]['source'],'source_sha':mappings[q]['source_sha256'],'object':q,'object_sha':mappings[q]['object_sha256'],'command':mappings[q]['actual_verbose_command']} for q in sorted(objects)],
   'actual_compile_mapping':[{'source':r['source'],'source_sha':r['source_sha256'],'object':r['object'],'object_sha':r['object_sha256'],'actual_commands':r['actual_commands']} for r in fresh.values()],
   'inherited_audit':[str(q.resolve()) for q in args.prior_audit],'dependencies_before':dependency_snapshot,'objects_after':{q:mappings[q]['object_sha256'] for q in objects},'archives_after':{q:h for q,h in libraries.items() if q.endswith('.a')},'prior_mapping_report':prior_report}
  (out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\n');save()
  inventory=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True));(out/'inventory.json').write_text(json.dumps(inventory,indent=2)+'\n')
  text=(cache/'green/tests/lobby/LobbyServiceTest.cpp').read_text();expected_names={suite+'.'+name for suite,name in re.findall(r'\bTEST\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)',text)}
  selected=[t['name'] for t in inventory['tests'] if str(binaries[0]) in t.get('command',[])];assert set(selected)==expected_names and len(selected)==len(expected_names),(len(selected),len(expected_names));e['expected_registered_names']=selected;save()
  test_rc=run('service-all',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'service.xml'),'-R','^('+'|'.join(re.escape(n) for n in selected)+')$'],600,allow_failure=True)
  cases=ET.parse(out/'service.xml').getroot().findall('.//testcase');assert collections.Counter(c.attrib['name'] for c in cases)==collections.Counter(selected);e['failed_names']=[c.attrib['name'] for c in cases if c.find('failure') is not None or c.find('error') is not None];e['skipped_names']=[c.attrib['name'] for c in cases if c.find('skipped') is not None]
  e['source_stable']=snapshot()==e['source_after_apply'];e['libraries_stable']=all(sha(p)==h for p,h in libraries.items());e['binary_stable']=all(sha(p)==h for p,h in proof['binary_sha256'].items());e['header_object_stable']=all(sha(mappings[p]['source'])==mappings[p]['source_sha256'] and sha(mappings[p]['object'])==mappings[p]['object_sha256'] and (not mappings[p].get('dependency_sha256') or sha(mappings[p]['dependency'])==mappings[p]['dependency_sha256']) and all(sha(q)==h for q,h in mappings[p]['headers'].items()) for p in objects);e['cases_run']=len(cases);e['cases_passed']=len(cases)-len(e['failed_names'])-len(e['skipped_names']);e['diff_check']=subprocess.run(['git','diff','--check'],capture_output=True).returncode
  dsos_after=resolved_dsos(binaries,run_env);e['resolved_dsos_stable']=all(dsos_after[q]['resolved_real_paths_sha256']==dsos[q]['resolved_real_paths_sha256'] for q in dsos);proof['resolved_dsos_after']=dsos_after;proof['dependencies_after']={q:sha(q) for q in dependency_snapshot};(out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\n')
  assert all(e[k] for k in ['source_stable','libraries_stable','binary_stable','header_object_stable','resolved_dsos_stable']) and e['diff_check']==0 and test_rc==0 and not e['failed_names'] and not e['skipped_names'];e['stage']='terminal all actual Service registered cases GREEN; processes not run';save();print(json.dumps({k:e[k] for k in ['stage','directory','cases_passed','source_stable','libraries_stable','binary_stable','header_object_stable']}),flush=True)
 except BaseException as ex:
  e['stage']='terminal tool/build/fixture/test failure; inspect preserved evidence';e['error']=repr(ex)
  if 'source_after_apply' in e:e['source_stable_at_failure']=snapshot()==e['source_after_apply']
  save();raise

if __name__=='__main__':main()