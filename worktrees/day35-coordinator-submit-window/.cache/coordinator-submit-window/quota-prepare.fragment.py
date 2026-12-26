def prepare():
 assert read(['git','rev-parse','HEAD'])==HEAD
 freeze_path=CACHE/'quota-source-freeze.json';freeze=json.loads(freeze_path.read_text());previous=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-batch-lookup/.cache/ingress-batch-lookup/normal-20261107-011211-935070-71703/evidence.json');prior=json.loads(previous.read_text());old=json.loads(pathlib.Path(prior['plan']).read_text());oldroot=pathlib.Path(old['root']);oldout=pathlib.Path(prior['outdir'])
 assert sha(previous)=='1ad46d26cf7dabb9a57ba7af38fe2aca52caad838b0019fa919cb223fbf3c2ce' and prior['state']=='ORDINARY_AND_OLD_SOURCE_DIFFERENTIAL_PASS' and prior['all_children_gone']
 current=sources();assert sorted(n for n,h in current.items() if prior['sources_before'].get(n)!=h)==sorted(freeze['source_sha256'])
 for rel,h in freeze['source_sha256'].items():assert current[rel]==h
 oldheader=CACHE/'quota-baseline-ee1-LobbyAuthority.h';oldsource=CACHE/'quota-baseline-ee1-LobbyAuthority.cpp';assert sha(oldheader)==prior['sources_before']['services/lobby/include/lobby/LobbyAuthority.h'] and sha(oldsource)==prior['sources_before']['services/lobby/src/LobbyAuthority.cpp']
 for oh,nh in [(oldheader,ROOT/'services/lobby/include/lobby/LobbyAuthority.h'),(CACHE/'baseline-ee1-RoomCoordinator.h',ROOT/'services/lobby/include/lobby/RoomCoordinator.h')]:assert cpp_tokens(oh.read_text())==cpp_tokens(nh.read_text())
 plan=json.loads(json.dumps(old));plan.update(state='SOURCE_ONLY_QUOTA_PLAN_NOT_RUN',base=HEAD,root=str(ROOT),runner=str(pathlib.Path(__file__).resolve()),runner_sha256=sha(__file__),sources=current,freeze=freeze,freeze_sha256=sha(freeze_path))
 for label,_,name in SUITES:
  names=[m.group(1)+'.'+m.group(2) for m in re.finditer(r'TEST(?:_F)?\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/'tests/lobby'/name).read_text())];assert len(names)==len(set(names));plan['inventories'][label]=names
 assert [len(plan['inventories'][k]) for k,_,_ in SUITES]==[88,32,42];assert set(plan['inventories']['AH'])-set(old['inventories']['AH'])==set(freeze['baseline_cases']) and len(freeze['baseline_cases'])==1
 plan['union_unique']=162;assert len(set(n for ns in plan['inventories'].values() for n in ns))==162
 deps={};objects={};ds={};mapped={};users={}
 for name in ['LobbyAuthority.cpp.o','RoomIngress.cpp.o']:
  obj=str(oldout/name);objects[obj]=prior['objects'][obj];assert sha(obj)==objects[obj];dp=pathlib.Path(obj+'.d');ds[str(dp)]=sha(dp);names=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);users[obj]=[p for p in names if p.endswith(('/lobby/LobbyAuthority.h','/RoomIngress.h'))]
  for dep in names:
   expected=prior['dependency_hashes'][dep];assert sha(dep)==expected;deps[dep]=expected;path=pathlib.Path(dep)
   if path.is_relative_to(oldroot):
    rel=str(path.relative_to(oldroot));target=ROOT/rel
    if rel=='services/lobby/src/LobbyAuthority.cpp':assert expected==sha(oldsource);continue
    if rel=='services/lobby/include/lobby/LobbyAuthority.h':assert expected==sha(oldheader) and cpp_tokens(path.read_text())==cpp_tokens(target.read_text())
    else:assert sha(target)==expected,(obj,rel)
    mapped[str(target)]=sha(target)
 inherited=json.loads(json.dumps(old['inherited']));baseline_AR=str(oldout/'libauthority.a');value=prior['archives'][baseline_AR];assert sha(baseline_AR)==value['sha256'] and members(baseline_AR)==value['members'];assert {v['member']:v['sha256'] for v in value['members']}=={pathlib.Path(p).name:h for p,h in objects.items()};inherited[baseline_AR]=value
 for p,v in old['inherited'].items():assert sha(p)==v['sha256'] and (not p.endswith('.a') or members(p)==v['members'])
 plan['inherited']=inherited;plan['compiles']=[v for v in old['compiles'] if not v['source'].startswith('.cache/')];assert len(plan['compiles'])==8;actualusers=[]
 for comp in plan['compiles']:
  obj=oldout/pathlib.Path(comp['object']).name;names=shlex.split(pathlib.Path(str(obj)+'.d').read_text().replace('\\\n',' ').split(':',1)[1]);assert str(oldroot/'services/lobby/include/lobby/LobbyAuthority.h') in names;actualusers.append(comp['source']);comp['argv']=[v.replace(str(oldroot),str(ROOT)) for v in comp['argv']]
 plan['archives']=[v for v in old['archives'] if 'baseline' not in v['path']];assert len(plan['archives'])==4 and sum(len(v['members']) for v in plan['archives'])==5
 plan['links']=[v for v in old['links'] if v['label']!='AHBaseline'];bl=json.loads(json.dumps(next(v for v in plan['links'] if v['label']=='AH')));bl['label']='AHQuotaBaseline';bl['binary']='{OUT}/AHQuotaBaseline';bl['argv']=[{'{OUT}/AH':'{OUT}/AHQuotaBaseline','{OUT}/libauthority.a':baseline_AR}.get(v,v.replace('-Wl,-Map={OUT}/AH.map','-Wl,-Map={OUT}/AHQuotaBaseline.map')) for v in bl['argv']];plan['links'].insert(0,bl)
 proof=CACHE/'continuation5-20261107-030342-971750-82307';assert sha(proof/'evidence.json')=='505019f2d106db1c9bbbe1c5c11b5e473a0f8d491ead1b0bee464fd7a56d012b' and sha(proof/'post-audit.json')=='e1837074045165641867559fc15faab89853be90ce0658ef11312eec2affb39d';pe=json.loads((proof/'evidence.json').read_text());assert pe['state']=='CONTINUATION5_ORDINARY_PASS_RETAINED_OLD_EE1_RED'
 assert all(current[p]==pe['sources_before'][p] for p in ['services/lobby/src/RoomCoordinator.cpp','services/lobby/include/lobby/RoomCoordinator.h','tests/lobby/RoomCoordinatorTest.cpp'])
 first=CACHE/'normal-20261107-020710-068913-77187';assert sha(first/'evidence.json')=='b215433ea6758c6cd88b8950e97381ad01bd561df55908c76dcc0dd5b5d3e01d';pins={str(previous):sha(previous),str(pathlib.Path(prior['plan'])):sha(prior['plan']),str(oldheader):sha(oldheader),str(oldsource):sha(oldsource),str(CACHE/'baseline-ee1-RoomCoordinator.h'):sha(CACHE/'baseline-ee1-RoomCoordinator.h')}
 for path in [proof/'evidence.json',proof/'post-audit.json',proof/'Co.xml',first/'evidence.json',first/'CoBaseline.xml',first/'run-CoBaseline.log']:pins[str(path)]=sha(path)
 plan.update(reused_objects=objects,reused_dependency_pins=deps,reused_current_view_pins=mapped,reused_d_files=ds,reused_header_users=users,baseline_pins=pins)
 plan['scope']='Fresh8TU/4candidateAR5members/3candidateELF; real old-ee1 AH2member quota red1 extra. Current162 unique/163 actual executions; oldCo red historical only. No performance or services.'
 plan['closure']={'fresh_TUs':8,'actual_AH_header_users_all_fresh':actualusers,'fresh_AR':4,'fresh_AR_members':5,'fresh_links':4,'old_AH_baseline_reused_objects':2,'old_AH_baseline_AR_members':2,'inherited_other_AR':19,'inherited_other_members':49,'candidate_AR_union':23,'candidate_member_union':54,'physical_AR_union_with_oldAH':24,'physical_member_union_with_oldAH':56,'candidate_unique':162,'oldAH_red_extra':1,'actual_planned_executions':163,'oldCo_red':'Retained unchanged Co source/header/test proof; not rerun.'}
 path=CACHE/('quota-plan-'+stamp()+'.json');path.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'plan':str(path),'sha256':sha(path),'runner_sha256':sha(__file__),'closure':plan['closure']}));return path
