from pathlib import Path
import json,hashlib,shlex,subprocess,os,time,sys,csv,statistics
root=Path.cwd();run=Path(__file__).resolve().parent;m=json.loads((run/'manifest.json').read_text());files=m['files'];sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert subprocess.check_output(['git','status','--short'],cwd=root,text=True).strip()==''
for i,f in enumerate(files):assert sha(root/f)==m['original_sha256'][f]
observed={f:sha(run/f'{i}.observed.cpp') for i,f in enumerate(files)}
build=root/'build-asan';cwd=build/'tests/lobby';binary=cwd/'arena_lobby_room_coordinator_tests';link=shlex.split((cwd/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());libs={str((cwd/x).resolve() if not Path(x).is_absolute() else Path(x)):sha((cwd/x).resolve() if not Path(x).is_absolute() else Path(x)) for x in link if x.endswith('.a') or '.so' in x}
tracked=subprocess.check_output(['git','ls-files'],cwd=root,text=True).splitlines();inventory={f:sha(root/f) for f in tracked if (root/f).is_file() and (Path(f).suffix in ['.cpp','.h','.hpp','.proto','.cmake'] or Path(f).name=='CMakeLists.txt')}
generated={str(p):sha(p) for p in build.rglob('*.h') if '/generated/' in str(p)}
cc=json.loads((build/'compile_commands.json').read_text());entries=[e for e in cc if e['file'] in [str(root/f) for f in files]]
env=os.environ.copy();env.pop('LD_PRELOAD',None);env.update(ASAN_OPTIONS='detect_leaks=1:halt_on_error=1:abort_on_error=1',UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1',LSAN_OPTIONS='exitcode=23')
buildcmd=['cmake','--build',str(build),'--target','arena_lobby_room_coordinator_tests','--parallel','2'];testcmd=[str(binary),'--gtest_filter=RoomCoordinator.RetiredHistoryIdleDiagnosticKeepsExactHintsBounded','--gtest_output=xml:'+str(run/'tests.xml')]
e={'scope':'Normal existing CMake ASan closure temporary four-TU trace; one unchanged450/4s case; no library replacement; no acceptance claim','source_inventory_before':inventory,'observed_source_sha256':observed,'linked_artifacts_before':libs,'generated_headers_before':generated,'binary_before':sha(binary),'compile_entries':entries,'link_argv':link,'options':{k:env.get(k) for k in ['ASAN_OPTIONS','UBSAN_OPTIONS','LSAN_OPTIONS','LD_PRELOAD']},'steps':[]}
def save():(run/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def step(label,argv,limit):
 began=time.monotonic()
 with (run/(label+'.log')).open('w') as log:rc=subprocess.run(argv,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=limit).returncode
 e['steps'].append({'label':label,'argv':argv,'rc':rc,'seconds':time.monotonic()-began});save();print(label,rc,e['steps'][-1]['seconds'],flush=True);return rc
sampler_code='''from pathlib import Path
import time,sys,csv
out=Path(sys.argv[1]);stop=Path(sys.argv[2]);origin=time.monotonic_ns();next_at=origin
with out.open('w') as f:
 w=csv.writer(f);w.writerow(['mono_ns','realtime_ns','raw_ns','real_minus_mono_ns','sample_span_ns'])
 while not stop.exists():
  a=time.clock_gettime_ns(time.CLOCK_MONOTONIC);r=time.clock_gettime_ns(time.CLOCK_REALTIME);b=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);mid=(a+b)//2
  w.writerow([mid,r,raw,r-mid,b-a]);next_at+=10000000
  time.sleep(max(0,(next_at-time.monotonic_ns())/1e9))
'''
(run/'clock_sampler.py').write_text(sampler_code);save();print('RUN',run,flush=True)
try:
 for i,f in enumerate(files):(root/f).write_bytes((run/f'{i}.observed.cpp').read_bytes())
 print('APPLIED4',flush=True)
 if step('build-observed',buildcmd,240)==0:
  e['linked_artifacts_observed']={p:sha(p) for p in libs};e['binary_observed']=sha(binary);save()
  clock=subprocess.Popen([sys.executable,str(run/'clock_sampler.py'),str(run/'clock.csv'),str(run/'clock.stop')],cwd=root,stdout=subprocess.DEVNULL,stderr=(run/'clock.stderr').open('w'))
  time.sleep(.05)
  try:step('test-once',testcmd,35)
  finally:
   (run/'clock.stop').touch();e['clock_sampler_rc']=clock.wait(timeout=3)
   rows=list(csv.DictReader((run/'clock.csv').open()));deltas=[int(b['mono_ns'])-int(a['mono_ns']) for a,b in zip(rows,rows[1:])];offsets=[int(x['real_minus_mono_ns']) for x in rows];steps=[b-a for a,b in zip(offsets,offsets[1:])]
   e['clock_summary']={'samples':len(rows),'target_interval_ns':10000000,'interval_min_ns':min(deltas),'interval_median_ns':statistics.median(deltas),'interval_max_ns':max(deltas),'offset_span_ns':max(offsets)-min(offsets),'largest_offset_step_ns':max(steps,key=abs)};save()
finally:
 for i,f in enumerate(files):
  assert sha(root/f)==observed[f],f+' unexpected concurrent edit; original saved'
  (root/f).write_bytes((run/f'{i}.before.cpp').read_bytes())
 e['sources_restored']=all(sha(root/f)==m['original_sha256'][f] for f in files);save();print('SOURCES_RESTORED',e['sources_restored'],flush=True)
 e['restored_build_rc']=step('build-restored',buildcmd,240)
 e['source_inventory_after']={f:sha(root/f) for f in inventory};e['source_inventory_stable']=e['source_inventory_after']==inventory
 e['linked_artifacts_after']={p:sha(p) for p in libs};e['linked_artifacts_restored_exact']=e['linked_artifacts_after']==libs
 e['generated_headers_after']={p:sha(p) for p in generated};e['generated_headers_stable']=e['generated_headers_after']==generated
 e['binary_after']=sha(binary);e['binary_restored_exact']=e['binary_before']==e['binary_after'];e['git_status_after']=subprocess.check_output(['git','status','--short'],cwd=root,text=True);save();print('DONE',run,flush=True)