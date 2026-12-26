import hashlib,json,os,subprocess,time
import xml.etree.ElementTree as ET
from pathlib import Path
root=Path.cwd();out=root/'.cache/day34-real/process-smoke-2';out.mkdir(parents=True,exist_ok=True)
files=[]
for folder in ['services','shared','domain','tests/lobby','tests/room','tests/auth','tests/storage','tests/shared/clock']:
 for path in (root/folder).rglob('*'):
  if path.is_file() and path.suffix in {'.cpp','.h','.proto','.py','.txt','.json'} and 'build' not in path.parts:files.append(path)
def manifest():
 values={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(files))}
 return {'files':values,'sha256':hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()}
binaries=['services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/auth/ArenaAuth','services/lobby/arena_replay_export','services/room/arena_replay']
report={'base_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'uncommitted':True,'scope':'real six-process LobbyProcessAcceptance; not 1000 migrations or phase-fault acceptance','started_unix_ns':time.time_ns(),'source_before':manifest(),'binaries':{name:hashlib.sha256((root/'build'/name).read_bytes()).hexdigest() for name in binaries}}
command=['ctest','--test-dir','build','-R','^LobbyProcessAcceptance$','--output-on-failure','--output-junit',str(out/'junit.xml')]
report['command']=command
with (out/'ctest.log').open('wb') as log:
 try:code=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=220).returncode
 except subprocess.TimeoutExpired:code=124
tree=ET.parse(out/'junit.xml').getroot()
test_count=int(tree.attrib.get('tests','0'))
report.update(exit_code=code,test_count=test_count,accepted=code==0 and test_count==1,source_after=manifest(),finished_unix_ns=time.time_ns())
if test_count!=1:code=1
report['source_unchanged']=report['source_before']==report['source_after']
(out/'evidence.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'exit_code':code,'test_count':test_count,'source_unchanged':report['source_unchanged'],'log':str(out/'ctest.log'),'report':str(out/'evidence.json')}),flush=True)
print((out/'ctest.log').read_text(errors='replace')[-6000:],flush=True)
raise SystemExit(code)