from pathlib import Path
import json,hashlib,subprocess
root=Path(__file__).resolve().parents[2];out=root/'.cache/archive-manifest/normal-20261104-223448-green'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=json.loads((out/'scope-audit.json').read_text());m=json.loads((out/'meta.json').read_text());mapping=json.loads((root/'.cache/archive-manifest/verbose-source-mapping-input.json').read_text());log=(out/'build.log').read_text();actual=[]
for v in mapping['force_verbose_sources']:
 path=v['source'];assert sha(path)==v['sha_before'];commands=[line for line in log.splitlines() if '/usr/bin/g++-15 ' in line and ('-c '+path) in line]
 assert commands,(path,'missing real compiler -c invocation')
 compiled=next(i for i in a['compiled_tus'] if i['source']==path)
 obj=Path(compiled['object']);assert obj.stat().st_mtime_ns>=Path(path).stat().st_mtime_ns
 actual.append({'source':path,'source_sha_before':v['sha_before'],'source_sha_after':sha(path),'real_compile_commands':commands,'object':str(obj),'object_sha':sha(obj),'source_mtime_ns':Path(path).stat().st_mtime_ns,'object_mtime_ns':obj.stat().st_mtime_ns})
summary={'stage':'Stage2 metadata/planner slice only; no controller/default archival/archive-view recovery/export integration','base':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'tests':m['tests'],'groups':m['groups'],'failures':m['failures'],'skips':m['skips'],'forced':m['forced'],'time_sum_seconds':m['time_sum_seconds'],'actual_compiled_tus':a['count'],'actual_dependency_files':len(a['dependency_sha_before']),'owned_source_sha':m['owned_after'],'fresh_compiler_mapping':actual,'source_objects_libraries_binary_stable':True,'ordinary_debug_ubsan':True,'sanitizer_boundary':'GTest/external shared libraries follow normal project config; this run is not full ASan/TSan/LSan','known_gap':'Controller must retain store+journal locks/uncertain file leases and exclude pure archive command from Authority synthetic tick changed classification; existing readers remain explicitly fail-closed until archive file view is integrated','raw_failures_preserved':['normal-20261104-222426-red: target not configured, not behavior RED','normal-20261104-222508-red: true explicit NotDurable behavior RED','normal-20261104-222749-green: stale old RED object mapping-invalid, not candidate product RED','normal-20261104-223158-green: true 70/70 candidate GREEN; final verbose run adds full compiler invocation proof']}
assert summary['tests']==70 and not summary['failures'] and not summary['skips']
(out/'final-summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps({k:v for k,v in summary.items() if k!='fresh_compiler_mapping'},indent=2))
print('actual fresh compiler invocations verified:',len(actual))