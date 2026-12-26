from pathlib import Path
import subprocess,shlex,json,time,hashlib,xml.etree.ElementTree as ET
root=Path.cwd();built=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');base='377c1e9733df4b5a85838c27843688b4912dc792';out=root/'.cache/day35-fairness'/('registry-validation-focused-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir();sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
sources=['services/lobby/src/OnlineRegistry.cpp','services/lobby/include/lobby/OnlineRegistry.h','services/lobby/src/LobbyAuthority.cpp','tests/lobby/OnlineRegistryRecoveryTest.cpp','tests/lobby/LobbyAuthorityTest.cpp'];before={n:sha(root/n) for n in sources}
build=built/'build/tests/lobby';opts={}
for line in (build/'CMakeFiles/arena_lobby_authority_tests.dir/flags.make').read_text().splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);opts[k]=shlex.split(v)
def include(arg):
 old=str(built)
 return arg if arg.startswith('-I'+old+'/build/') else arg.replace(old,str(root))
common=['/usr/bin/g++-15']+opts['CXX_DEFINES']+[include(x) for x in opts['CXX_INCLUDES']]+opts['CXX_FLAGS']
commands=[(name,common+['-c',str(root/src),'-o',str(out/(name+'.o'))],root) for name,src in [('Registry','services/lobby/src/OnlineRegistry.cpp'),('Authority','services/lobby/src/LobbyAuthority.cpp'),('RecoveryTest','tests/lobby/OnlineRegistryRecoveryTest.cpp'),('AuthorityTest','tests/lobby/LobbyAuthorityTest.cpp')]]
# Each inherited test object is explicitly checked against its original source.
reused_tests=['tests/lobby/VerifiedSessionTest.cpp','tests/auth/AuthSessionTest.cpp','tests/auth/PasswordAdaptersTest.cpp','tests/auth/OnlineRegistryTest.cpp','tests/auth/OnlineRegistryMaintenanceTest.cpp','tests/auth/OnlineProtocolTest.cpp'];reused_test_sources={}
for n in reused_tests:
 expected=subprocess.check_output(['git','show',base+':'+n],cwd=root)
 assert (built/n).read_bytes()==expected and (root/n).read_bytes()==expected,'changed source behind inherited test object: '+n
 reused_test_sources[n]=hashlib.sha256(expected).hexdigest()
configs=[('recovery',build,'arena_verified_session_tests','CMakeFiles/arena_verified_session_tests.dir/OnlineRegistryRecoveryTest.cpp.o','RecoveryTest.o',['Registry.o']),('authority',build,'arena_lobby_authority_tests','CMakeFiles/arena_lobby_authority_tests.dir/LobbyAuthorityTest.cpp.o','AuthorityTest.o',['Registry.o','Authority.o']),('auth_base',built/'build/tests/auth','arena_auth_tests',None,None,['Registry.o'])]
libs={};object_hashes={}
for label,cwd,target,old_object,new_object,overrides in configs:
 link=shlex.split((cwd/('CMakeFiles/'+target+'.dir/link.txt')).read_text())
 if old_object:link[link.index(old_object)]=str(out/new_object)
 link[link.index('-o')+1]=str(out/label)
 for name in overrides:link.insert(link.index('-o'),str(out/name))
 for token in link:
  path=(cwd/token).resolve()
  if token.endswith(('.a','.so')) and path.is_file():libs[str(path)]=sha(path)
  elif token.endswith('.o') and not str(path).startswith(str(out)) and path.is_file():object_hashes[str(path)]=sha(path)
 commands.append(('link-'+label,link,cwd))
evidence=dict(stage='prepared focused overrides',head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),scope='new Registry and Authority production TUs; new Recovery and Authority test TUs; separate inherited auth/VerifiedSession test objects source-verified against377; other immutable377 libraries. Not whole-tree377 or a CMake full build.',source_hashes_before=before,reused_test_sources=reused_test_sources,reused_test_object_hashes=object_hashes,library_hashes_before=libs,runs=[],configurations=[dict(name=a,overrides=o) for a,_,_,_,_,o in configs]);(out/'start.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps({'starting':'registry focused override compile','directory':str(out)}),flush=True)
for label,cmd,cwd in commands:
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,timeout=120)
 evidence['runs'].append(dict(label=label,command=cmd,exit_code=r.returncode,elapsed=time.monotonic()-start));print(json.dumps(evidence['runs'][-1] | {'command':'recorded in evidence'}),flush=True)
 if r.returncode:
  evidence['stage']='failed '+label;(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print((out/(label+'.log')).read_text()[-10000:]);raise SystemExit(r.returncode)
results=[]
for label,_,_,_,_,_ in configs:
 cmd=[str(out/label),'--gtest_output=xml:'+str(out/(label+'.xml'))];start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=120)
 rows=[]
 if (out/(label+'.xml')).exists():
  for t in ET.parse(out/(label+'.xml')).getroot().findall('.//testcase'):rows.append(dict(name=t.attrib['classname']+'.'+t.attrib['name'],failed=t.find('failure') is not None,skipped=t.find('skipped') is not None))
 result=dict(label=label,command=cmd,exit_code=r.returncode,elapsed=time.monotonic()-start,total=len(rows),failed=[v['name'] for v in rows if v['failed'] or v['skipped']],tests=rows);results.append(result);print(json.dumps({k:v for k,v in result.items() if k not in ('tests','command')}),flush=True)
 if r.returncode:print((out/(label+'.log')).read_text()[-12000:])
evidence['tests']=results;evidence['source_hashes_after']={n:sha(root/n) for n in sources};evidence['sources_unchanged']=before==evidence['source_hashes_after'];evidence['library_hashes_after']={n:sha(Path(n)) for n in libs};evidence['libraries_unchanged']=libs==evidence['library_hashes_after'];evidence['passed']=evidence['sources_unchanged'] and evidence['libraries_unchanged'] and all(r['exit_code']==0 and r['total'] and not r['failed'] for r in results);evidence['stage']='focused verified' if evidence['passed'] else 'focused failed';(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps({k:evidence[k] for k in ['stage','passed','sources_unchanged','libraries_unchanged']}));print(str(out/'evidence.json'));raise SystemExit(0 if evidence['passed'] else 1)