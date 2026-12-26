
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib,json,os,re,shlex,shutil,subprocess,time
source=Path(__file__).resolve().parents[2]
scratch=Path(__file__).resolve().parent
mirror=source.parent/'day35-capacity-plan'
baseline_worktree=source.parent/'day35-same-room-tick-batch'
base='aaa43a105c50f80ee37a1998849819d0ce739229'
parent='93cd3bffee32f579a49082ea341495a8f037e84c'
def git(repo,*args):
    return subprocess.check_output(['git',*args],cwd=repo,text=True).strip()
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024), b''): digest.update(block)
    return digest.hexdigest()
def get(path):return json.loads(Path(path).read_text())
head=git(source,'rev-parse','HEAD')
assert git(source,'rev-parse','HEAD^')==parent and not git(source,'status','--porcelain')
assert git(mirror,'rev-parse','HEAD')==base and not git(mirror,'status','--porcelain')
ptr=get(scratch/'latest-debug.json')
assert sha(ptr['evidence'])==ptr['sha256']
debug=get(ptr['evidence'])
changes=git(source,'diff','--name-only',base,head).splitlines()
assert debug['status']=='passed' and set(debug['source_pins'])==set(changes)
assert all(sha(source/p)==h for p,h in debug['source_pins'].items())

ref=get(baseline_worktree/'.cache/normal-check/latest-release.json')
assert sha(ref['evidence'])==ref['sha256']=='8d15131874346c28e49243d11dbbb626f8d9ec97d708dcb6585e6c9ddcc63097'
a=get(ref['evidence'])
assert a['mirror_head']==base and a['test_total']==225 and a['test_failed']==0
build=Path(a['build_directory'])
previous=get('/home/wzt/ArenaServer/.cache/worktrees/day35-match-release/.cache/normal-check/latest-release.json')
assert sha(previous['evidence'])==previous['sha256']=='e8301ab4fa6f11cf9d9be282a27314e4ab5bae7d25b40e90a9dc3006a13435c1'
prev=get(previous['evidence'])
assert prev['source_commit']=='47465bd4fb59682affb5e3812da403e3d5316e29'
assert set(git(source,'diff','--name-only',prev['source_commit'],parent).splitlines())=={'tests/lobby/PublicFairnessController.py','tests/lobby/PublicFairnessControllerTest.py','tests/lobby/PublicProcessFixture.py'}
prev_map=Path(previous['evidence']).parent/'link.map'
assert sha(prev_map)==prev['map_sha256']
archive_members=set(re.findall(r'^([^\s()]+\.a)\(([^\s()]+\.o)\)$',prev_map.read_text(),re.M))
link_dir=build/'services/lobby'
assert sha(build/'compile_commands.json')==a['compiler_commands_sha256']
assert all(sha(p)==h for p,h in a['MD_closure'].items())
assert all(sha(build/p)==h for p,h in a['ELFs'].items())
os.umask(0o077)
r=scratch/('release-'+time.strftime('%Y%m%d-%H%M%S')); r.mkdir()
view=r/'view'
objects=r/'objects'; objects.mkdir()
evidence=r/'evidence.json'
e={'status':'failed','scope':'Exact Release build of Day35 immutable-seed cutoff cost projection using sealed build recipes',
   'base':base,'source_commit':head,'validated_debug_sha256':ptr['sha256'],'archived_release_sha256':ref['sha256'],
   'source_pins':debug['source_pins'],'commands':[],'objects':{},'link_inputs':{}}
def save():
    evidence.write_text(json.dumps(e,indent=2)+'\n')
def run(step,args,cwd):
    start=time.monotonic()
    log=r/(step+'.log')
    env={k:v for k,v in os.environ.items() if not k.startswith('LD_')}
    with log.open('wb') as out:
        status=subprocess.run(args,cwd=cwd,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=170).returncode
    if status:
        print(step,status,'\n'.join(log.read_text(errors='replace').splitlines()[-25:]),flush=True)
        raise AssertionError(step)
    print(step,status,flush=True)
    return {'step':step,'status':status,'seconds':time.monotonic()-start,'sha256':sha(log)}
def recipe_paths(item):
    args=shlex.split(item['command'])
    cwd=Path(item['directory'])
    output=(cwd/args[args.index('-o')+1]).resolve()
    return args,cwd,output
def deps(path,cwd):
    body=path.read_text().replace(chr(92)+'\n',' ').split(':',1)[1]
    return [(cwd/item).resolve() for item in shlex.split(body)]
def rebuild(item):
    args,cwd,old_object=recipe_paths(item)
    old_source=Path(item['file'])
    relative=old_source.relative_to(mirror)
    assert '-O3' in args and '-DNDEBUG' in args and not any('sanitize' in x for x in args)
    assert args[args.index(str(old_source))-1]=='-c'
    args[args.index(str(old_source))]=str(source/relative)
    for i,arg in enumerate(args):
        if arg.startswith('-I'+str(mirror)+'/'):
            args[i]='-I'+str(source)+arg[len('-I'+str(mirror)):]
    object_path=objects/old_object.name
    dep=object_path.with_suffix('.d')
    assert not object_path.exists() and not dep.exists()
    args[args.index('-o')+1]=str(object_path)
    args+=['-MD','-MF',str(dep)]
    result=run('compile-'+relative.stem,args,cwd)
    found={}
    for path in deps(dep,cwd):
        digest=sha(path)
        if path.is_relative_to(source):
            rel=str(path.relative_to(source))
            wanted=debug['source_pins'].get(rel) or a['MD_closure'].get(str(mirror/rel))
        else:
            wanted=a['MD_closure'].get(str(path))
        assert wanted==digest,(path,wanted,digest)
        found[str(path)]=digest
    return old_object,object_path,result,found
