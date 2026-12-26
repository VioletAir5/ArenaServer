from pathlib import Path
import subprocess,json,hashlib,time,os,signal,traceback,re,xml.etree.ElementTree as ET
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-control-stage-native-precheck')
D=S/'.cache/day35-control-stage-native-precheck'
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
R=D/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir()
bind=json.loads((D/'normal-binding-v2.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
E={'status':'running','scope':'FocusedDebugUBSan61(57RoomCoordinator+4RoomJobIndex) plusregisteredpure24; realTCP/ownedWALholds, notfull6role/publicSLO.','source_pins':bind['pins'],'root_extra':bind['root_extra'],'commands':[],'resources_before':snap(),'PG':False,'RoomSIGKILL':False}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def check():
 for f,h in bind['pins'].items():assert sha(S/f)==h and sha(M/f)==h
 for f,h in bind['root_extra'].items():assert sha(M/f)==h
 for f,h in bind['related_strict_wire_pins'].items():assert sha(M/f)==h
def gone(pid):
 try:os.killpg(pid,0);return False
 except ProcessLookupError:return True
def run(name,argv,timeout):
 row={'name':name,'argv':list(map(str,argv))};E['commands'].append(row);save()
 with (R/(name+'.log')).open('wb') as out:
  p=subprocess.Popen(row['argv'],cwd=M,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1',PYTHONDONTWRITEBYTECODE='1'))
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   if not gone(p.pid):os.killpg(p.pid,signal.SIGTERM)
   p.wait(timeout=5);raise
 row.update(reaped=True,group_gone=gone(p.pid),log_sha256=sha(R/(name+'.log')));save()
 txt=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc']==0 and row['group_gone'],(name,row['rc'],str(R/(name+'.log')),txt[-6000:])
 assert 'runtime error:' not in txt
 return txt
save()
try:
 check()
 run('configure',['/usr/local/bin/cmake','-S',M,'-B',B],90)
 run('build',['/usr/local/bin/cmake','--build',B,'--parallel','2','--target','arena_lobby_room_coordinator_tests'],300)
 elf=B/'tests/lobby/arena_lobby_room_coordinator_tests';E['binary_sha256']=sha(elf)
 new=['LegacyNativeN1DefersFrozenStageWithoutRejectedChurn','CachedNativeN1ResumesFrozenStageOnTheSameSource','LegacyNativeN1DefersLegacyAdoptionBeforeEncoding','CachedNativeN1ResumesLegacyAdoptionOnTheSameSource']
 run('new4',[elf,'--gtest_filter='+':'.join('RoomCoordinator.'+n for n in new),'--gtest_output=xml:'+str(R/'new4.xml')],90)
 x=ET.parse(R/'new4.xml').getroot();assert len(x.findall('.//testcase'))==4 and not x.findall('.//failure') and not x.findall('.//skipped') and int(x.get('disabled','0'))==0
 run('full61',[elf,'--gtest_output=xml:'+str(R/'full61.xml')],240)
 x=ET.parse(R/'full61.xml').getroot();cases=x.findall('.//testcase')
 expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(M/'tests/lobby/RoomCoordinatorTest.cpp').read_text()))
 assert len(cases)==61 and {(c.get('classname'),c.get('name')) for c in cases}==expected and not x.findall('.//failure') and not x.findall('.//skipped') and int(x.get('disabled','0'))==0
 log=run('registered-controller',['/usr/local/bin/ctest','--test-dir',B,'-R','^PublicFairnessControllerUnit$','-V','--output-on-failure'],45)
 assert 'Ran 24 tests' in log and '100% tests passed' in log
 check();assert sha(elf)==E['binary_sha256'];E['resources_after']=snap();assert E['resources_after']==E['resources_before']
 E.update(status='passed',focused_tests=61,new_smoke_tests=4,pure_controller_tests=24);save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'focused':61,'pure':24}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise
