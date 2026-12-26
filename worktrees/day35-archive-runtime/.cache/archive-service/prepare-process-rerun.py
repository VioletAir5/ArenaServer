from pathlib import Path
import ast
cache=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime/.cache/archive-service');s=(cache/'run-lobby-process.py').read_text();s=s.replace("('lobby-process-'+time.strftime", "('lobby-process-callerfix-'+time.strftime")
a=s.index(" assert subprocess.check_output(['git','rev-parse','HEAD']");b=s.index(' inventory=json.loads',a)
new=''' assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
 callers=json.loads((cache/'export-callers/applied-snapshot.json').read_text());allowed={x['file']:x['sha256'] for x in callers['source_files']}
 changed=subprocess.check_output(['git','diff','--name-only'],text=True).splitlines();assert set(changed)==set(allowed),changed
 assert all(sha(root/p)==h for p,h in allowed.items());e['caller_fix_sha256']=allowed;e['source_before']=source_snapshot();e['tool_sha256']={'runner':sha(Path(__file__)),'adapter':sha(cache/'audit_adapter.py')}
 oldrun=cache/'lobby-process-20261105-235621';before=json.loads((oldrun/'evidence.json').read_text());oldproof=json.loads((oldrun/'compiled-scope-audit.json').read_text());assert before['cases_reported']==5 and before['report_passed'] is False
 assert set(before['source_before'])==set(e['source_before'])
 assert all(h==e['source_before'][p] for p,h in before['source_before'].items() if p not in allowed),'Source outside4caller fixes changed'
 priors=[oldrun/'compiled-scope-audit.json'];mapping,index,pre=load_actual_audits(priors);objects={r['object'] for r in oldproof['compiled_tus']};assert objects.issubset(mapping),objects-set(mapping)
 artifacts=oldproof['ELF_and_clock'];libraries=oldproof['linked_library_sha256'];generated=oldproof['generated']
 assert all(sha(p)==h for p,h in artifacts.items()) and all(sha(p)==h for p,h in libraries.items()) and all(sha(p)==h for p,h in generated.items())
 dsos=resolved_dsos(binaries,env);clock_dsos=resolved_dsos([clock],env,require_cpp_ubsan=False)
 assert all(dsos[p]['resolved_real_paths_sha256']==r['resolved_real_paths_sha256'] for p,r in oldproof['resolved_dsos_after'].items())
 assert all(clock_dsos[p]['resolved_real_paths_sha256']==r['resolved_real_paths_sha256'] for p,r in oldproof['clock_dsos_after'].items())
 proof={'compiled_tus':oldproof['compiled_tus'],'actual_compile_mapping':[],'inherited_audit':[str(p) for p in priors],'objects_after':{q:mapping[q]['object_sha256'] for q in objects},'dependencies_before':{},'archives_after':oldproof['archives_after'],'link_files':oldproof['link_files'],'ELF_and_clock':artifacts,'linked_library_sha256':libraries,'resolved_dsos_before':dsos,'clock_dsos_before':clock_dsos,'generated':generated,'reuse_note':'No CPP compile/build occurred; exact prior objects/archives/ELFs/clock/DSOs and recursive actual-c proof verified. GTest not involved.'}
 for q in objects:proof['dependencies_before'][mapping[q]['source']]=mapping[q]['source_sha256'];proof['dependencies_before'].update(mapping[q]['headers'])
 e['prior_failed_acceptance_preserved']=str(oldrun/'evidence.json');e['fresh_tus']=0;e['mapped_project_objects']=len(objects);e['native_binary_reuse']='exact SHA from previous actual-c audit';(out/'compiled-scope-audit.json').write_text(json.dumps(proof,indent=2)+'\\n');(out/'prior-proof-check.json').write_text(json.dumps(pre,indent=2)+'\\n');save()
'''
s=s[:a]+new+s[b:];p=cache/'rerun-lobby-process-callers.py';p.write_text(s);ast.parse(s);print('prepared syntaxPASS; no compile/build path; onlyone existingCTest180')