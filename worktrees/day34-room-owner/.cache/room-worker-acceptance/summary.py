import json,xml.etree.ElementTree as ET
from pathlib import Path
out=Path(__file__).resolve().parent
build=json.loads((out/'build-6.json').read_text())
groups=[]
for label,name in [('wire-2','arena_room_wire_tests'),('worker-3','arena_room_worker_tests'),('runtime-1','arena_room_runtime_tests'),('journal-1','arena_atomic_journal_tests'),('client-2','arena_lobby_room_client_tests')]:
    evidence=json.loads((out/(label+'.json')).read_text());xml=ET.parse(out/(label+'.xml')).getroot()
    path=next(key for key in build['binaries'] if key.rsplit('/',1)[-1]==name)
    unchanged=evidence['binaries'][path]==build['binaries'][path]
    assert evidence['exit_code']==0 and unchanged
    groups.append({'label':label,'tests':int(xml.attrib['tests']),'failures':int(xml.attrib['failures']),'errors':int(xml.attrib['errors']),'binary':path,'binary_sha256':evidence['binaries'][path],'same_binary_as_final_build':unchanged,'source_manifest_sha256':evidence['source_before']['manifest_sha256']})
smoke=json.loads((out/'cli-smoke.json').read_text());assert smoke['exit_code']==0
report={'scope':'6 independent targets; no Legacy/Directory/Authority/full Day34 acceptance','base_commit':build['source_before']['head'],'final_source_manifest_sha256':build['source_before']['manifest_sha256'],'final_build':'build-6.json','groups':groups,'total_tests':sum(g['tests'] for g in groups),'real_process_smoke':'cli-smoke.json','binary_shas':build['binaries'],'red_evidence':['build-1','build-2','wire-1','client-1','worker-2'],'graph_sync':'pending: uncommitted source, parent owns commit and graph refresh'}
(out/'summary.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))