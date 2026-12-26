#!/usr/bin/env python3
"""Compile one private boundary-diagnostic helper and link the sealed V22 production closure. Never run business."""
import argparse, hashlib, json, os, pathlib, re, shlex, signal, subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
T=json.loads((HERE/'baseline.json').read_text())
C=json.loads((HERE/'build-commands.json').read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

def git(*args): return subprocess.check_output(['git',*args],cwd=P['root'],text=True).strip()

def inputs():
    for path,h in P['pins'].items(): assert sha(path)==h,('input drift',path)

def depfiles(path):
    text=pathlib.Path(path).read_text().replace(chr(92)+chr(10),' ')
    result={}
    for token in shlex.split(text.split(':',1)[1]):
        p=pathlib.Path(token)
        if not p.is_absolute(): p=pathlib.Path(T['build'])/p
        p=p.resolve(); assert p.is_file(),('missing dependency',p)
        result[str(p)]=sha(p)
    return result

def ar_members(path):
    data=pathlib.Path(path).read_bytes()
    assert data.startswith(b'!<arch>\n'),'Expected ordinary GNU archive'
    pos=8; names=b''; result={}
    while pos<len(data):
        header=data[pos:pos+60]; assert len(header)==60 and header[58:60]==bytes((96,10))
        count=int(header[48:58]); name=header[:16].decode().strip()
        payload=data[pos+60:pos+60+count]; assert len(payload)==count
        pos+=60+count+(count%2)
        if name=='//': names=payload; continue
        if name in ('/','/SYM64/'): continue
        if name.startswith('#1/'):
            length=int(name[3:]); name=payload[:length].decode().rstrip('\0'); payload=payload[length:]
        elif name.startswith('/') and name[1:].isdigit():
            offset=int(name[1:]); end=names.find(b'/\n',offset); assert end>=0
            name=names[offset:end].decode()
        else: name=name.rstrip('/')
        assert name not in result,('duplicate archive member',name)
        result[name]=hashlib.sha256(payload).hexdigest()
    assert pos==len(data)
    return result

def identity(pid):
    f=(pathlib.Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'starttoken':int(f[19])}

def same(old):
    try: return identity(old['pid'])==old
    except (FileNotFoundError,ProcessLookupError): return False

def group(pid):
    result=[]
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            if int((p/'stat').read_text().rsplit(')',1)[1].split()[2])==pid:result.append(int(p.name))
        except (FileNotFoundError,ProcessLookupError,PermissionError):pass
    return result


def frozen():
    assert git('rev-parse','HEAD')==P['source_commit']==T['source_commit']
    assert not git('status','--porcelain','--untracked-files=no')
    inputs()
    assert sha(T['evidence'])==T['evidence_sha256']

def retained_dependencies():
    result={}; files={}
    for obj,expected in T['objects'].items():
        assert sha(obj)==expected
        dep=obj+'.d'; current=depfiles(dep)
        assert str(pathlib.Path(T['object_sources'][obj]).resolve()) in current
        assert all(T['dependencies'].get(p)==h for p,h in current.items()), ('uncovered retained dependency',obj)
        result.update(current); files[dep]=sha(dep)
    return result,files

ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true');ap.add_argument('--out')
a=ap.parse_args();assert a.run and a.out,'Separate Root native BUILD grant required; no automatic build/prepare/run'
frozen();out=pathlib.Path(a.out).resolve();assert out.parent==HERE and not out.exists()
out.mkdir();fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()));threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'DIAGNOSTIC_HELPER_BUILD_STARTED','source_commit':P['source_commit'],'plan_sha':sha(PLAN),
   'normal_audit':T['normal_audit'],'profile':P['profile'],'prepared_files':P['prepared_files'],'commands':[],
   'business_run':False,'formal_slo':False,'diagnostic_not_SLO':True,'forced':False,'fresh_TU_count':0,
   'actual_current_compile_executions':0,'current_production_TU_count':0,'current_new_helper_TU_count':0,
   'current_linked_TU_count':0,'complete_linked_TUs':53,'retained_compatible_TU_count':52,
   'verified_complete_closure':False,'all_repo_objects_from_fresh_build':False,'fd_before':fd_before,'threads_before':threads_before,
   'provenance':'One current private helper TU plus 52 sealed V22 production objects; no production compile, CMake, archive mutation or Service link.'}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def expand(argv): return [x.replace('<OUT>',str(out)) for x in argv]

