from pathlib import Path
import json,hashlib,subprocess,os,signal,shlex,re,traceback,shutil,importlib.util,sys,time
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;b=r/'build';o=Path((c/'active-validation.txt').read_text().strip());e=json.loads((o/'evidence.json').read_text());assert e['state']=='FORMAL_BUILD_PASS_GREEN_NOT_RUN';m=e['manifest'];sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def stable():assert all(sha(r/p)==v for p,v in e['source_before'].items()) and all(sha(r/p)==v for p,v in m['files'].items())
def run(label,args,cwd=r,expected=0,timeout=180,env=None):
 with (o/(label+'.log')).open('w') as f:
  p=subprocess.Popen(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);x={'label':label,'argv':list(map(str,args)),'pid':p.pid,'cwd':str(cwd)};e['commands'].append(x);save();print(json.dumps({'stage':label,'pid':p.pid,'out':str(o)}),flush=True)
  try:x['rc']=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   x['rc']=124
 x['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);x['group_gone']=False
 except ProcessLookupError:x['group_gone']=True
 save();assert x['rc']==expected,(label,x['rc'],expected);return (o/(label+'.log')).read_text()
def deps(path,cwd):
 d={}
 for token in shlex.split(path.read_text().replace('\\\n',' ').split(':',1)[1]):
  p=Path(token) if Path(token).is_absolute() else (cwd/token).resolve()
  if p.is_file():d[str(p.resolve())]=sha(p)
 return d
def bodymap(text):
 spec=importlib.util.spec_from_file_location('journal_readonly_cpp_mask',r/'tools/architecture/boundary_lint.py');mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod);masked=mod._cpp_code(text);assert len(masked)==len(text)
 result={}
 for x in re.finditer(r'\bTEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',masked):
  start=masked.index('{',x.end());level=1;end=start+1
  while level:
   if masked[end]=='{':level+=1
   elif masked[end]=='}':level-=1
   end+=1
  name='.'.join(x.groups());assert name not in result;result[name]=text[x.start():end]
 return result
