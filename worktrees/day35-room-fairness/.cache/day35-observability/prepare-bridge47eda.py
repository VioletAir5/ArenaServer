from pathlib import Path
import json,hashlib,ast,shlex
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');old=r/'.cache/day35-observability/collector-real-bridge';out=r/'.cache/day35-observability/collector-real-bridge-47eda';out.mkdir(exist_ok=True);parent=r/'.cache/authority-wake-release/wake-47eda331';e=json.loads((parent/'evidence.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();commit='47eda331df669528728ebc2ec26149d21f54ca9a'
assert e['source_commit']==commit and 'terminal' in e['stage'] and e['pid_gone'] and e['physical_closed'] and not e['forced']
oldguards={str(p):sha(p) for p in old.iterdir() if p.is_file()};plan=json.loads((old/'plan.json').read_text());(out/'collector-real-bridge.cpp').write_bytes((old/'collector-real-bridge.cpp').read_bytes());assert sha(out/'collector-real-bridge.cpp')==plan['bridge_sha256']
archives={str(parent/name):e['new_archive_hashes'][name] for name in ['libarena_lobby_authority.a','libarena_lobby_room_coordinator.a','libarena_lobby_replay_archiver.a']};assert all(sha(p)==v for p,v in archives.items())
link=next(x for x in e['commands'] if x['label']=='link-helper');cwd=Path(link['cwd']);operands=[]
for arg in link['command']:
 if arg.endswith('.a') or '.so' in arg:
  p=Path(arg) if Path(arg).is_absolute() else (cwd/arg).resolve()
  if p.is_file():operands.append(str(p.resolve()))
libs=list(dict.fromkeys(operands))
plan.update(status='CACHEONLY47eda / UNCOMPILED / UNRUN / unchangedbridgecollector semantics',base_source_commit=commit,
 origin_helper=str(parent/'native-release66-co128-manual2s.cpp'),origin_sha256=sha(parent/'native-release66-co128-manual2s.cpp'),bridge=str(out/'collector-real-bridge.cpp'),future_parent=str(parent/'evidence.json'),script=str(out/'bridge.py'),
 future_compile='One freshbridgeTU from actual47eda Release helper compileflags, not oldbridge.o. Currentparent link already replaces exactAuth/Co/Archiver3archives; retain all remaining current1198artifact/49TU inheritedclosure. Verify all3newarchive LOAD/memberextraction+newsubscribePublications symbol in finalmap/nm; no Service.a/member. No build/run untilRootapproval.',
 current47eda_new_archives=archives,current47eda_parent_source_count=len(e['source_hashes']),current47eda_parent_artifact_count=len(e['artifacts']),current47eda_parent_inherited_TU_count=len(e['inherited_translation_units']),
 current47eda_link_resources=libs,current47eda_link_resource_count=len(libs),current47eda_link_resource_operands=len(operands),
 actual_source_sha256={p:sha(r/p) for p in plan['actual_source_sha256']},historical_bcaf_cache=str(old),historical_bcaf_cache_readonly_sha=oldguards,
 source_semantics_delta='none; onlynewcache plan/runner/provenance. bridgeCPP, collector, andhistogram byte preserved.',
 parent_diagnostic_scope='Current47eda Release5TU+Co30GREEN isclosureevidence; unscored3069/40000FAIL wasmeasurementRTbackward2.414581645s confounded, notregression/improvement/formalacceptance.',no_native=True)
s=(old/'bridge.py').read_text();a=" for p,v in parent['artifacts'].items():assert sha(p)==v,p";b=a+"\n for p,v in plan['current47eda_new_archives'].items():assert sha(p)==v,p\n for p,v in plan['actual_source_sha256'].items():assert sha(root/p)==v,p";assert s.count(a)==1;s=s.replace(a,b,1)
a="  assert str(Path(plan['collector']).resolve()) in deps";b=a+"\n  assert deps[str(root/'services/lobby/include/lobby/LobbyAuthority.h')]==plan['actual_source_sha256']['services/lobby/include/lobby/LobbyAuthority.h']";assert s.count(a)==1;s=s.replace(a,b,1)
a="  require_tool('link',link,Path(linkrec['cwd']))"
b="""  expectednew=plan['current47eda_new_archives']
  for archive in expectednew:assert link.count(archive)==1,archive
  require_tool('link',link,Path(linkrec['cwd']))
  maptext=(out/'bridge.map').read_text()
  loads=[line.split(' ',1)[1].strip() for line in maptext.splitlines() if line.startswith('LOAD ')]
  loaded=[]
  for value in loads:
   p=Path(value) if Path(value).is_absolute() else (Path(linkrec['cwd'])/value).resolve()
   if p.is_file():loaded.append(str(p.resolve()))
  for archive in expectednew:
   assert archive in loaded,archive
   assert sum(Path(p).name==Path(archive).name for p in loaded)==1,archive
   member={'libarena_lobby_authority.a':'LobbyAuthority.cpp.o','libarena_lobby_room_coordinator.a':'RoomCoordinator.cpp.o','libarena_lobby_replay_archiver.a':'ReplayArchiver.cpp.o'}[Path(archive).name]
   assert archive+'('+member+')' in maptext,(archive,member)
  assert all(lib in loaded for lib in plan['current47eda_link_resources'])
  assert 'libarena_lobby_service.a(' not in maptext
  symbols=require_tool('nm',['nm','-C','--defined-only',str(elf)])
  assert sum(' T service::lobby::LobbyAuthority::subscribePublications(' in line for line in symbols.splitlines())==1
  assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols
  e['current47eda_map_proof']={'three_new_archive_extractions':expectednew,'original_link_resources':plan['current47eda_link_resources'],'all_original_link_resources_loaded':True,'new_subscribePublications_strong_definition':1,'no_service_member_extracted':True}
""";assert s.count(a)==1;s=s.replace(a,b,1)
a="  log,rc=run('bridge',[built['ELF'],str(state)],timeout=240)";b="  with (cache/'run-once.claim').open('x') as claim:claim.write(str(out)+'\\n')\n"+a;assert s.count(a)==1;s=s.replace(a,b,1)
ast.parse(s);(out/'bridge.py').write_text(s);plan['script_sha256']=sha(out/'bridge.py');plan['script_syntax']='Python AST PASS; --build/--run not invoked; no C++ compilation or native test';(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n');assert all(sha(Path(p))==v for p,v in oldguards.items())
proof={'state':'OFFLINE_PREPARED_NOT_BUILT_NOT_RUN','output':str(out),'plan_sha':sha(out/'plan.json'),'runner_sha':sha(out/'bridge.py'),'bridge_sha':sha(out/'collector-real-bridge.cpp'),'bridge_byte_identical_to_bcaf':True,'collector_sha':sha(plan['collector']),'new_archives':archives,'actual_link_resource_count':len(libs),'actual_link_resource_operands':len(operands),'parent_source_count':len(e['source_hashes']),'parent_artifact_count':len(e['artifacts']),'parent_inherited_TU_count':len(e['inherited_translation_units']),'old_cache_preserved':True,'preparation_tool_error':'Firstoffline adapter indexed new_archive_hashes by absolutepath butproducer usesbasename: KeyError, no native/setup started. Corrected toactualmetadata basename keys; not productRED.'};(out/'offline-preparation.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof,indent=2))
