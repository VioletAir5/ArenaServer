from pathlib import Path
import json,hashlib,difflib,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';original=cache/'original';rel='services/lobby/CMakeLists.txt';source=root/rel;s=source.read_text();line='target_link_libraries(arena_lobby_service PUBLIC arena_lobby_replay_archiver)\n';assert line not in s
assert s.index('add_library(arena_lobby_replay_archiver')<len(s)
for tree,text in [(original,s),(green,s+line)]:p=tree/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text)
# Read target link edges only; this is static graph validation, not configure.
edges={}
for p in root.rglob('CMakeLists.txt'):
 if any(x in p.relative_to(root).parts for x in ['.cache','build','build-release','build-asan','build-tsan']):continue
 text=(green/rel).read_text() if p==source else p.read_text()
 for body in re.findall(r'target_link_libraries\((.*?)\)',text,re.S):
  values=body.split()
  if not values:continue
  edges.setdefault(values[0],set()).update(v for v in values[1:] if v not in ['PUBLIC','PRIVATE','INTERFACE'])
seen=set();pending=['arena_lobby_replay_archiver']
while pending:
 n=pending.pop()
 if n in seen:continue
 seen.add(n);pending.extend(edges.get(n,set())-seen)
assert 'arena_lobby_service' not in seen
assert 'arena_lobby_replay_archiver' in edges['arena_lobby_service'] and 'arena_lobby_authority' in edges['arena_lobby_replay_archiver']
m=json.loads((cache/'manifest.json').read_text());m['files'][rel]={'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'green_sha256':hashlib.sha256((green/rel).read_bytes()).hexdigest(),'origin':'Root existing uncommitted Archiver target retained; cache adds one Service PUBLIC link after its definition'};patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['source_sha256'],relative
 patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch));r=json.loads((cache/'review.json').read_text());r['scope']=list(m['files']);r['status']='UNCOMPILED CACHE CANDIDATE; actual 6 tracked inputs unchanged';r['cmake']='adds one PUBLIC service->replay_archiver edge after Archiver target; existing Archiver->Authority/Store edges retained; static link graph has no path Archiver->Service';r['integration_requirements']=[x for x in r['integration_requirements'] if x!='Root CMake Service link ReplayArchiver'];(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n')
a={'cache_only':True,'files':len(m['files']),'cmake_source_sha256':m['files'][rel]['source_sha256'],'cmake_candidate_sha256':m['files'][rel]['green_sha256'],'edge_added':'arena_lobby_service PUBLIC arena_lobby_replay_archiver','archiver_reachable_includes_service':False,'no_cycle_for_added_edge':True,'not_configured_or_built':True,'all_actual_inputs_match_original':True};(cache/'cmake-link-audit.json').write_text(json.dumps(a,indent=2)+'\n');print(json.dumps(a,indent=2))