def run(label, argv, cwd, seconds=120):
    row = {'label': label, 'argv': argv, 'cwd': cwd}
    e['commands'].append(row)
    with (out / (label + '.log')).open('wb') as log:
        child = subprocess.Popen(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            owned = identity(child.pid)
        except FileNotFoundError:
            # A very short ar/readelf command may already have exited.
            owned = {'pid': child.pid, 'starttoken': None}
        row['identity'] = owned
        save()
        try:
            rc = child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            e['forced'] = True
            row['timeout'] = True
            row['cleanup_signals'] = []
            try:
                if same(owned) and os.getpgid(child.pid) == child.pid:
                    os.killpg(child.pid, signal.SIGTERM)
                    row['sent_signal'] = 'SIGTERM'
                    row['cleanup_signals'].append({'signal': 'SIGTERM', 'identity': owned})
            except ProcessLookupError:
                pass
            try:
                rc = child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # Only this owned compiler/linker group: never a business process.
                try:
                    if same(owned) and os.getpgid(child.pid) == child.pid:
                        os.killpg(child.pid, signal.SIGKILL)
                        row['cleanup_signals'].append({'signal': 'SIGKILL', 'identity': owned})
                except ProcessLookupError:
                    pass
                try:
                    rc = child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    rc = None
                    row['cleanup_residual_requires_root_handling'] = True
        row.update(rc=rc, pid_gone=not same(owned), group_remaining=group(child.pid))
    save()
    assert rc == 0 and not row.get('timeout') and row['pid_gone'] and not row['group_remaining'], (label, row)


try:
    save();dep_before,depfiles_before=retained_dependencies()
    archive_proofs={p:ar_members(p) for p in T['archives']}
    assert archive_proofs==T['archive_members'] and sum(len(x) for x in archive_proofs.values())==52
    e['archive_member_proofs']={p:{'sha256':sha(p),'members':v,'formal_linked':True} for p,v in archive_proofs.items()}
    e['original_dependency_files_before']=depfiles_before;save()
    run('compile-private-arm-boundary-helper',expand(C['compile_helper']['argv']),C['compile_helper']['cwd'],180)
    e['actual_current_compile_executions']=1
    d=out/'managed-helper.d';actual=depfiles(d);dependency_sha=sha(d)
    private_source=str(HERE/'managed-hot-entry.cpp');private_header=str(HERE/'DueCohortCollector.candidate.h')
    assert actual.get(private_source)==P['pins'][private_source]
    assert actual.get(private_header)==P['pins'][private_header] and T['old_collector'] not in actual, 'Private collector shadow not proven by actual MMD'
    allowed={**T['dependencies'],**T['actual_helper_dependencies'],**P['pins']}
    assert all(allowed.get(p)==h for p,h in actual.items()), 'Actual private-helper dependency not covered by sealed V22 MMD/full-MD/pins'
    e.update(actual_helper_dependency_file=str(d),actual_helper_dependency_file_sha256=dependency_sha,actual_helper_dependencies=actual)
    save();run('link-private-arm-boundary-helper',expand(C['link']['argv']),C['link']['cwd'],120)
    assert sha(d)==dependency_sha and depfiles(d)==actual
    loads={}
    for line in (out/'managed.map').read_text().splitlines():
        if not line.startswith('LOAD '):continue
        p=pathlib.Path(line[5:].strip());p=p if p.is_absolute() else pathlib.Path(C['link']['cwd'])/p;p=p.resolve()
        if p.is_file():loads[str(p)]=sha(p)
    repo_ar={p:h for p,h in loads.items() if p.endswith('.a') and pathlib.Path(p).is_relative_to(P['root'])}
    assert repo_ar==T['archives'] and str(out/'managed-helper.o') in loads and T['old_helper_object'] not in loads
    assert {p:h for p,h in loads.items() if p.endswith('.a') and not pathlib.Path(p).is_relative_to(P['root'])}==T['system_static_archives']
    assert not any(pathlib.Path(p).name=='libarena_lobby_service.a' for p in loads), 'Extra Service must remain unlinked'
    run('readelf-dynamic',['/usr/bin/readelf','-dW',str(out/'managed-entry')],P['root'],30)
    run('ldd',['/usr/bin/ldd',str(out/'managed-entry')],P['root'],30)
    dsos={}
    for line in (out/'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m=re.search(r'=>\s+(/\S+)',line) or re.match(r'\s*(/\S+)',line)
        if m:p=pathlib.Path(m.group(1)).resolve();dsos[str(p)]=sha(p)
    assert dsos==T['DSOs']
    dep_after,depfiles_after=retained_dependencies();assert dep_after==dep_before and depfiles_after==depfiles_before
    assert {p:ar_members(p) for p in T['archives']}==archive_proofs
    assert sha(d)==dependency_sha and depfiles(d)==actual
    frozen();assert sha(PLAN)==e['plan_sha']
    objects={**T['objects'],str(out/'managed-helper.o'):sha(out/'managed-helper.o')};assert len(objects)==53
    e.update(status='BUILT_DIAGNOSTIC_NOT_RUN',fresh_TU_count=1,current_new_helper_TU_count=1,current_linked_TU_count=1,
             actual_current_compile_executions=1,verified_complete_closure=True,source_stable=True,
             ELF=str(out/'managed-entry'),ELF_sha=sha(out/'managed-entry'),objects=objects,map_LOAD_SHA=loads,DSOs=dsos,
             dependencies={**T['dependencies'],**actual},original_dependency_files_after=depfiles_after,
             original_inputs_stable_before_after=True,private_collector_actual_MMD_proven=True,
             all_owned_groups_gone=all(x['pid_gone'] and not x['group_remaining'] for x in e['commands']))
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=repr(error));raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    if not e['parent_resources_stable']:e['status']='FAILED_PRESERVED_NO_RETRY'
    save()
assert e['parent_resources_stable']
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha':e['ELF_sha'],'actual_current_compile_executions':1,'retained_linked':52,'linked_origins':53,'business_run':False}))