try:
 stable();rows=[]
 for line in (o/'normal-build.log').read_text().splitlines():
  try:a=shlex.split(line)
  except ValueError:continue
  if '-c' not in a or '-o' not in a:continue
  cwd=Path(a[1]) if a[0]=='cd' else b;argv=a[a.index('&&')+1:] if '&&' in a else a;resolve=lambda n:Path(n) if Path(n).is_absolute() else (cwd/n).resolve()
  src=resolve(argv[argv.index('-c')+1]);obj=resolve(argv[argv.index('-o')+1]);dep=resolve(argv[argv.index('-MF')+1]);assert src.is_file() and obj.is_file() and dep.is_file();rows.append({'source':str(src),'source_sha':sha(src),'argv':argv,'cwd':str(cwd),'object':str(obj),'object_sha':sha(obj),'dep':str(dep),'dep_sha':sha(dep),'deps':deps(dep,b)})
 e['actual_compilations']=rows
 for p in ['shared/src/persistence/AtomicJournal.cpp','tests/shared/persistence/AtomicJournalTest.cpp']:assert any(x['source']==str(r/p) for x in rows),p
 co=next(x for x in rows if x['source']==str(r/'shared/src/persistence/AtomicJournal.cpp'));assert co['deps'][str(r/'shared/include/persistence/AtomicJournal.h')]==m['files']['shared/include/persistence/AtomicJournal.h']
 testsrc='tests/shared/persistence/AtomicJournalTest.cpp';old=bodymap(subprocess.check_output(['git','show','HEAD:'+testsrc],cwd=r,text=True));current=bodymap((r/testsrc).read_text());assert len(old)==25 and len(current)==31 and all(current[k]==v for k,v in old.items());e['old25_bodies_exact']=True;e['old25']=list(old)
 binary=b/'tests/shared/persistence/arena_atomic_journal_tests';inv=run('inventory',['ctest','--test-dir',str(b),'--show-only=json-v1']);names=[x['name'] for x in json.loads(inv)['tests'] if x.get('command') and x['command'][0]==str(binary)];assert len(names)==len(set(names))==31 and set(names)==set(current);e['registered']=names
 linkfile=binary.parent/'CMakeFiles/arena_atomic_journal_tests.dir/link.txt';originalLink=shlex.split(linkfile.read_text());archive=b/'shared/libarena_shared.a';formal=[binary,linkfile,archive];inputs={}
 for x in rows:
  formal.extend([Path(x['object']),Path(x['dep'])]);inputs.update(x['deps'])
 for arg in originalLink:
  if arg.endswith('.a') or '.so' in arg:
   p=Path(arg) if Path(arg).is_absolute() else (binary.parent/arg).resolve()
   if p.is_file():formal.append(p)
 for p in re.findall(r'(/[^\s()]+)',subprocess.check_output(['ldd',str(binary)],text=True)):
  q=Path(p)
  if q.is_file():formal.append(q.resolve())
 e['formal_before']={str(p):sha(p) for p in formal};e['inputs_before']=inputs
 data=(r/'shared/src/persistence/AtomicJournal.cpp').read_bytes();needle=b'if (!onWriter && accepting && charge &&';assert data.count(needle)==1;redsrc=o/'AtomicJournal.reclamation-disabled.cpp';redsrc.write_bytes(data.replace(needle,b'if (false && !onWriter && accepting && charge &&',1));e['red_source_sha']=sha(redsrc)
 obj=o/'AtomicJournal.cpp.o';dep=o/'AtomicJournal.cpp.o.d';args=[str(redsrc) if a==co['source'] else a for a in co['argv']]
 for flag,value in [('-o',obj),('-MF',dep),('-MT',obj)]:args[args.index(flag)+1]=str(value)
 assert any('sanitize=undefined' in x for x in args);run('compile-private-red',args,Path(co['cwd']))
 redarchive=o/'libarena_shared.red.a';shutil.copyfile(archive,redarchive);members=subprocess.check_output(['ar','t',str(archive)],text=True).splitlines();assert len(members)==19 and len(set(members))==19 and members.count('AtomicJournal.cpp.o')==1
 digest=lambda a,n:hashlib.sha256(subprocess.check_output(['ar','p',str(a),n])).hexdigest();memberbefore={n:digest(archive,n) for n in members};run('replace-private-member',['ar','rcs',str(redarchive),str(obj)]);memberafter={n:digest(redarchive,n) for n in members};assert subprocess.check_output(['ar','t',str(redarchive)],text=True).splitlines()==members;assert all(memberafter[n]==v for n,v in memberbefore.items() if n!='AtomicJournal.cpp.o');assert memberafter['AtomicJournal.cpp.o']==sha(obj) and memberafter['AtomicJournal.cpp.o']!=memberbefore['AtomicJournal.cpp.o'];e['archive_member_before']=memberbefore;e['archive_member_after']=memberafter
 elf=o/'journal-red';link=[str(redarchive) if Path(a).name=='libarena_shared.a' else a for a in originalLink];assert str(redarchive) in link;link[link.index('-o')+1]=str(elf);link+=['-Wl,-Map='+str(o/'red.map')];run('link-private-red',link,binary.parent)
 maptext=(o/'red.map').read_text();assert str(redarchive)+'(AtomicJournal.cpp.o)' in maptext and str(archive)+'(AtomicJournal.cpp.o)' not in maptext;assert 'libarena_shared.a(' not in maptext
 e['private_compile']={'argv':args,'dep':str(dep),'dep_sha':sha(dep),'deps':deps(dep,Path(co['cwd'])),'object_sha':sha(obj),'archive_sha':sha(redarchive),'elf_sha':sha(elf),'link_argv':link};assert e['private_compile']['deps'][str(r/'shared/include/persistence/AtomicJournal.h')]==m['files']['shared/include/persistence/AtomicJournal.h']
 assert all(sha(p)==v for p,v in e['formal_before'].items());stable();e['state']='PRIVATE_CAUSAL_RED_RUNNING';save()
 case='AtomicJournalTest.LastOwnerReaderDeletesItsDetachedMapOnTheWriter';d=o/'private-ctest';d.mkdir();raw=o/'red-gtest.xml';(d/'CTestTestfile.cmake').write_text(f'add_test("{case}" "{elf}" "--gtest_filter={case}" "--gtest_output=xml:{raw}")\nset_tests_properties("{case}" PROPERTIES WORKING_DIRECTORY "{binary.parent}" TIMEOUT 30)\n')
 env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS'];start=time.monotonic();run('private-red-test',['ctest','--test-dir',str(d),'--parallel','1','--output-on-failure','--no-tests=error','--output-junit',str(o/'red-junit.xml')],expected=8,timeout=60,env=env);e['red_seconds']=time.monotonic()-start
 tc=ET.parse(raw).getroot().findall('.//testcase');assert len(tc)==1;tc=tc[0];assert tc.attrib['classname']+'.'+tc.attrib['name']==case and tc.attrib['status']=='run' and tc.attrib['result']=='completed' and tc.find('skipped') is None
 failures=[x.text or x.attrib.get('message','') for x in tc.findall('failure')];e['failures']=failures;eq=[f for f in failures if 'watched.observed.thread.load()' in f and '\n  writer' in f];ne=[f for f in failures if 'ownerThread' in f and 'watched.observed.thread.load()' in f];assert len(eq)==len(ne)==1 and len(failures)==4,failures
 tids=[int(x) for x in re.findall(r'Which is: (-?\d+)',eq[0])];assert len(tids)==2 and tids[0]>0 and tids[1]>0 and tids[0]!=tids[1],eq
 match=re.search(r'actual: (\d+) vs (\d+)',ne[0]);assert match and int(match.group(1))==int(match.group(2))==tids[0],ne
 assert any('watched.observed.calls.load()' in f and 'Which is: 1' in f and '\n  0' in f for f in failures)
 assert any('reclaimPending' in f and 'Which is: 0' in f and '\n  1' in f for f in failures)
 cases=ET.parse(o/'red-junit.xml').getroot().findall('.//testcase');assert len(cases)==1 and cases[0].attrib['name']==case and cases[0].find('failure') is not None and cases[0].find('skipped') is None
 e['causal_red']={'classification':'GENUINE_BEHAVIOR_RED','case':case,'completed_cases':1,'failure_assertions':4,'actual_deletion_TID':tids[0],'actual_writer_TID':tids[1],'actual_owner_TID':int(match.group(2)),'setup_passed':True,'crash_or_timeout':False,'failure_messages':failures}
 stable();e['formal_stable']=all(sha(p)==v for p,v in e['formal_before'].items());e['inputs_stable']=all(sha(p)==v for p,v in inputs.items());e['owned_live_elfs']=[]
 for q in Path('/proc').iterdir():
  if not q.name.isdigit():continue
  try:
   if str((q/'exe').resolve()) in [str(binary),str(elf)]:e['owned_live_elfs'].append(int(q.name))
  except OSError:pass
 assert e['formal_stable'] and e['inputs_stable'] and not e['owned_live_elfs'] and all(x['pid_gone'] and x['group_gone'] for x in e['commands']) and not e['forced'];e['source_stable']=True;e['state']='CAUSAL_PRIVATE_RED_CONFIRMED_GREEN_NOT_RUN'
except Exception as ex:e.update(state='RED_TOOL_OR_UNEXPECTED_FAILURE_NO_RETRY',error=repr(ex));(o/'red-error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(o),'causal_red':e.get('causal_red'),'error':e.get('error'),'green_run':False}),flush=True)
 if e['state']!='CAUSAL_PRIVATE_RED_CONFIRMED_GREEN_NOT_RUN':raise SystemExit(1)
