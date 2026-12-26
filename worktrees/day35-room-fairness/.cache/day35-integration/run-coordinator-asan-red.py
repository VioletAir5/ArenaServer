from pathlib import Path
import hashlib,json,subprocess,sys,time,shlex,os
root=Path.cwd();build=root/'build-asan'
out=root/'.cache/day35-integration'/('coordinator-asan-red-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
oldpath=root/'.cache/day35-worker/asan-20261104-175526/compiled-scope-audit.json'
old=json.loads(oldpath.read_text());checked=[]
for t in old['translation_units']:
 source=Path(t['translation_unit']);obj=Path(t['object'])
 assert sha(source)==t['source_sha256'],'changed inherited TU '+str(source)
 assert sha(obj)==t['object_sha256'],'changed inherited object '+str(obj)
 checked.append(dict(source=str(source),source_sha256=sha(source),object=str(obj),object_sha256=sha(obj)))
files=subprocess.check_output(['git','ls-files','-z']).decode().split('\0')
native=[n for n in files if n and (Path(n).suffix in {'.h','.hpp','.cpp','.cc','.c','.proto'} or Path(n).name in {'CMakeLists.txt','CMakePresets.json'})]
before={n:sha(root/n) for n in native}
frozen=['services/lobby/src/LobbyAuthority.cpp','services/lobby/include/lobby/LobbyAuthority.h','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']
for n in frozen:(out/Path(n).name).write_bytes((root/n).read_bytes())
e=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),scope='Fresh normal ASan/UBSan CMake Coordinator target; old fixture source frozen; native project dependency closure fully instrumented; system shared libraries external.',source_hashes_before=before,frozen_sources={n:sha(root/n) for n in frozen},reused_worker_manifest=str(oldpath),reused_worker_tus_verified=checked,commands=[])
(out/'pre-build.json').write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps({'directory':str(out),'reused_worker_tus_sha_matched':len(checked),'stage':'normal ASan CMake -j2 started'}),flush=True)
def run(label,cmd,timeout,env=None):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,env=env)
 row=dict(label=label,command=cmd,exit_code=r.returncode,elapsed=time.monotonic()-start);e['commands'].append(row)
 print(json.dumps(row),flush=True);(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');return r.returncode
if run('build',['cmake','--build','build-asan','--target','arena_lobby_room_coordinator_tests','-j2'],900):
 print((out/'build.log').read_text()[-18000:],flush=True);sys.exit(1)
# Derive actual linked static dependency closure and exact object compile commands.
target=build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
cmd=shlex.split(target.read_text());cwd=target.parents[2]
archives={};objects=set();system=[]
for token in cmd:
 p=(cwd/token).resolve()
 if token.endswith('.a') and p.exists():archives[str(p)]=sha(p)
 elif token.endswith('.o') and p.exists():objects.add(str(p))
 elif token.endswith('.so') or token.startswith('-l'):system.append(token)
archive_links={}
for link in build.rglob('link.txt'):
 tokens=shlex.split(link.read_text());where=link.parents[2]
 if tokens and Path(tokens[0]).name in ('ar','gcc-ar','gcc-ar-15'):
  outputs=[(where/t).resolve() for t in tokens if t.endswith('.a')]
  if outputs:archive_links[str(outputs[0])]=(tokens,where)
for archive in archives:
 assert archive in archive_links,'archive build provenance missing '+archive
 tokens,where=archive_links[archive]
 for token in tokens:
  if token.endswith('.o'):objects.add(str((where/token).resolve()))
compiles=json.loads((build/'compile_commands.json').read_text());byobj={}
for c in compiles:
 args=shlex.split(c['command']) if 'command' in c else c['arguments']
 if '-o' in args:byobj[str((Path(c['directory'])/args[args.index('-o')+1]).resolve())]=(c,args)
rows=[]
for obj in sorted(objects):
 assert obj in byobj,'missing compile command '+obj
 c,args=byobj[obj];flags=' '.join(args)
 assert '-fsanitize=address,undefined' in flags,'missing full project sanitizer flags '+obj
 rows.append(dict(object=obj,object_sha256=sha(obj),source=c['file'],source_sha256=sha(c['file']),command=c.get('command',args),directory=c['directory']))
audit=dict(link_command=cmd,translation_unit_count=len(rows),translation_units=rows,archives=archives,external_system_shared_boundaries=system,binary_sha256=sha(build/'tests/lobby/arena_lobby_room_coordinator_tests'))
(out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
e['compiled_scope_audit']=str(out/'compiled-scope-audit.json');e['binary_sha256']=audit['binary_sha256']
env=os.environ.copy();env['ASAN_OPTIONS']='halt_on_error=1:abort_on_error=1:detect_leaks=1';env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
e['sanitizer_options']={k:env[k] for k in ('ASAN_OPTIONS','UBSAN_OPTIONS')}
binary=build/'tests/lobby/arena_lobby_room_coordinator_tests'
test=[str(binary),'--gtest_filter=RoomCoordinator.LostSourceCreatesNewDurableEpochOnHealthySibling','--gtest_output=xml:'+str(out/'old-case.xml')]
rc=run('old-case',test,120,env)
report=(out/'old-case.log').read_text()
found='ERROR: AddressSanitizer: heap-use-after-free' in report
if not found:
 test=[str(binary),'--gtest_filter=RoomCoordinator.LostSourceCreatesNewDurableEpochOnHealthySibling','--gtest_repeat=19','--gtest_output=xml:'+str(out/'old-case-repeat.xml')]
 run('old-case-repeat',test,180,env)
 report=(out/'old-case-repeat.log').read_text()
 found='ERROR: AddressSanitizer: heap-use-after-free' in report
e['actual_heap_uaf_report']=found;e['source_hashes_after']={n:sha(root/n) for n in native};e['sources_stable']=before==e['source_hashes_after']
e['frozen_sources_after']={n:sha(root/n) for n in frozen}
(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps({'directory':str(out),'actual_heap_uaf_report':found,'sources_stable':e['sources_stable'],'compiled_tus':len(rows)}),flush=True)
lines=report.splitlines();picked=[i for i,v in enumerate(lines) if any(x in v for x in ('ERROR: AddressSanitizer','freed by thread','previously allocated','RoomCoordinatorTest.cpp:','SUMMARY: AddressSanitizer'))]
for i in picked:print('\n'.join(lines[max(0,i-1):min(len(lines),i+5)]),flush=True)
sys.exit(0 if found and e['sources_stable'] else 1)
