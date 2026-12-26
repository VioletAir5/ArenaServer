from pathlib import Path
import subprocess,time,json,hashlib,os,shutil,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-storage'/('regression-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True); sources=['services/storage/server.py','tests/storage/StorageRpcTest.py','tests/shared/runtime/ConfigTest.py','tests/runtime/ConfigDiscoveryIntegrationTest.py'];r={'source_before':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in sources},'steps':[]}
for p in sources: compile((root/p).read_bytes(),p,'exec')
r['syntax_checked']=sources
for test,timeout in [('RuntimeConfigPython',60),('StorageRpcAcceptance',120),('RuntimeConfigDiscovery',300)]:
 log=out/(test+'.log');xml=out/(test+'.xml');cmd=['ctest','--test-dir','build','-R','^'+test+'$','--output-on-failure','--output-junit',str(xml)];start=time.monotonic(); print(json.dumps({'start':test,'directory':str(out.relative_to(root))}),flush=True)
 with log.open('w') as f:
  try:status=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'}).returncode
  except subprocess.TimeoutExpired:status='wrapper-timeout'
 count=int(ET.parse(xml).getroot().attrib.get('tests',0)) if xml.exists() else 0
 step={'test':test,'argv':cmd,'exit':status,'seconds':time.monotonic()-start,'junit_test_count':count,'log':str(log.relative_to(root))};r['steps'].append(step);r['source_after']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in sources};r['source_stable']=r['source_before']==r['source_after']
 for scope in ['storage','runtime']:
  for path in (root/'build/tests'/scope).glob('*report*.json'):
   if path.stat().st_mtime>=time.time()-(time.monotonic()-start)-2:
    shutil.copyfile(path,out/path.name)
 (out/'evidence.json').write_text(json.dumps(r,indent=2));print(json.dumps(step),flush=True);print(log.read_text()[-8000:],flush=True)
 if status or count!=1:raise SystemExit(1)
print(json.dumps({'passed':True,'source_stable':r['source_stable'],'evidence':str((out/'evidence.json').relative_to(root))}),flush=True)