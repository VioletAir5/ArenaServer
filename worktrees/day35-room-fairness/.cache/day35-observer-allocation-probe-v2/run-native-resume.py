from pathlib import Path
import os,json,hashlib,subprocess,signal,time,traceback,re,shlex
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observer-allocation-probe-v2')
R=D/('native-'+time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));R.mkdir(mode=0o700)
plan=json.loads((D/'source-plan.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
PREVIOUS_PATH=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observer-allocation-probe-v2/native-20261117-215708-452663/evidence.json')
PREVIOUS=json.loads(PREVIOUS_PATH.read_text())
E={'status':'running','scope':'Unscored cache-only standaloneallocation/loadedDSO/parsergeometry. NotactualControl/combined2MiB/RSS/leak/formalSLO','plan_sha256':sha(D/'source-plan.json'),'source_pins':plan['source_pins'],'commands':[]}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def snap():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def run(name,argv,timeout=30,env=None):
 row={'name':name,'argv':list(map(str,argv))};E['commands'].append(row);save()
 fd=os.open(R/(name+'.log'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'wb') as out:
  p=subprocess.Popen(row['argv'],cwd=D,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=env)
  row.update(pid=p.pid,birth=Path('/proc',str(p.pid),'stat').read_text().split(') ',1)[1].split()[19]);save()
  try:row['rc']=p.wait(timeout=timeout)
  except BaseException:os.killpg(p.pid,signal.SIGTERM);p.wait(timeout=5);raise
 row['reaped']=True
 try:os.killpg(p.pid,0);row['group_gone']=False
 except ProcessLookupError:row['group_gone']=True
 row['log_sha256']=sha(R/(name+'.log'));save()
 text=(R/(name+'.log')).read_text(errors='replace')
 assert row['rc']==0 and row['group_gone'],(name,row['rc'],text[-6000:])
 assert 'runtime error:' not in text
 return text
try:
 E['resources_before']=snap()
 assert not os.environ.get('LD_PRELOAD') and not os.environ.get('LD_AUDIT')
 for f,h in plan['source_pins'].items():assert sha(D/f)==h,(f,'source')
 for f,h in plan['metadata_and_generated_source_pins'].items():assert sha(f)==h,(f,'metadata')
 compiler=run('compiler-version',['/usr/bin/g++-15','--version']);assert '15.2' in compiler
 libc=Path('/lib/x86_64-linux-gnu/libc.so.6').resolve()
 proto=Path('/usr/lib/x86_64-linux-gnu/libprotobuf.so').resolve()
 E['ABI']={'compiler':compiler.splitlines()[0],'libc':str(libc),'libc_sha256':sha(libc),'libprotobuf':str(proto),'libprotobuf_sha256':sha(proto)}
 E['ABI']['getconf']=run('glibc-version',['getconf','GNU_LIBC_VERSION']).strip()
 symbols=run('libc-exports',['/usr/bin/readelf','--dyn-syms','--wide',libc])
 required=['__libc_malloc','__libc_calloc','__libc_realloc','__libc_free','__libc_memalign']
 for s in required:assert any(s+'@' in l and ' UND ' not in l for l in symbols.splitlines()),s
 E['ABI']['required_libc_symbols']=required
 for p,h in PREVIOUS['binaries'].items():assert sha(p)==h,(p,'reusedbinary')
 E['build_reused_from']={'evidence':str(PREVIOUS_PATH),'sha256':sha(PREVIOUS_PATH)}
 elf=D/'protobuf_probe';tracer=D/'libarena_allocation_probe.so'
 E['binaries']={str(p):sha(p) for p in [elf,tracer]}
 imports=run('probe-dynamic',['/usr/bin/readelf','--dynamic','--wide',elf]);assert 'libprotobuf.so' in imports and 'libubsan.so' in imports
 deps=run('probe-ldd',['/usr/bin/ldd',elf])+run('tracer-ldd',['/usr/bin/ldd',tracer])
 assert not any(w in deps.lower() for w in ['jemalloc','tcmalloc','mimalloc','not found'])
 exported=run('tracer-symbols',['/usr/bin/readelf','--dyn-syms','--wide',tracer])
 for s in ['malloc','calloc','realloc','reallocarray','free','aligned_alloc','posix_memalign','memalign','valloc','pvalloc']:
  assert any(l.split() and l.split()[-1]==s and ' UND ' not in l for l in exported.splitlines()),s
 env=dict(os.environ)
 for k in plan['run_ROOT_ONLY']['unset']:env.pop(k,None)
 env.update(plan['run_ROOT_ONLY']['environment_delta'])
 text=run('preloaded-probe',plan['run_ROOT_ONLY']['argv'],30,env)
 rows=[json.loads(l) for l in text.splitlines() if l.startswith('{')]
 assert rows and rows[0]['failures']==0
 assert Path(rows[0]['protobuf_dso']).resolve()==proto
 assert Path(rows[0]['interposer_dso']).resolve()==tracer
 assert E['ABI']['getconf']=='glibc '+rows[0]['glibc']
 phases=rows[1:];assert phases and all(r['flags']==0 for r in phases)
 E['phase_results']=rows
 E['MD_closure']={}
 for d in D.glob('*.d'):
  raw=d.read_text().replace('\\\n',' ')
  names=shlex.split(raw.split(':',1)[1]);E['MD_closure'][d.name]={s:sha(s) for s in names if Path(s).is_file()}
 for f,h in plan['source_pins'].items():assert sha(D/f)==h
 E['resources_after']=snap();assert E['resources_after']==E['resources_before']
 E['status']='passed_standalone_only';save()
 print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'phases':len(phases),'failures':rows[0]['failures']}),flush=True)
except BaseException as exc:
 E.update(status='failed',error=repr(exc),traceback=traceback.format_exc(),resources_after=snap());save();raise
