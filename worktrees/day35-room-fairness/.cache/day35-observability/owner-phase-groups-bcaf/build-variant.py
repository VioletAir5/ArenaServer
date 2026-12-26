from pathlib import Path
import json,subprocess,hashlib,shlex,time,datetime,os,signal,tarfile,io,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
cache=Path(__file__).resolve().parent
parent=root/'.cache/co-optimized-release/optimized-bcaf78e'
pmeta=json.loads((parent/'evidence.json').read_text())
plan=json.loads((cache/'plan.json').read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
out=cache/('build-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'))
out.mkdir()
e={'state':'STARTED_BUILD_ONLY','out':str(out),'commands':[],'forced':False,'profile_run':False,
'source_commit':plan['sourceHead'],'parent_evidence_sha':sha(parent/'evidence.json'),
'plan_sha':sha(cache/'plan.json'),'fresh_translation_units':[],
'scope':'6fresh cache ownerphaseTUs/currentbcaf parent closure,5private exact-single-member archive-token overrides; no product/oldartifact mutation'}
def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def stable():
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==plan['sourceHead']
    assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
    for path,digest in pmeta['source_hashes'].items():assert sha(root/path)==digest,path
    for path,digest in plan['sourceSHA256'].items():assert sha(root/path)==digest,path
    for name,digest in plan['files'].items():assert sha(cache/name)==digest,name
    for path,digest in pmeta['artifacts'].items():assert sha(path)==digest,path
