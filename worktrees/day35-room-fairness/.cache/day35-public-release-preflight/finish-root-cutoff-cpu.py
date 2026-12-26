
from pathlib import Path
import hashlib,json,os,subprocess,time
from xml.etree import ElementTree as ET
r=Path('/home/wzt/ArenaServer');c=r/'.cache/worktrees/day35-room-fairness';m=c.parent/'day35-capacity-plan'
d=c/'.cache/day35-public-release-preflight'
old=d/'refresh-cutoff-cpu-20261120-031403/evidence.json'
s=json.loads(old.read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
resources=lambda: {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
before=resources()
assert s['state']=='building' and s['test_total']==198 and not s['test_failed']
assert s['commands'][-1]['name']=='exact_cutoff' and s['commands'][-1]['rc']==0
assert int(ET.parse(old.with_name('exact_cutoff.xml')).getroot().attrib['tests'])==3
for cmd in s['commands']:
 assert cmd['rc']==0 and cmd['log_sha256']==sha(old.with_name(cmd['name']+'.log'))
for name,row in s['tests'].items():assert row['xml_sha256']==sha(old.with_name(name+'.xml'))
head='fb8ef311282ac697375973e08682bb326230d163'
assert s['mirror_head']==head
for p in (c,m):
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=p,text=True).strip()==head
 assert not subprocess.check_output(['git','status','--porcelain'],cwd=p,text=True)
 assert all(sha(p/file)==h for file,h in s['source_pins'].items())
b=Path(s['build_directory'])
assert sha(b/'compile_commands.json')==s['compiler_commands_sha256']
assert all(sha(p)==h for p,h in s['MD_closure'].items())
assert all(sha(b/p)==h for p,h in s['ELFs'].items())
x=d/('finish-cutoff-cpu-'+time.strftime('%Y%m%d-%H%M%S'));x.mkdir(mode=0o700)
argv=[str(b/'tests/lobby/arena_room_migration_tests'),'--gtest_output=xml:'+str(x/'exact_cutoff.xml'),
      '--gtest_filter='+':'.join(('RoomMigrationTest.AcceptCostMatchesFullPlannerAndNeverChangesItsSeed',
                                 'RoomMigrationTest.IntermediateWireLimitIsExactAndCannotBeRepairedByLaterPruning',
                                 'RoomEncodingScratchTest.WireBoundariesMatchBatchedAndSequentialCanonicalDurability',
                                 'CutoffBudget.ExactDualBoundsAreAtomicAndDuplicateOrWithdrawalPreservesOverlay'))]
exe_sha=sha(argv[0])
start=time.monotonic()
with (x/'exact_cutoff.log').open('wb') as f:
 p=subprocess.run(argv,cwd=m,env={k:v for k,v in os.environ.items() if not k.startswith('LD_')},stdout=f,stderr=subprocess.STDOUT,timeout=90)
duration=time.monotonic()-start
assert p.returncode==0
xml=x/'exact_cutoff.xml';g=ET.parse(xml).getroot()
assert [int(g.attrib[k]) for k in ('tests','failures','errors','disabled')]==[4,0,0,0]
actual={t.attrib['classname']+'.'+t.attrib['name'] for t in g.findall('.//testcase')}
assert actual==set(argv[2].split('=',1)[1].split(':'))
assert sha(argv[0])==exe_sha
assert all(sha(p)==h for p,h in s['MD_closure'].items())
assert all(sha(b/p)==h for p,h in s['ELFs'].items())
s['previous_release_preflight']={'path':str(old),'sha256':sha(old),'reason':'First filter used wrong GTest fixture name for one case, passed three cases, and stopped at expected four-case count gate.'}
s['commands'].append({'name':'exact_cutoff_completed','argv':argv,'cwd':str(m),'rc':p.returncode,'seconds':duration,'log_sha256':sha(x/'exact_cutoff.log'),'test_binary_sha256':exe_sha})
s['tests']['exact_cutoff']={'total':4,'failed':0,'xml_sha256':sha(xml)}
s['test_total']=202
after=resources()
assert after==before
s['additional_case_process_resources']={'before':before,'after':after}
s['state']='ordinary_passed_not_acceptance'
p=x/'evidence.json';p.write_text(json.dumps(s,indent=2)+'\n')
(d/'latest-cutoff-cpu.json').write_text(json.dumps({'evidence':str(p),'sha256':sha(p)},indent=2)+'\n')
print(p,sha(p),flush=True)
