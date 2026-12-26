from pathlib import Path
import hashlib,json,os,shlex,shutil,subprocess,time
os.umask(0o077)

R=Path('/home/wzt/ArenaServer')
C=R/'.cache/worktrees/day35-room-fairness'
M=R/'.cache/worktrees/day35-capacity-plan'
source_repo=R/'.cache/worktrees/day35-same-room-tick-batch'
D=source_repo/'.cache/coordinator-first-cutoff-current'
Bsrc=D/'sources'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
qualified=source_repo/'.cache/normal-check/latest-release.json'
pin=json.loads(qualified.read_text())
assert sha(pin['evidence'])==pin['sha256']=='8d15131874346c28e49243d11dbbb626f8d9ec97d708dcb6585e6c9ddcc63097'
base=json.loads(Path(pin['evidence']).read_text())
assert base['state']=='ordinary_passed_not_acceptance' and base['test_total']==225 and base['test_failed']==0
S=json.loads((D/'source-pins.json').read_text())
assert base['mirror_head']==S['head']
for p in [source_repo,M]:
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=p,text=True).strip()==S['head']
    assert not subprocess.check_output(['git','status','--porcelain'],cwd=p,text=True)
    assert all(sha(p/f)==h for f,h in S['source_pins'].items())
for f,h in S['diagnostic_pins'].items():assert sha(Bsrc/f)==h
for f,h in base['MD_closure'].items():assert sha(f)==h
B=Path(base['build_directory'])
for f,h in base['ELFs'].items():assert sha(B/f)==h
A=D/('release-'+time.strftime('%Y%m%d-%H%M%S'))
A.mkdir(mode=0o700)
O=A/'obj';O.mkdir()
V=A/'view';V.mkdir()
E={'state':'building','source_commit':S['head'],'trace_source_manifest_sha256':sha(D/'source-pins.json'),'clean_normal_release_sha256':pin['sha256'],'view':str(V),'steps':[],'formalDay35':False}
def save():(A/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
save()
(D/'active.json').write_text(json.dumps({'evidence':str(A/'evidence.json')})+'\n')
def run(name, argv, cwd):
    log=A/(name+'.log')
    start=time.monotonic()
    env={k:v for k,v in os.environ.items() if not k.startswith('LD_')}
    with log.open('wb') as out:
        rc=subprocess.run(argv,cwd=cwd,env=env,stdout=out,stderr=subprocess.STDOUT).returncode
    E['steps'].append({'step':name,'rc':rc,'seconds':time.monotonic()-start,'argv':list(map(str,argv)),'log_sha256':sha(log)})
    save()
    print(name,rc,flush=True)
    if rc:
        print('\n'.join(log.read_text(errors='replace').splitlines()[-14:]),flush=True)
        raise ValueError(name+' failed')
try:
    recipes=json.loads((B/'compile_commands.json').read_text())
    objs=[]
    deps={}
    for source in S['source_pins']:
        item=next(row for row in recipes if row['file']==str(M/source))
        args=shlex.split(item['command'])
        assert '-DNDEBUG' in args and '-O3' in args and not any('sanitize' in x for x in args)
        path=Path(item['file'])
        variant=Bsrc/path.name
        index=args.index(str(path));assert args[index-1]=='-c'
        args[index]=str(variant)
        output=O/(path.stem+'.o')
        dep=O/(path.stem+'.d')
        args[args.index('-o')+1]=str(output)
        args+=['-iquote',str(path.parent),'-MD','-MF',str(dep)]
        cwd=Path(item['directory'])
        run('compile-'+path.stem,args,cwd)
        objs.append(output)
        for item in shlex.split(dep.read_text().replace(chr(92)+'\n',' ').split(':',1)[1]):
            dep_path=(cwd/item).resolve()
            h=sha(dep_path)
            if not dep_path.is_relative_to(Bsrc):
                assert base['MD_closure'].get(str(dep_path))==h,(dep_path,'new dependency')
            deps[str(dep_path)]=h
    E['dependencies']=deps
    E['objects']={str(p):sha(p) for p in objs}
    save()
    lobby='services/lobby/ArenaLobby'
    l=V/lobby;l.parent.mkdir(parents=True)
    linkdir=B/'services/lobby'
    args=shlex.split((linkdir/'CMakeFiles/ArenaLobby.dir/link.txt').read_text())
    inputs={}
    skip=False
    for f in args[1:]:
        if skip:
            skip=False
            continue
        if f=='-o':
            skip=True
            continue
        path=linkdir/f
        if not f.startswith('-') and path.is_file():
            inputs[str(path.resolve())]=sha(path)
    E['link_inputs']=inputs
    args[args.index('-o')+1]=str(l)
    map_file=A/'map.txt'
    args=[args[0],*map(str,objs),*args[1:],'-Wl,-Map='+str(map_file)]
    run('link',args,linkdir)
    map_text=map_file.read_text()
    assert all(str(obj) in map_text for obj in objs)
    assert not any(f'({obj.name.replace(".o",".cpp.o")})' in map_text for obj in objs),'baseline archive object extracted'
    paths=list(base['ELFs'])+['shared/generated/rpc.desc']
    for f in paths:
        assert sha(B/f)==(base['ELFs'].get(f) or S['extra_artifact_pins'][f])
        if f==lobby:continue
        dst=V/f;dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(B/f,dst)
        assert sha(dst)==sha(B/f)
    assert all(sha(path)==h for path,h in inputs.items())
    assert all(sha(path)==h for path,h in deps.items())
    assert all(sha(path)==h for path,h in base['MD_closure'].items())
    assert all(sha(B/f)==h for f,h in base['ELFs'].items())
    E['ELFs']={f:sha(V/f) for f in paths}
    E['map_sha256']=sha(map_file)
    E['state']='private_observer_ELF_built'
except BaseException as ex:
    E.update(state='failed_preserved',error=repr(ex));raise
finally:save()
print(json.dumps({'evidence':str(A/'evidence.json'),'sha256':sha(A/'evidence.json'),'view':str(V),'dependency_files':len(deps)}),flush=True)
