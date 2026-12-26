from pathlib import Path
import json,hashlib,os,subprocess,signal,xml.etree.ElementTree as ET,re
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day37-log-socket');c=r/'.cache/log-socket';review=json.loads((c/'source-review.json').read_text());out=c/('normal-'+str(os.getpid()));out.mkdir();b=out/'build';xml=out/'socket.xml'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def res():return [len(list(Path('/proc/self/fd').iterdir())),len(list(Path('/proc/self/task').iterdir()))]
def ident(pid):
 try:
  z=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();return [pid,int(z[19]),int(z[2])]
 except OSError:return None
pins={str(r/k):v for k,v in review['source_pins'].items()}
for x in ['CMakeLists.txt','shared/include/logging/StructuredLog.h','shared/src/logging/StructuredLog.cpp']:pins[str(r/x)]=sha(r/x)
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==review['base_commit'];assert all(sha(k)==v for k,v in pins.items());e={'status':'RUNNING','source_pins':pins,'resource_before':res(),'scope':'ordinary Debug inheritedUBSan four SocketLogSink tests only; no RPC/business/PG/SLO','commands':[]}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
cmds=[('configure',120,['/usr/local/bin/cmake','-S',str(r),'-B',str(b),'-G','Unix Makefiles','-DCMAKE_BUILD_TYPE=Debug','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DCMAKE_C_COMPILER=/usr/bin/gcc-15','-DCMAKE_CXX_FLAGS=','-DCMAKE_C_FLAGS=','-DCMAKE_EXE_LINKER_FLAGS=','-DARENA_ENABLE_UBSAN=ON','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DFETCHCONTENT_FULLY_DISCONNECTED=ON','-DBUILD_GMOCK=OFF']),('build',180,['/usr/local/bin/cmake','--build',str(b),'--target','arena_log_socket_tests','--parallel','2','--verbose']),('cpp4',20,[str(b/'tests/shared/logging/arena_log_socket_tests'),'--gtest_output=xml:'+str(xml)])]
try:
 for name,timeout,cmd in cmds:
  row={'name':name,'argv':cmd,'signals':[]};e['commands'].append(row)
  with (out/(name+'.log')).open('w') as log:
   p=subprocess.Popen(cmd,cwd=r,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);row['identity']=ident(p.pid);save();print(json.dumps({'phase':name,'pid':row['identity'],'out':str(out)}),flush=True)
   try:row['exit_code']=p.wait(timeout=timeout)
   except subprocess.TimeoutExpired:
    row['timed_out']=True
    for sig in [signal.SIGTERM,signal.SIGKILL]:
     if ident(p.pid)==row['identity'] and os.getpgid(p.pid)==p.pid:os.killpg(p.pid,sig);row['signals'].append(int(sig))
     try:row['exit_code']=p.wait(timeout=5);break
     except subprocess.TimeoutExpired:pass
  row['live_group']=[z for f in Path('/proc').iterdir() if f.name.isdecimal() for z in [ident(int(f.name))] if z and z[2]==p.pid];save();assert row.get('exit_code')==0 and not row.get('timed_out') and not row['live_group']
 t=ET.parse(xml);names=[z.attrib['classname']+'.'+z.attrib['name'] for z in t.findall('.//testcase')];expected=['SocketLogSinkTest.'+n for n in re.findall(r'TEST\s*\(\s*SocketLogSinkTest\s*,\s*(\w+)\s*\)',(r/'tests/shared/logging/SocketLogSinkTest.cpp').read_text())];assert len(names)==len(expected)==4 and sorted(names)==sorted(expected) and not any(t.findall('.//'+x) for x in ['failure','error','skipped']);e['cases']=names;e['xml_sha256']=sha(xml);e['status']='SOCKET4_ORDINARY_PASS'
except BaseException as error:e['status']='FAILED_PRESERVED';e['error']=repr(error)
finally:
 e['source_stable']=all(sha(k)==v for k,v in pins.items());e['resource_after']=res();e['artifacts']={str(f):sha(f) for pat in ['**/*.o','**/*.a','**/*.d','**/flags.make','**/link.txt','CMakeCache.txt','compile_commands.json','tests/shared/logging/arena_log_socket_tests'] for f in b.glob(pat) if f.is_file()}
 if not(e['source_stable'] and e['resource_before']==e['resource_after']):e['status']='FAILED_PRESERVED'
 save();print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'source_stable':e['source_stable'],'resources':(e['resource_before'],e['resource_after'])}),flush=True)
raise SystemExit(0 if e['status']=='SOCKET4_ORDINARY_PASS' else 1)
