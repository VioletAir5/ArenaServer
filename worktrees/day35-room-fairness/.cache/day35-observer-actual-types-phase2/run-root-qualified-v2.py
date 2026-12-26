from pathlib import Path
import subprocess,json,hashlib,time,os,shlex,re,traceback
D=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observer-actual-types-phase2');C=D.parents[1];M=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-capacity-plan')
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();plan=json.loads((D/'source-plan.json').read_text());reviews=list(D.glob('independent*review*.json'));assert reviews,'independent source review required'
R=D/('native-'+time.strftime('%Y%m%d-%H%M%S'));R.mkdir(mode=0o700);E={'scope':'unscored small actualtype unit geometry only; no 2MiB/SLO/business/6process verdict','state':'preflight','source_commit':subprocess.check_output(['git','-C',str(M),'rev-parse','HEAD'],text=True).strip(),'plan_sha256':sha(D/'source-plan.json'),'independent_reviews':{str(p):sha(p) for p in reviews},'steps':[],'resources_before':{'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}}
def save():(R/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def md(path,cwd):
 text=Path(path).read_text().replace('\\\n',' ');text=text.split(':',1)[1];return [Path(x) if Path(x).is_absolute() else (Path(cwd)/x).resolve() for x in shlex.split(text)]
known={}
def bind(p):
 p=Path(p).resolve()
 if p.is_file():known[str(p)]=sha(p)
try:
 assert E['source_commit']=='3f166bb3756134c244a788a9f3a5b17b0c99aef0'==subprocess.check_output(['git','-C',str(C),'rev-parse','HEAD'],text=True).strip()
 assert sha(D/'source-plan.json')=='7f58a19ce8353bc17c841946b8e3914bac9fe9c9a999f310678433e2589ff59a'
 assert sha(D/'source-review.json')=='71d9a98026298623201bff58c10182c01b8ad37ac2cf94d8b3171866fb24f02c'
 assert sha(D/'independent-source-review.json')=='8e8df689ec55a752d4f97a51f513fbad8837237f794c455f0ac6e3999dd8833d'
 for mapping in [plan['source_pins'],plan['metadata_pins']]:
  for p,h in mapping.items():assert sha(p)==h,p;bind(p)
 for repo in [C,M]:assert not subprocess.check_output(['git','-C',str(repo),'status','--porcelain'],text=True)
 for p in plan['metadata_pins']:
  if p.endswith('.o.d'):
   for path in md(p,M):
    bind(path)
    if str(path).startswith(str(M)+'/'):
     counterpart=C/path.relative_to(M)
     if counterpart.is_file():assert sha(counterpart)==sha(path);bind(counterpart)
 for name in ['ServiceTypes.cpp','NativeTypes.cpp']:
  for path in md(D/(name+'.d'),M):bind(path)
 names=['ServiceTypes.cpp.o','NativeTypes.cpp.o','actual-type-probe','ServiceTypes.cpp.d','NativeTypes.cpp.d','link.map'];relocate={str(D/name):str(R/name) for name in names}
 commands=json.loads(json.dumps(plan['build_commands_ROOT_ONLY']))
 for step in commands:
  step['argv']=[relocate.get(item,item.replace('-Wl,-Map,'+str(D/'link.map'),'-Wl,-Map,'+str(R/'link.map'))) for item in step['argv']]
 outputs=[R/'ServiceTypes.cpp.o',R/'NativeTypes.cpp.o',R/'actual-type-probe'];assert all(not p.exists() for p in outputs)
 E['output_relocation_only']=relocate;E['prior_failed_fresh_MD']=str(D/'native-20261118-171135/evidence.json')
 for step in commands:
  bind(step['argv'][0])
  for item in step['argv'][1:]:
   if not item.startswith('-'):
    p=Path(item) if Path(item).is_absolute() else Path(step['cwd'])/item
    if p.resolve() not in outputs:bind(p)
 dso=Path(plan['reuse_qualified_interposer']['DSO']);bind(dso)
 qp=C/'.cache/day35-observer-allocation-probe-v2/native-20261117-215827-453264/evidence.json';assert sha(qp)=='1315525df5a190c856205f561a7e3bc67694cac5baa812d4443f981aac9b13d2';q=json.loads(qp.read_text());assert sha(dso)==q['binaries'][str(dso)]
 for key in ['libc','libprotobuf']:assert sha(q['ABI'][key])==q['ABI'][key+'_sha256']
 E['qualified_interposer_evidence_sha256']=sha(qp)
 for lib in ['/lib/x86_64-linux-gnu/libc.so.6','/usr/lib/x86_64-linux-gnu/libstdc++.so.6','/usr/lib/x86_64-linux-gnu/libprotobuf.so']:bind(lib)
 E['inputs_before']=known;E['state']='building';save()
 for idx,step in enumerate(commands):
  log=R/(step['name']+'.log');start=time.monotonic()
  with log.open('wb') as out:p=subprocess.run(step['argv'],cwd=step['cwd'],stdout=out,stderr=subprocess.STDOUT,timeout=step['timeout_seconds'])
  E['steps'].append({'name':step['name'],'argv':step['argv'],'cwd':step['cwd'],'rc':p.returncode,'seconds':time.monotonic()-start,'log_sha256':sha(log)});save();assert p.returncode==0,step['name']
 closure={}
 for name in ['ServiceTypes.cpp','NativeTypes.cpp']:
  for path in md(R/(name+'.d'),M):
   key=str(path.resolve());assert key in known,'unbound newMD input '+key;assert sha(path)==known[key],key;closure[key]=known[key]
 E['new_full_MD_closure']=closure;E['new_MD_closure_sha256']=hashlib.sha256(json.dumps(closure,sort_keys=True).encode()).hexdigest()
 link=(R/'link.map').read_text();assert not re.search(r'libarena_lobby_service\.a\(LobbyService\.cpp\.o\)',link);assert not re.search(r'libarena_shared\.a\(Server\.cpp\.o\)',link);E['old_service_server_members_unextracted']=True
 for path,h in known.items():assert sha(path)==h,path
 E['ELF_sha256']=sha(R/'actual-type-probe');E['DSO_sha256']=sha(dso);E['state']='build_validated';save()
 env={k:v for k,v in os.environ.items() if not k.startswith('LD_') and k not in ['MALLOC_TRACE']};env.update(plan['future_run_ROOT_ONLY']['env_delta']);env['LD_DEBUG']='libs';runlog=R/'native.jsonl';loaderlog=R/'loader.log'
 with runlog.open('wb') as out,loaderlog.open('wb') as err:p=subprocess.run([str(R/'actual-type-probe')],cwd=D,env=env,stdout=out,stderr=err,timeout=30)
 loader=loaderlog.read_text();assert loaderlog.stat().st_size<1048576 and 'runtime error:' not in loader
 loaded={str(Path(x.strip()).resolve()) for x in re.findall(r'calling init:\s*([^\n]+)',loader)}
 expected={str(Path(q['ABI'][key]).resolve()) for key in ['libc','libprotobuf']}|{str(Path('/usr/lib/x86_64-linux-gnu/libstdc++.so.6').resolve()),str(dso.resolve())};assert expected<=loaded,expected-loaded
 for lib in expected:assert lib in known and sha(lib)==known[lib]
 E['loaded_libraries']={lib:known[lib] for lib in expected};E['loader_log_sha256']=sha(loaderlog)
 E['native_rc']=p.returncode;E['native_log_sha256']=sha(runlog);E['native_log_bytes']=runlog.stat().st_size;assert runlog.stat().st_size<=1048576;rows=[json.loads(line) for line in runlog.read_text().splitlines()];E['native_rows']=rows;assert p.returncode==0
 assert Path(rows[0]['tracer_dso']).resolve()==dso.resolve() and Path(rows[0]['protobuf_dso']).resolve()==Path(q['ABI']['libprotobuf']).resolve();assert rows[1]['failures']==0
 for row in rows:
  if 'phase' in row:assert row['flags']==0
  if 'delete_witness' in row:assert row['observed'] and row['actual_block_live_after_actual_dtor'] and row['actual_credit_at_delete']==row['expected_credit']
 for path,h in known.items():assert sha(path)==h,path
 E['state']='unit_geometry_passed_not_combined_heap_bound';E['resources_after']={'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))};assert E['resources_after']==E['resources_before'];save()
except BaseException as ex:
 E['state']='failed_preserved';E['error']=str(ex);E['traceback']=traceback.format_exc();save();print(json.dumps({'evidence':str(R/'evidence.json'),'state':E['state'],'error':str(ex)}),flush=True);raise
print(json.dumps({'evidence':str(R/'evidence.json'),'sha256':sha(R/'evidence.json'),'state':E['state'],'rows':len(E['native_rows']),'closure_files':len(E['new_full_MD_closure'])}),flush=True)
