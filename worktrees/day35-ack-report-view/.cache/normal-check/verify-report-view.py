
from pathlib import Path
import hashlib,json,subprocess
o=Path(__file__).resolve().parent;w=o.parents[1];d=w/'.cache/native-release'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
subprocess.run(['git','diff','--check'],cwd=w,check=True)
cases={
 'arena_normal_ack_observer_tests':['NormalAckObserver.ProductionCountAndInlineStorageAreFixed',
 'NormalAckObserver.OriginalFirstDueAndOrdinalsSelectEveryRoomOnce',
 'NormalAckObserver.T1IsExclusiveAndSelectedLateAcksRemainEligible',
 'NormalAckObserver.ComponentCallsNeverAllocatePerAckOrDuringFinalization'],
 'arena_normal_ack_operations_tests':['NormalAckOperationsTest.ExactArtifactIsIndependentlyDecodedAndPrivate',
 'NormalAckOperationsTest.AliasedOwnerOutlivesWrapperWithoutReportSnapshot',
 'NormalAckOperationsTest.IncompleteFinalDiagnosticPreservesAbsentP99'],
 'arena_lobby_service_tests':['LobbyServiceTest.NormalAckExactCohortRetainsRealAckTailsUntilPhysicalWalDrain']}
with (o/'rebuild-final.log').open('w') as q:subprocess.run(['cmake','--build',str(d),'--target',*cases,'-j','3'],cwd=w,stdout=q,stderr=subprocess.STDOUT,check=True)
results={}
for name,tests in cases.items():
 p=o/(name+'.json')
 cmd=[str(d/'tests/lobby'/name),'--gtest_filter='+':'.join(tests),'--gtest_output=json:'+str(p)]
 r=subprocess.run(cmd,cwd=w,capture_output=True,text=True,timeout=90)
 (o/(name+'.log')).write_text(r.stdout+r.stderr)
 if r.returncode: print(r.stdout[-2100:],r.stderr[-1000:],flush=True)
 r.check_returncode()
 stats=json.loads(p.read_text());assert stats['tests']==len(tests) and not stats['failures']
 results[name]={'count':len(tests),'cases':tests,'sha256':sha(p),'path':str(p)}
 print('passed',name,len(tests),flush=True)
cfg=o/'report-size.cpp'; exe=o/'report-size-candidate'
inc=['services/lobby/include','services/room/include','shared/include','domain/include']
subprocess.run(['/usr/bin/g++-15','-std=gnu++23',*['-I'+str(w/s) for s in inc],str(cfg),'-o',str(exe)],cwd=w,check=True)
old=int(subprocess.check_output([str(o/'report-size-baseline')],cwd=w,text=True).split()[0])
new=int(subprocess.check_output([str(exe)],cwd=w,text=True).split()[0])
assert new<2048 and old-new>200000
paths=subprocess.check_output(['git','diff','--name-only'],cwd=w,text=True).splitlines()
parent=subprocess.check_output(['git','rev-parse','HEAD'],cwd=w,text=True).strip()
e={'status':'passed','parent':parent,'tests':results,'scope':'Normal report final borrowed storage, exact binary artifact, and genuine service owner/WAL teardown',
 'report_bytes':{'baseline':old,'candidate':new,'removed':old-new},
 'heap_gate_qualified':False,'sources':{f:sha(w/f) for f in paths}}
p=o/'normal-report-view-verified.json';p.write_text(json.dumps(e,indent=2)+'\n')
print(e['report_bytes'],str(p),sha(p),flush=True)