def run(label,argv,cwd=root,timeout=180):
    start=time.monotonic()
    with (out/(label+'.log')).open('w') as log:
        child=subprocess.Popen(list(map(str,argv)),cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        rec={'label':label,'argv':list(map(str,argv)),'cwd':str(cwd),'pid':child.pid}
        e['commands'].append(rec);save()
        print(json.dumps({'label':label,'pid':child.pid,'out':str(out)}),flush=True)
        try:rec['rc']=child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            e['forced']=True
            os.killpg(child.pid,signal.SIGTERM)
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
            rec['rc']=124
        rec['seconds']=time.monotonic()-start
        rec['pid_gone']=not Path('/proc',str(child.pid)).exists()
        try:os.killpg(child.pid,0);rec['group_gone']=False
        except ProcessLookupError:rec['group_gone']=True
    save();assert rec['rc']==0,(label,rec['rc'])
    return (out/(label+'.log')).read_text()
def compile_command(argv,source,variant,obj,dep):
    args=argv[:];assert args.count(str(source))==1
    args=[str(variant) if s==str(source) else s for s in args]
    args[args.index('-o')+1]=str(obj)
    for option,value in [('-MF',dep),('-MT',obj)]:
        if option in args:args[args.index(option)+1]=str(value)
        else:args.extend([option,str(value)])
    if '-MD' not in args:args.append('-MD')
    args.extend(['-I'+str(cache),'-I'+str(root/'services/lobby/src')])
    assert '-O3' in args and '-DNDEBUG' in args and not any('-fsanitize' in s for s in args)
    return args
save()
try:
    stable()
    header=(cache/'PhaseTiming.hpp').read_text()
    oldheader=(root/'.cache/day35-observability/owner-phase-data-bcaf/PhaseTiming.hpp').read_text()
    e['original_scope_body_exact']=header[header.index('class Scope\n'):header.index('// Five cache-only')].rstrip()==oldheader[oldheader.index('class Scope\n'):oldheader.index('struct Plain\n')].rstrip()
    assert e['original_scope_body_exact']
    archive=subprocess.check_output(['git','archive',plan['sourceHead']],cwd=root)
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        for path,digest in pmeta['source_hashes'].items():
            assert hashlib.sha256(source.extractfile(path).read()).hexdigest()==digest,path
    e['source_archive_verified_files']=len(pmeta['source_hashes']);save()
    authority=next(r for r in pmeta['inherited_translation_units'] if Path(r['source']).name=='LobbyAuthority.cpp')
    co_cmd=next(a for a in pmeta['fresh_compile_commands'] if Path(a[a.index('-c')+1]).name=='RoomCoordinator.cpp')
    helper_cmd=next(a for a in pmeta['fresh_compile_commands'] if Path(a[a.index('-c')+1]).name=='native-release66-co128-manual2s.cpp')
    specs=[('authority',shlex.split(authority['command']),Path(authority['source']),cache/'LobbyAuthority.phase.cpp'),
           ('coordinator',co_cmd,Path(co_cmd[co_cmd.index('-c')+1]),cache/'RoomCoordinator.groups.cpp'),
           ('helper',helper_cmd,Path(helper_cmd[helper_cmd.index('-c')+1]),cache/'native-co128-groups.cpp')]
    for name,source_name,variant in [
        ('worker','RoomWorker.cpp','RoomWorker.groups.cpp'),
        ('archiver','ReplayArchiver.cpp','ReplayArchiver.groups.cpp'),
        ('store','ReplayArchiveStore.cpp','ReplayArchiveStore.groups.cpp')]:
        origin=next(row for row in pmeta['inherited_translation_units'] if Path(row['source']).name==source_name)
        specs.insert(-1,(name,shlex.split(origin['command']),Path(origin['source']),cache/variant))
    objects={};dependencies={}
    for name,origin,original,variant in specs:
        obj=out/(name+'.o');dep=out/(name+'.o.d')
        command=compile_command(origin,original,variant,obj,dep)
        run('compile-'+name,command)
        paths=[Path(s) if Path(s).is_absolute() else root/s for s in shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1])]
        assert (cache/'PhaseTiming.hpp').resolve() in [p.resolve() for p in paths]
        if name=='coordinator':
            private=root/'services/lobby/src/RoomJobIndex.h'
            assert private.resolve() in [p.resolve() for p in paths]
            assert sha(private)==plan['sourceSHA256']['services/lobby/src/RoomJobIndex.h']
        for p in paths:
            assert p.is_file(),str(p)
            dependencies[str(p.resolve())]=sha(p)
        row={'original_source':str(original),'origin_compile_argv':origin,'variant':str(variant),
             'variant_sha':sha(variant),'object':str(obj),'object_sha':sha(obj),
             'dependency':str(dep),'dependency_sha':sha(dep),'actual_compile_argv':command}
        e['fresh_translation_units'].append(row);objects[name]=str(obj);save()
    linkrecord=next(r for r in pmeta['commands'] if r['label']=='link-helper')
    link=linkrecord['command'][:];cwd=Path(linkrecord['cwd'])
    oldobj=parent/'helper.o';oldelf=parent/'helper'
    assert link.count(str(oldobj))==1 and link.count(str(oldelf))==1
    link=[objects['helper'] if a==str(oldobj) else str(out/'helper') if a==str(oldelf) else a for a in link]
    replaced=[]
    for name,stem,member in [('authority','libarena_lobby_authority.a','LobbyAuthority.cpp.o'),
                            ('coordinator','libarena_lobby_room_coordinator.a','RoomCoordinator.cpp.o'),
                            ('worker','libarena_room_worker.a','RoomWorker.cpp.o'),
                            ('archiver','libarena_lobby_replay_archiver.a','ReplayArchiver.cpp.o'),
                            ('store','libarena_lobby_replay_store.a','ReplayArchiveStore.cpp.o')]:
        matches=[i for i,a in enumerate(link) if Path(a).name==stem];assert len(matches)==1
        at=matches[0];path=Path(link[at]);path=path if path.is_absolute() else (cwd/path).resolve()
        members=subprocess.check_output(['ar','t',str(path)],text=True).splitlines();assert members==[member]
        replaced.append({'path':str(path),'SHA':sha(path),'member':member,'replacement':objects[name]})
        link[at]=objects[name]
    link=[a for a in link if not a.startswith('-Wl,-Map=')]
    link.append('-Wl,-Map='+str(out/'helper.map'))
    assert not any('gtest' in a or '--wrap' in a or '--whole-archive' in a or '--allow-multiple' in a for a in link)
    run('link-helper',link,cwd)
    symbols=run('nm-helper',['nm','-C','--defined-only',str(out/'helper')])
    for marker in ['day35_authority_phase_variant_marker','day35_coordinator_phase_variant_marker']:
        assert marker in symbols,marker
    assert sum(l.endswith('arena::day35_phase::metrics') for l in symbols.splitlines())==1
    for data_symbol in ['dataStatuses','dataDoneFalse','ownerGroups','ownerDepth']:
        assert sum(l.endswith('arena::day35_phase::'+data_symbol) for l in symbols.splitlines())==1, data_symbol
    assert 'testing::Test' not in symbols and '__wrap_fdatasync' not in symbols
    for marker in ['day35_authority_phase_variant_marker','day35_coordinator_phase_variant_marker',
                   'day35_worker_owner_groups_variant_marker','day35_archiver_owner_groups_variant_marker',
                   'day35_store_owner_groups_variant_marker']:
        assert sum(l.endswith(' '+marker) for l in symbols.splitlines())==1,marker

    maptext=(out/'helper.map').read_text()
    assert 'libarena_lobby_authority.a(' not in maptext and 'libarena_lobby_room_coordinator.a(' not in maptext
    for original in ['libarena_room_worker.a(','libarena_lobby_replay_archiver.a(','libarena_lobby_replay_store.a(']:
        assert original not in maptext,original

    run('markers-disassembly',['objdump','--disassemble=day35_coordinator_phase_variant_marker',str(out/'helper')])
    assert 'd350c00000000004' in (out/'markers-disassembly.log').read_text().lower()
    authority_disassembly=run('authority-marker-disassembly',['objdump','--disassemble=day35_authority_phase_variant_marker',str(out/'helper')])
    assert 'd350a11000000001' in authority_disassembly.lower()
    for name,marker,expected in [
        ('worker','day35_worker_owner_groups_variant_marker','d350d00000000001'),
        ('archiver','day35_archiver_owner_groups_variant_marker','d350a2c000000001'),
        ('store','day35_store_owner_groups_variant_marker','d350a2d000000001')]:
        disassembly=run(name+'-marker-disassembly',['objdump','--disassemble='+marker,str(out/'helper')])
        assert expected in disassembly.lower(),marker

    ldd=run('ldd-helper',['ldd',str(out/'helper')])
    assert 'not found' not in ldd
    external={}
    for line in ldd.splitlines():
        if not line.strip() or 'linux-vdso' in line:continue
        match=re.search(r'(?:=>\s*)?(/[^\s]+)\s+\(',line);assert match,line
        path=Path(match.group(1)).resolve();external[str(path)]=sha(path)
    assert not any(s in p for p in external for s in ['libubsan','libasan','libtsan'])
    stable()
    assert all(sha(p)==digest for p,digest in dependencies.items())
    assert all(c['pid_gone'] and c['group_gone'] for c in e['commands']) and not e['forced']
    e.update(state='BUILT_AND_LINK_PROVED_NOT_RUN',dependencies=dependencies,external=external,
             replaced_archives=replaced,link_command=link,link_cwd=str(cwd),
             variant_artifacts={str(p):sha(p) for p in [out/'helper',out/'helper.map']+
                [Path(r[k]) for r in e['fresh_translation_units'] for k in ['object','dependency']]},
             inherited_parent_evidence=str(parent/'evidence.json'),
             inherited_translation_units=pmeta['inherited_translation_units'],
             reused_parent_artifacts_stable=True,source_clean=True,
             current_privateheader_actual_d_proved=True,marker_coordinator='0xd350c00000000004',
             marker_authority='0xd350a11000000001',header_scope_hotpath_unchanged=e['original_scope_body_exact'])
except Exception as exc:
    e.update(state='BUILD_SETUP_FAILURE_NOT_PRODUCT_RED',error=repr(exc))
    import traceback
    (out/'error.log').write_text(traceback.format_exc())
finally:
    save();print(json.dumps({'out':str(out),'state':e['state'],'error':e.get('error'),'profile_run':False}),flush=True)
raise SystemExit(0 if e['state']=='BUILT_AND_LINK_PROVED_NOT_RUN' else 1)