try:
    selected=[]
    previously_linked=set(prev['compile_sources'])
    active_archives={((link_dir/lib).resolve().parent,Path(lib).stem.removeprefix('lib')+'.dir',member)
                     for lib,member in archive_members}
    repo_paths={str(mirror/p) for p in changes if Path(p).suffix=='.h'}
    for item in get(build/'compile_commands.json'):
        path=Path(item['file'])
        if not path.is_relative_to(mirror) or path.suffix != '.cpp':
            continue
        args,cwd,ob=recipe_paths(item)
        if not ob.is_relative_to(build):
            continue
        parts=ob.relative_to(build).parts
        if 'CMakeFiles' not in parts:
            continue
        idx=parts.index('CMakeFiles')
        archived=(build.joinpath(*parts[:idx]),parts[idx+1],ob.name) in active_archives
        direct=ob.is_relative_to(link_dir/'CMakeFiles/ArenaLobby.dir')
        relative=str(path.relative_to(mirror))
        modified=relative in changes
        dep=ob.with_name(ob.name+'.d')
        prior_replacement=relative in previously_linked and (
            ob.is_relative_to(link_dir) or ob.is_relative_to(build/'shared')
        )
        if (archived or direct or prior_replacement) and dep.is_file() and (
            modified or repo_paths.intersection(map(str,deps(dep,cwd)))
        ):
            selected.append(item)
    names={str(Path(item['file']).relative_to(mirror)) for item in selected}
    assert previously_linked<=names,(previously_linked,names)
    assert {'services/lobby/src/RoomClient.cpp','shared/src/rpc/Client.cpp','shared/src/persistence/AtomicJournal.cpp'}<=names,names
    assert len(names)==len(selected),[(item['file'],str(recipe_paths(item)[2])) for item in selected]
    e['compile_sources']=sorted(names)
    print('compiling',len(selected),'exact dependency-affected Release units',flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        outputs=list(pool.map(rebuild,selected))
    e['commands']=[row[2] for row in outputs]
    e['objects']={str(row[1]):sha(row[1]) for row in outputs}
    e['dependencies']={f:h for row in outputs for f,h in row[3].items()}
    link_dir=build/'services/lobby'
    target=view/'services/lobby/ArenaLobby'; target.parent.mkdir(parents=True)
    argv=shlex.split((link_dir/'CMakeFiles/ArenaLobby.dir/link.txt').read_text())
    argv[argv.index('-o')+1]=str(target)
    insert=[]
    for original,obj,_,_ in outputs:
        matches=[i for i,x in enumerate(argv) if not x.startswith('-') and (link_dir/x).resolve()==original]
        if len(matches)==1:
            argv[matches[0]]=str(obj)
        else:
            assert not matches and not original.is_relative_to(link_dir/'CMakeFiles/ArenaLobby.dir')
            insert.append(str(obj))
    argv[1:1]=insert
    map_file=r/'link.map'
    argv.append('-Wl,-Map='+str(map_file))
    for i,x in enumerate(argv[1:],1):
        f=(link_dir/x).resolve()
        if argv[i-1]!='-o' and not x.startswith('-') and f.is_file():
            e['link_inputs'][str(f)]=sha(f)
    e['commands'].append(run('link',argv,link_dir))
    maps=map_file.read_text()
    for original,obj,_,_ in outputs:
        assert str(obj) in maps and '('+original.name+')' not in maps and os.path.relpath(original,link_dir) not in maps
    e['commands'].append(run('dynamic',['/usr/bin/readelf','-d',str(target)],source))
    assert not any(x in (r/'dynamic.log').read_text() for x in ('libasan','libubsan'))
    for name in list(a['ELFs'])+['shared/generated/rpc.desc']:
        path=view/name
        if path!=target:
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(build/name,path)
            assert sha(path)==sha(build/name)
        e.setdefault('ELFs',{})[name]=sha(path)
    assert all(sha(p)==h for p,h in a['MD_closure'].items())
    assert all(sha(p)==h for p,h in e['link_inputs'].items())
    assert all(sha(source/p)==h for p,h in debug['source_pins'].items())
    assert all(sha(build/name)==h for name,h in a['ELFs'].items())
    e['map_sha256']=sha(map_file)
    e['view']=str(view)
    e['status']='passed'
finally:
    save()
    print('release evidence',evidence,sha(evidence),e['status'],flush=True)
    if e['status']=='passed':
        (scratch/'latest-release.json').write_text(json.dumps({'evidence':str(evidence),'sha256':sha(evidence)},indent=2)+'\n')
