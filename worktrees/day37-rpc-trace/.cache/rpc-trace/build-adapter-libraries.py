from pathlib import Path
import json,hashlib,subprocess,os,time,signal,traceback
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day37-rpc-trace');c=r/'.cache/rpc-trace';p=json.loads((c/'plan-20261107-065042-058402-108553.json').read_text());b=Path(p['build']);out=c/('adapter-build-'+str(os.getpid()));out.mkdir()
def sha(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def res():return [len(list(Path('/proc/self/fd').iterdir())),len(list(Path('/proc/self/task').iterdir()))]
def ident(pid):
 try:
  z=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();return [pid,int(z[19]),int(z[2])]
 except OSError:return None
assert all(sha(k)==v for k,v in p['pins'].items());e={'scope':'Incremental fresh-build adapter libraries only; no additional tests/products/PG/fault/SLO','pins_before_stable':True,'resource_before':res(),'signals':[]};old=json.loads((Path(p['out'])/'evidence.json').read_text());before={str(f):sha(f) for f in b.rglob('*.o')};cmd=['/usr/local/bin/cmake','--build',str(b),'--target','arena_gateway','arena_lobby_storage','--parallel','2','--verbose'];e['argv']=cmd
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
with (out/'build.log').open('w') as log:
 child=subprocess.Popen(cmd,cwd=r,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['child_identity']=ident(child.pid);save();print(json.dumps({'pid':e['child_identity'],'out':str(out)}),flush=True)
 try:e['exit_code']=child.wait(timeout=300)
 except subprocess.TimeoutExpired:
  e['timed_out']=True
  for sig in [signal.SIGTERM,signal.SIGKILL]:
   if ident(child.pid)==e['child_identity'] and os.getpgid(child.pid)==child.pid:os.killpg(child.pid,sig);e['signals'].append(int(sig))
   try:e['exit_code']=child.wait(timeout=5);break
   except subprocess.TimeoutExpired:pass
e['pins_after_stable']=all(sha(k)==v for k,v in p['pins'].items());e['old_objects_stable']=all(sha(k)==v for k,v in before.items());e['old_component_binaries_stable']=all(sha(k)==v for k,v in old['artifacts'].items() if k.endswith(('/arena_rpc_client_tests','/arena_rpc_server_tests','/arena_rpc_trace_tests','/arena_logging_tests')));e['new_objects']={str(f):sha(f) for f in b.rglob('*.o') if str(f) not in before};e['new_library_sha256']={str(f):sha(f) for f in b.rglob('*.a') if str(f) not in old['artifacts']};e['resource_after']=res();e['child_gone']=ident(child.pid) is None;e['live_child_group']=[z for f in Path('/proc').iterdir() if f.name.isdecimal() for z in [ident(int(f.name))] if z and z[2]==child.pid];e['status']='ADAPTER_LIBRARIES_BUILT_NOT_BUSINESS_TESTED' if e.get('exit_code')==0 and not e.get('timed_out') and e['pins_after_stable'] and e['old_objects_stable'] and e['old_component_binaries_stable'] and e['resource_before']==e['resource_after'] and not e['live_child_group'] else 'FAILED_PRESERVED';save();print(json.dumps({'status':e['status'],'out':str(out),'new_objects':len(e['new_objects']),'new_libraries':len(e['new_library_sha256']),'evidence_sha256':sha(out/'evidence.json')}),flush=True);raise SystemExit(0 if e['status']=='ADAPTER_LIBRARIES_BUILT_NOT_BUSINESS_TESTED' else 1)
