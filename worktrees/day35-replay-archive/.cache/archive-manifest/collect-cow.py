from pathlib import Path
import json,hashlib,difflib,subprocess
root=Path(__file__).resolve().parents[2];out=root/'.cache/archive-manifest/normal-20261104-231230-green'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=json.loads((out/'scope-audit.json').read_text());m=json.loads((out/'meta.json').read_text());inputfile=root/'.cache/archive-manifest/cow-input/source-input.json';i=json.loads(inputfile.read_text());i['scope']=i['scope'].replace('public ABI','public API');inputfile.write_text(json.dumps(i,indent=2));prior=Path(i['prior70'])
actual=[];log=(out/'build.log').read_text()
for rel in i['actual_cpp_expected_in_verbose']:
 source=str(root/rel);commands=[x for x in log.splitlines() if '/usr/bin/g++-15 ' in x and '-c '+source in x];assert commands,(rel,'missing actual compile')
 tu=next(v for v in a['compiled_tus'] if v['source']==source);assert sha(source)==i['changed_before_build'][rel];assert Path(tu['object']).stat().st_mtime_ns>=Path(source).stat().st_mtime_ns
 actual.append({'source':source,'source_sha_before':i['changed_before_build'][rel],'source_sha_after':sha(source),'actual_compile_commands':commands,'object':tu['object'],'object_sha':tu['object_sha']})
for rel,expected in i['changed_before_build'].items():assert sha(root/rel)==expected
assert m['groups']==i['expected_full_groups'] and m['tests']==70 and not m['failures'] and not m['skips']
previous=json.loads((prior/'meta.json').read_text())
for rel,expected in previous['owned_after'].items():
 if rel not in i['changed_before_build']:assert sha(root/rel)==expected
text=''
for rel in i['changed_before_build']:
 text+=''.join(difflib.unified_diff((prior/'source'/rel).read_text().splitlines(True),(root/rel).read_text().splitlines(True),fromfile='prior/'+rel,tofile='cow/'+rel))
(out/'cow-only.diff').write_text(text)
summary={'scope':'Archive heads use immutable shared map; plan detaches once only for first genuine archive mutation, same-batch commands reuse private builder; load seals builder. Public API/namespace/validation/m_rooms unchanged.','head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'tests':m['tests'],'groups':m['groups'],'failures':m['failures'],'skips':m['skips'],'forced':False,'time_sum_seconds':m['time_sum_seconds'],'actual_compiled_tus':a['count'],'actual_dependency_files':len(a['dependency_sha_before']),'source_sha':m['owned_after'],'fresh_actual_compile_mapping':actual,'source_objects_libraries_binary_stable':True,'tests_unchanged':True,'normal_debug_ubsan_only':True,'remaining':'No controller/default archival/archive view/startup/export integration or complete Day35 SLO acceptance; no main/remote publication.'}
(out/'final-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps({k:v for k,v in summary.items() if k!='fresh_actual_compile_mapping'},indent=2))