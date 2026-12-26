import pathlib,json,hashlib,xml.etree.ElementTree as ET,subprocess
root=pathlib.Path(__file__).resolve().parents[2];out=root/'.cache/archive-slice/normal-20261104-213847-green'
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
a=json.loads((out/'scope-audit.json').read_text());m=json.loads((out/'meta.json').read_text())
a['object_sha_after']={v['object']:sha(v['object']) for v in a['translation_units']}
assert all(v['object_sha']==a['object_sha_after'][v['object']] for v in a['translation_units'])
assert a['external_shared_libraries_uninstrumented']==a['external_sha_after']
assert a['static_libraries']==a['static_libraries_after']
for v in a['translation_units']:
 assert sha(v['source'])==v['source_sha']
xml=ET.parse(out/'junit.xml').getroot();summary={'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'owned_sha':m['owned_after'],'registered_count':m['test_count'],'failures':m['failures'],'skips':m['skipped'],'forced':False,'time_sum_seconds':sum(float(c.get('time','0')) for c in xml.findall('.//testcase')),'source_stable':True,'objects_libraries_binary_stable':True,'actual_compiled_tus':a['actual_tu_count'],'scope':'only Store target fresh normal build; store/shared/test compile UBSan per project, GTest normal per baseline; external shared libraries are uninstrumented boundaries','known_limits':['not integrated with canonical pruning/controller/manifest/load/export','duplicate can be Capacity at a full directory due conservative output reservation','caller retains receipt/pack under separate external budget','no ASan/TSan or full Day35 performance acceptance in this slice']}
(out/'scope-audit.json').write_text(json.dumps(a,indent=2));(out/'final-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))