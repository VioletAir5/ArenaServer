from pathlib import Path
import subprocess,json,time,hashlib
p=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness"); out=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/boundary-shards-20261105-resume")
files=['tests/architecture/BoundaryContractTest.py','tests/architecture/CMakeLists.txt','tools/architecture/boundary_lint.py']
sha=lambda: {x:hashlib.sha256((p/x).read_bytes()).hexdigest() for x in files}
e={'source_before':sha(),'commands':[],'passed':False}
try:
 for label,cmd in [('configure',['cmake','-S','.','-B','build']),('ctest',['ctest','--test-dir','build','--output-on-failure','--no-tests=error','--parallel','1','--output-junit',str(out/'focused.xml'),'-R','^(ArchitectureBoundaryLint|ArchitectureBoundaryContract|ArchitectureBoundaryContractShard2)$']),('coverage',['python3',str(p/'.cache/day35-observability/boundary-shard-proposal/audit-shard-reports.py'),'--source',str(p/files[0]),'--first',str(p/'build/tests/architecture/boundary-contract-report.json'),'--second',str(p/'build/tests/architecture/boundary-contract-shard2-report.json'),'--junit',str(out/'focused.xml'),'--output',str(out/'coverage.json')])]:
  begin=time.monotonic()
  with (out/(label+'.log')).open('w') as log:
   child=subprocess.Popen(cmd,cwd=p,stdout=log,stderr=subprocess.STDOUT); code=child.wait()
  e['commands'].append({'label':label,'argv':cmd,'exit_code':code,'elapsed_seconds':time.monotonic()-begin,'pid':child.pid,'pid_gone':not Path('/proc/'+str(child.pid)).exists()})
  (out/'evidence.json').write_text(json.dumps(e,indent=2))
  if code:raise RuntimeError(label+' failed')
 e['source_after']=sha(); assert e['source_before']==e['source_after']
 e['passed']=True
except Exception as x:e['error']=repr(x)
finally:(out/'evidence.json').write_text(json.dumps(e,indent=2))
print(json.dumps(e))
