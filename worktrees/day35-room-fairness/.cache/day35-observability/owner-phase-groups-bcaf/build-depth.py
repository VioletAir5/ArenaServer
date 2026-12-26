from pathlib import Path
import json,hashlib,subprocess,datetime,time,shlex,os,signal,re,traceback
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent
base=c/'build-20261105-201324';old=json.loads((base/'evidence.json').read_text());plan=json.loads((c/'plan.json').read_text());parent=json.loads((r/'.cache/co-optimized-release/optimized-bcaf78e/evidence.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
out=c/('build-depth-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();e=dict(old);e.update(state='COLD_DEPTH_HELPER_BUILD_ONLY',out=str(out),commands=[],inherited_commands=old['commands'],prior_build=str(base),prior_build_evidence_sha=sha(base/'evidence.json'),profile_run=False,forced=False)
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def stable():
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()==plan['sourceHead']
 assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()
 assert sha(c/'plan.json')==old['plan_sha']
 for k,v in plan['files'].items():assert sha(c/k)==v,k
 for k,v in old['dependencies'].items():assert sha(k)==v,k
 for k,v in old['variant_artifacts'].items():assert sha(k)==v,k
 for k,v in old['external'].items():assert sha(k)==v,k
 for k,v in parent['artifacts'].items():assert sha(k)==v,k
 for k,v in parent['source_hashes'].items():assert sha(r/k)==v,k
 assert sha(base/'evidence.json')==e['prior_build_evidence_sha']
def run(label,args,cwd=r):
 with (out/(label+'.log')).open('w') as f:
  p=subprocess.Popen(list(map(str,args)),cwd=cwd,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);rec={'label':label,'pid':p.pid,'argv':list(map(str,args)),'cwd':str(cwd)};e['commands'].append(rec);save();print(json.dumps({'stage':label,'pid':p.pid,'out':str(out)}),flush=True)
  try:rec['rc']=p.wait(timeout=180)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM);p.wait(timeout=5);rec['rc']=124
 rec['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);rec['group_gone']=False
 except ProcessLookupError:rec['group_gone']=True
 save();assert rec['rc']==0,(label,rec['rc']);return (out/(label+'.log')).read_text()
save()
try:
 stable();origin=old['fresh_translation_units'][-1];assert Path(origin['variant']).name=='native-co128-groups.cpp'
 src=c/'native-co128-groups-depth.candidate.cpp';obj=out/'helper.o';dep=out/'helper.o.d';args=origin['actual_compile_argv'][:]
 assert args.count(origin['variant'])==1;args=[str(src) if a==origin['variant'] else a for a in args]
 for flag,value in [('-o',obj),('-MF',dep),('-MT',obj)]:args[args.index(flag)+1]=str(value)
 run('compile-helper-depth',args)
 paths=[Path(p) if Path(p).is_absolute() else r/p for p in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1])]
 assert (c/'PhaseTiming.hpp') in paths and src in paths
 row={'original_source':origin['variant'],'variant':str(src),'variant_sha':sha(src),'object':str(obj),'object_sha':sha(obj),'dependency':str(dep),'dependency_sha':sha(dep),'actual_compile_argv':args,'compile_scope':'one additional cold-helper TU, five prior override TUs inherited unchanged'}
 e['fresh_translation_units']=old['fresh_translation_units']+[row];e['effective_translation_units']=old['fresh_translation_units'][:-1]+[row];e['compile_history_count']=7;e['effective_TU_count']=6
 e['dependencies']=dict(old['dependencies']);e['dependencies'].update({str(p.resolve()):sha(p) for p in paths})
 link=old['link_command'][:];assert link.count(origin['object'])==1
 link=[str(obj) if a==origin['object'] else str(out/'helper') if a==str(base/'helper') else a for a in link]
 link=[a for a in link if not a.startswith('-Wl,-Map=')]+['-Wl,-Map='+str(out/'helper.map')]
 run('link-helper-depth',link,Path(old['link_cwd']))
 symbols=run('nm-helper-depth',['nm','-C','--defined-only',str(out/'helper')])
 for name in ['metrics','dataStatuses','dataDoneFalse','ownerGroups','ownerDepth']:assert sum(l.endswith('arena::day35_phase::'+name) for l in symbols.splitlines())==1,name
 markers={'day35_coordinator_phase_variant_marker':'d350c00000000004','day35_authority_phase_variant_marker':'d350a11000000001','day35_worker_owner_groups_variant_marker':'d350d00000000001','day35_archiver_owner_groups_variant_marker':'d350a2c000000001','day35_store_owner_groups_variant_marker':'d350a2d000000001'}
 for name,value in markers.items():
  assert sum(l.endswith(' '+name) for l in symbols.splitlines())==1,name
  assert value in run('marker-'+name,['objdump','--disassemble='+name,str(out/'helper')]).lower()
 m=(out/'helper.map').read_text()
 for x in old['replaced_archives']:assert Path(x['path']).name+'(' not in m
 ldd=run('ldd-helper-depth',['ldd',str(out/'helper')]);assert 'not found' not in ldd
 e['external']={str(Path(p).resolve()):sha(Path(p).resolve()) for p in re.findall(r'(/[^\s()]+)',ldd) if Path(p).is_file()}
 assert e['external']==old['external']
 stable();assert all(sha(k)==v for k,v in e['dependencies'].items());assert all(x['pid_gone'] and x['group_gone'] for x in e['commands']) and not e['forced']
 e['variant_artifacts']=dict(old['variant_artifacts']);e['variant_artifacts'].update({str(p):sha(p) for p in [obj,dep,out/'helper',out/'helper.map']})
 e.update(state='BUILT_AND_LINK_PROVED_NOT_RUN',link_command=link,link_cwd=old['link_cwd'],cold_depth_delta={'source':str(src),'source_sha':sha(src),'array':'3x5u32+3filled,3cold TLS copies, dump after physicalclose','header_and_other5TU_exactly_unchanged':True,'business_guards_and_capture_unchanged':True},profile_run=False)
except Exception as ex:
 e.update(state='BUILD_SETUP_FAILURE_NOT_PRODUCT_RED',error=repr(ex));(out/'error.log').write_text(traceback.format_exc())
finally:
 save();(c/'active-depth-build.txt').write_text(str(out)+'\n');print(json.dumps({'out':str(out),'state':e['state'],'error':e.get('error'),'profile_run':False}),flush=True)
 if e['state']!='BUILT_AND_LINK_PROVED_NOT_RUN':raise SystemExit(1)
