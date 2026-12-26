from pathlib import Path
import json,ast,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';p=cache/'verify-service-prepared.py';s=p.read_text();s=s.replace('import argparse,collections,hashlib,json,os,re,shlex,signal,subprocess,time,xml.etree.ElementTree as ET','import argparse,collections,hashlib,json,os,re,shlex,signal,subprocess,time,xml.etree.ElementTree as ET\nfrom audit_adapter import load_actual_audits,fresh_build_map,link_inputs,source_rebuild_plan,resolved_dsos')
s=s.replace(" e={'stage':'preflight'", " run_env=dict(os.environ);run_env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'\n if not args.prior_audit:args.prior_audit=[root/'.cache/archive-startup/normal-20261105-231055-cross-components/scope-audit.json']\n e={'stage':'preflight'")
s=s.replace('subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)','subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=run_env)')
s=s.replace("  e['source_before_apply']=snapshot();save()", "  prior,index,preflight=load_actual_audits(args.prior_audit);e['prior_audit_paths']=[str(p.resolve()) for p in args.prior_audit];e['actual_mapping_preflight']=preflight;e['preflight_unmapped_indexed']=[q for q in index if q not in prior];e['UBSAN_OPTIONS']=run_env['UBSAN_OPTIONS']\n  (out/'prior-mapping-preflight.json').write_text(json.dumps(preflight,indent=2)+'\\n');e['source_before_apply']=snapshot();save()")
a=s.index('  fresh={}');b=s.index('  inventory=json.loads',a)
replacement='''  fresh=fresh_build_map(out/'build-verbose.log',build)
  expected={str(root/p) for p in manifest['files'] if p.endswith('.cpp')}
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
  (out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\\n');save()
'''
s=s[:a]+replacement+s[b:]
anchor="  assert all(e[k] for k in ['source_stable','libraries_stable','binary_stable','header_object_stable'])"
assert anchor in s
s=s.replace(anchor,"  dsos_after=resolved_dsos(binaries,run_env);e['resolved_dsos_stable']=all(dsos_after[q]['resolved_real_paths_sha256']==dsos[q]['resolved_real_paths_sha256'] for q in dsos);proof['resolved_dsos_after']=dsos_after;proof['dependencies_after']={q:sha(q) for q in dependency_snapshot};(out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\\n')\n"+anchor.replace("'header_object_stable']","'header_object_stable','resolved_dsos_stable']"),1)
p.write_text(s);ast.parse(s);ast.parse((cache/'audit_adapter.py').read_text())
r=json.loads((cache/'runner-plan.json').read_text());r['actual_mapping_adapter']='audit_adapter.py recursively inherits actual_compile_mapping chains only; each current TU .d subset is checked against that same actual-run dependencies_before/after. compiled_tus/compileDB command is not proof.';r['mapping']='Preflight common coverage before apply. Normal changed3 CPP fresh. Actual linked missing objects only: plan source through index/compileDB, touch exactly missing sources, normal-j2 rebuild once, require real-c/object proof; no lowering gate.';r['dynamic_libraries']='Both ServiceTest and ArenaLobby ldd before+after, all real implicit/transitive absolute resolved paths+SHA; no notfound/unparsed lines; same set+SHA after tests. GTest static archives separately hashed.';r['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';r['default_prior_audit']='.cache/archive-startup/normal-20261105-231055-cross-components/scope-audit.json';r['runner_sha256']=hashlib.sha256(p.read_bytes()).hexdigest();r['adapter_sha256']=hashlib.sha256((cache/'audit_adapter.py').read_bytes()).hexdigest();(cache/'runner-plan.json').write_text(json.dumps(r,indent=2)+'\n')
print(json.dumps({'cache_only':True,'syntax_pass':True,'runner_sha256':r['runner_sha256'],'adapter_sha256':r['adapter_sha256'],'actual_product_sources_not_touched':True},indent=2))