import argparse, hashlib, json, shlex, subprocess, time
from pathlib import Path
parser=argparse.ArgumentParser();parser.add_argument('phase',choices=['red','green']);args=parser.parse_args()
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');base=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');build=base/'build';cache=root/'.cache/day35-marker';phase=cache/args.phase;phase.mkdir(exist_ok=True)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
commands=json.loads((build/'compile_commands.json').read_text());verified=[]
allowed={'tests/lobby/RoomCoordinatorTest.cpp'}
if args.phase=='green':allowed.add('services/lobby/src/RoomCoordinator.cpp')
for rel in subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0'):
 if not rel:continue
 a,b=base/rel,root/rel
 if a.is_file() and b.is_file() and rel not in allowed:
  assert a.read_bytes()==b.read_bytes(), f'Unexpected dependency source difference: {rel}'
  verified.append({'path':rel,'sha256':sha(b)})
# Every reused compiled source is bound to current source; only the explicitly rebuilt TUs differ.
mapping=[]
for c in commands:
 p=Path(c['file']);rel=str(p.relative_to(base)) if p.is_relative_to(base) else None
 if rel and (root/rel).is_file():mapping.append({'source':str(root/rel),'baselineSource':str(p),'sourceSha256':sha(root/rel),'recompiled':rel in allowed,'baselineEqual':p.read_bytes()==(root/rel).read_bytes()})
records=[]
def compile_tu(rel,out):
 entry=next(c for c in commands if c['file']==str(base/rel));argv=shlex.split(entry['command']);mapped=[]
 for token in argv:
  if str(build) not in token:token=token.replace(str(base),str(root))
  mapped.append(token)
 mapped[mapped.index('-o')+1]=str(out)
 record={'source':str(root/rel),'sourceSha256':sha(root/rel),'originalCommand':entry,'argv':mapped,'output':str(out)};records.append(record)
 previousPath=phase/'build-manifest.json'
 previous=json.loads(previousPath.read_text()) if previousPath.exists() else {}
 cached=next((x for x in previous.get('compiled',[]) if x['source']==str(root/rel)),None)
 if out.exists() and cached and cached['sourceSha256']==record['sourceSha256'] and cached['objectSha256']==sha(out):
  record['objectSha256']=sha(out);record['objectCacheReused']=True;return
 record['objectCacheReused']=False
 with (phase/(Path(rel).stem+'.compile.log')).open('w') as log:
  result=subprocess.run(mapped,cwd=root,stdout=log,stderr=subprocess.STDOUT)
 assert result.returncode==0, f'Compile failed: {rel}; see log'
 record['objectSha256']=sha(out)
testObject=phase/'RoomCoordinatorTest.cpp.o';compile_tu('tests/lobby/RoomCoordinatorTest.cpp',testObject)
linkFile=build/'tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt';link=shlex.split(linkFile.read_text());linkcwd=build/'tests/lobby';normalized=[]
for token in link:
 if token.endswith(('.a','.so','.o')) or '.so.' in token:
  p=Path(token);token=str((linkcwd/p).resolve()) if not p.is_absolute() else token
 normalized.append(token)
normalized[normalized.index('-o')+1]=str(phase/'arena_lobby_room_coordinator_tests')
oldTest=str((linkcwd/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o').resolve());normalized[normalized.index(oldTest)]=str(testObject)
if args.phase=='green':
 obj=phase/'RoomCoordinator.cpp.o';compile_tu('services/lobby/src/RoomCoordinator.cpp',obj)
 archive=phase/'libarena_lobby_room_coordinator.a';subprocess.run(['ar','rcs',str(archive),str(obj)],check=True)
 normalized[normalized.index(str(build/'services/lobby/libarena_lobby_room_coordinator.a'))]=str(archive)
with (phase/'link.log').open('w') as log:subprocess.run(normalized,cwd=linkcwd,stdout=log,stderr=subprocess.STDOUT,check=True)
libs=[{'path':p,'sha256':sha(p)} for p in normalized if p.endswith('.a') or '.so' in p and Path(p).is_file()]
manifest={'phase':args.phase,'sourceCommit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'sourceRoot':str(root),'acceptedBaselineRoot':str(base),'flags':'Accepted Debug g++15 C++23 UBSan; source include roots remapped to Day35; generated headers retain accepted Day34 build root','compiled':records,'compileSourceMappings':mapping,'mappedSourceCount':len(mapping),'unchangedTrackedDependencies':verified,'linkArgv':normalized,'linkedLibraries':libs,'binary':str(phase/'arena_lobby_room_coordinator_tests'),'binarySha256':sha(phase/'arena_lobby_room_coordinator_tests'),'limits':'Focused explicitly mapped fixture, not a normal full build or Day35 performance acceptance'}
(phase/'build-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps({'phase':args.phase,'binary':manifest['binary'],'mappedSourceCount':len(mapping),'compiled':[r['source'] for r in records]}),flush=True)