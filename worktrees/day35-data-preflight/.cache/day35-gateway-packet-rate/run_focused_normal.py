import hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback,xml.etree.ElementTree as ET
from pathlib import Path
S=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-data-preflight')
M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
B=M/'.cache/capacity-normal/normal-20261107-081030-292921-115519/build'
FILES={
 'tools/runtime/RunServices.py':'8304f1fc05979df8bc81e5a76d2fb8173f0864bee24fc072a8def8d4b0a582d7',
 'tests/lobby/ServiceSupervisorTest.py':'18ef0440e1a5724d7a13aa96bde89f8d2db284d86a922834815d1ab09e525a33',
 'services/gateway/app/main.cpp':'79ab247e4df550ad4540a30f2d95f4dd4f7961cc2195b7a69c2c0cb7ce8d9853',
 'services/gateway/app/StartupLimits.h':'5b8be629b1d098fcb9f88bfc2b1fbee984b9713b9ecb55a7f04e5c01a34f7530',
 'tests/gateway/net/PacketPolicyTest.cpp':'a8aa7192d9e54633db75da1ab7509e0ac97d0d78e1198539d8a5926508d14f87',
 'tests/gateway/net/ApplicationLifecycleIntegrationTest.py':'2460862649ea6e2a2dca0c1b3f709228a5a6a6814b9ea4d4a611876b89928f0d'}
R=S/'.cache/day35-gateway-packet-rate'/('normal-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()))
R.mkdir(); E={'scope':'focused existing Debug UBSan; Gateway production target + PacketPolicy standalone + invalid startup and four owned port-collision cases; not full fresh-header closure or Day35 acceptance','source_pins':FILES,'commands':[],'status':'running','pg':False,'fault_injection':False,'full_day35':False}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(): (R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def birth(pid):
 try:return Path('/proc',str(pid),'stat').read_text().split(') ',1)[1].split()[19]
 except FileNotFoundError:return None
def snapshot():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def checkpins(root):
 for f,h in FILES.items():assert sha(root/f)==h,(root,f)
def groupgone(pgid):
 try:os.killpg(pgid,0);return False
 except ProcessLookupError:return True
def cleanup(p,row):
 row['cleanup_required']=True
 if not groupgone(p.pid):
  os.killpg(p.pid,signal.SIGTERM)
  until=time.monotonic()+5
  while time.monotonic()<until:
   p.poll()
   if groupgone(p.pid):break
   time.sleep(.02)
  if not groupgone(p.pid):
   os.killpg(p.pid,signal.SIGKILL)
 if p.poll() is None:p.wait(timeout=5)
 row['cleanup_group_gone']=groupgone(p.pid);save()
def run(name,argv,cwd,timeout):
 log=R/(name+'.log');row={'name':name,'argv':list(map(str,argv)),'cwd':str(cwd)};E['commands'].append(row);save()
 with log.open('wb') as out:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(os.environ,UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1"))
  row.update(pid=p.pid,birth=birth(p.pid),pgid=p.pid);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:
   cleanup(p,row);raise
 row['reaped']=p.poll() is not None;row['pid_birth_remaining']=birth(p.pid)
 row['group_gone']=groupgone(p.pid)
 if not row['group_gone']:cleanup(p,row)
 row['log_sha256']=sha(log);save();assert 'runtime error:' not in log.read_text(errors='replace');assert row['rc']==0,(name,row['rc'],str(log));assert row['group_gone']
 return log
E['resources_before']=snapshot();save()
try:
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=M,text=True).strip()=='a23c3efe0815a7a8e59deb8e93ecb928344b358b'
 checkpins(S);checkpins(M)
 manifest=M/'.cache/day35-real-config-mirror-backup/manifest.json'
 E['mirror_backup_manifest']=str(manifest);E['mirror_backup_manifest_sha256']=sha(manifest)
 assert {x['path'] for x in json.loads(manifest.read_text())['files']}==set(FILES)
 changed=subprocess.check_output(['git','status','--porcelain'],cwd=M,text=True).splitlines()
 assert {x[3:] for x in changed}==set(FILES),changed
 save()
 log=run('build-gateway',['/usr/local/bin/cmake','--build',str(B),'--target','ArenaServer','--parallel','2','--verbose'],M,900)
 commands=[l for l in log.read_text().splitlines() if ' -c ' in l and 'g++' in l]
 E['actual_build_compile_commands']=commands;E['actual_build_compile_count']=len(commands)
 cc=next(x for x in json.loads((B/'compile_commands.json').read_text()) if x['file'].endswith('/PacketPolicyTest.cpp'))
 argv=shlex.split(cc['command']);idx=argv.index('-o');argv[idx+1]=str(R/'PacketPolicyTest.cpp.o');argv.extend(['-MD','-MF',str(R/'PacketPolicyTest.cpp.o.d')])
 run('compile-packet-policy',argv,Path(cc['directory']),180)
 E['test_dep_sha256']=sha(R/'PacketPolicyTest.cpp.o.d')
 linkdir=B/'services/gateway/app';args=shlex.split((linkdir/'CMakeFiles/ArenaServer.dir/link.txt').read_text())
 pos=args.index('-o');args[pos+1]=str(R/'packet-policy-tests');args.insert(1,'-no-pie')
 args=[str(R/'PacketPolicyTest.cpp.o') if a=='CMakeFiles/ArenaServer.dir/main.cpp.o' else a for a in args]
 args.extend([str(B/'lib/libgtest_main.a'),str(B/'lib/libgtest.a'),'-pthread'])
 run('link-packet-policy',args,linkdir,120)
 binaries={str(p):sha(p) for p in [R/'packet-policy-tests',linkdir/'ArenaServer']};E['binaries_before']=binaries;save()
 run('packet-policy',[R/'packet-policy-tests','--gtest_output=xml:'+str(R/'packet-policy.xml')],M,60)
 xml=ET.parse(R/'packet-policy.xml').getroot();cases=xml.findall('.//testcase');assert len(cases)==12,len(cases)
 assert int(xml.get('failures','0'))==0 and int(xml.get('disabled','0'))==0
 expected=set(re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)',(S/'tests/gateway/net/PacketPolicyTest.cpp').read_text()))
 assert {(x.get('classname'),x.get('name')) for x in cases}==expected
 E['packet_policy_cases']=[x.get('name') for x in cases];E['packet_policy_passed']=12
 run('invalid-startup',['python3','-B',M/'tests/gateway/net/ApplicationLifecycleIntegrationTest.py',linkdir/'ArenaServer','invalid'],M,60)
 E['application_lifecycle_invalid_passed']=True
 checkpins(S);checkpins(M);E['binaries_after']={p:sha(p) for p in binaries};assert E['binaries_after']==binaries
 E['resources_after']=snapshot();assert E['resources_before']==E['resources_after']
 E['status']='passed';save();print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'compile_count':E['actual_build_compile_count'],'passed':12,'invalid_startup':True}),flush=True)
except BaseException as exc:
 E['status']='failed';E['error']=repr(exc);E['traceback']=traceback.format_exc();E['resources_after']=snapshot();save();print(json.dumps({'evidence':str(R/'evidence.json'),'error':repr(exc)}),flush=True);raise
