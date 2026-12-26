#!/usr/bin/env python3
"""Isolated ACK diagnostic Release build only; never starts business."""
import argparse, hashlib, json, os, pathlib, re, shlex, signal, subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def git(*args): return subprocess.check_output(['git',*args],cwd=P['root'],text=True).strip()
def pinned(path,digest): assert sha(path)==digest,('input drift',path)
def source():
    assert git('rev-parse','HEAD')==P['source_commit']
    assert not git('status','--porcelain','--untracked-files=no')
    for path,digest in P['pins'].items(): pinned(path,digest)
def flags(argv):
    assert '-O3' in argv and '-DNDEBUG' in argv
    assert not any('sanitize' in x or x in ('-O0','-O1','-O2','-Os','-Og') for x in argv)
def depfiles(path,cwd):
    raw=pathlib.Path(path).read_text().replace(chr(92)+chr(10),' ')
    result={}
    for token in shlex.split(raw.split(':',1)[1]):
        p=pathlib.Path(token)
        if not p.is_absolute(): p=pathlib.Path(cwd)/p
        p=p.resolve(); assert p.is_file(),('missing dependency',str(p))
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

ap=argparse.ArgumentParser()
ap.add_argument('--out',required=True)
ap.add_argument('--run',action='store_true')
a=ap.parse_args()
assert a.run,'Separate Root build grant required'
assert P['ordinary_189_proof'] is not None,'Actual ordinary189 must pass and be bound first'
Q=P['ordinary_189_proof']
assert Q['passed'] is True and Q['total_cases']==189 and Q['root_reviewed'] is True
for key in ('evidence','audit'):
    pinned(Q[key]['path'],Q[key]['sha256'])
ordinary=json.loads(pathlib.Path(Q['evidence']['path']).read_text())
assert ordinary['status']=='ISOLATED_ACK_DIAGNOSTIC_189_ORDINARY_PASS_NOT_SLO'
assert ordinary['source_commit']==P['source_commit']
assert {k:len(v) for k,v in ordinary['actual_cases'].items()}=={'header':5,'oracle':1,'AH':101,'Co':49,'Worker':33}
assert ordinary['independent_AH_business_oracle']['matches'] is True
for key in ('protected_inputs_stable','resources_balanced','runner_stable','source_current_clean'):
    assert ordinary[key] is True,('ordinary verification failed',key)
assert not ordinary['remaining_groups']
for row in ordinary['commands']:
    assert row['rc']==0 and not row['signals'] and not row['remaining_group']
assert set(ordinary['private_archive_member_proofs'])=={'AH','Co','Worker'}
source()
O=json.loads(pathlib.Path(P['origins']).read_text())
R=O['release']
B=json.loads(pathlib.Path(R['evidence']).read_text())
pinned(R['evidence'],R['evidence_sha256'])
assert B['status']=='BUILT_NOT_RUN'
assert B['source_commit']==P['source_commit'] and len(B['objects'])==53
for row in B['compile_rows']: flags(row['argv'])
for recipe in R['compile'].values(): flags(recipe['argv'])
out=pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and out!=HERE and not out.exists()
out.mkdir(); (out/'release').mkdir()
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'DIAGNOSTIC_RELEASE_BUILD_STARTED','source_commit':P['source_commit'],
   'plan_sha256':sha(PLAN),'builder_sha256':sha(__file__),'ordinary_189_proof':Q,
   'commands':[],'forced':False,'business_run':False,'diagnostic_not_SLO':True,
   'actual_current_compile_executions':0,'planned_new_instrumented_TUs':3,
   'retained_compatible_TUs':50,'complete_linked_origin_TUs':53,
   'ELF':None,'ELF_sha256':None,'fd_before':fd_before,'threads_before':threads_before}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
replacements={'<OUT>':str(out),**P['source_placeholders']}
def expand(argv):
    for before,after in replacements.items(): argv=[v.replace(before,after) for v in argv]
    assert not any('<' in value or '>' in value for value in argv),'Unresolved output/source placeholder'
    return argv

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


protected={}
def protect(path,digest=None):
    path=str(pathlib.Path(path).resolve())
    actual=sha(path)
    if digest is not None: assert actual==digest,('original input drift',path)
    protected[path]={'sha256':actual,'mtime_ns':pathlib.Path(path).stat().st_mtime_ns}
def originals():
    for path,item in protected.items():
        assert sha(path)==item['sha256'] and pathlib.Path(path).stat().st_mtime_ns==item['mtime_ns'],('original changed',path)
def dependency_guard():
    for path,digest in B['dependencies'].items(): pinned(path,digest)
try:
    save()
    for path,digest in B['objects'].items(): protect(path,digest)
    for path,digest in B['map_LOAD_SHA'].items(): protect(path,digest)
    for path,digest in B['DSOs'].items(): protect(path,digest)
    protect(B['ELF'],B['ELF_sha'])
    for path,digest in B['dependencies'].items(): protect(path,digest)
    # Original helper .d is inherited provenance, not a fabricated J64 .d.
    prior=json.loads(pathlib.Path(P['original_release_baseline']).read_text())
    protect(prior['old_helper_dep'])
    for row in B['compile_rows']:
        if row['object']==R['link']['old_helper']: continue
        protect(row['object']+'.d')
    for recipe in R['archives'].values():
        protect(recipe['recipe'],recipe['recipe_sha256'])
    e['protected_original_inputs']=protected
    dependency_guard()
    changed={recipe['original_object'] for recipe in R['archives'].values()}
    assert len(changed)==3 and changed.issubset(B['objects'])
    new_objects={}; new_deps={}; archive_proofs={}
    for key in ('AH','Co','Worker'):
        recipe=R['compile'][key]
        output=pathlib.Path(expand([recipe['output']])[0])
        output.parent.mkdir(parents=True,exist_ok=True)
        run('compile-'+key,expand(recipe['argv']),recipe['cwd'],180)
        e['actual_current_compile_executions']+=1
        new_objects[str(output)]=sha(output)
        dependencies=depfiles(str(output)+'.d',recipe['cwd'])
        assert P['source_placeholders']['<DIAG_'+key+'_CPP>'] in dependencies
        assert P['private_header'] in dependencies
        required={'AH':['RoomIngress.h'],'Co':['RoomCapacityPlan.h','RoomJobIndex.h'],'Worker':[]}[key]
        for name in required:
            expected=str(pathlib.Path(recipe['original_source']).parent/name)
            assert expected in dependencies,('private quote resolution',expected)
        new_deps[str(output)]=dependencies
        ar=R['archives'][key]
        for member in ar['retained_members']: pinned(member['path'],member['sha256'])
        run('archive-'+key,expand(ar['create_argv']),R['build'],30)
        run('ranlib-'+key,expand(ar['index_argv']),R['build'],30)
        private=expand([ar['private_archive']])[0]
        expected={ar['member_basename']:sha(output)}
        expected.update({pathlib.Path(x['path']).name:x['sha256'] for x in ar['retained_members']})
        actual=ar_members(private)
        assert actual==expected and list(actual)==ar['expected_member_names'],('archive payload/order',key)
        archive_proofs[private]={'sha256':sha(private),'members':actual}
    save()
    run('link-diagnostic',expand(R['link']['argv']),R['link']['cwd'],120)
    mapped={}
    for line in (out/'release/managed.map').read_text().splitlines():
        if not line.startswith('LOAD '): continue
        p=pathlib.Path(line[5:].strip())
        if not p.is_absolute(): p=pathlib.Path(R['link']['cwd'])/p
        p=p.resolve()
        if p.is_file(): mapped[str(p)]=sha(p)
    swaps={path:expand([new])[0] for path,new in R['link']['replaced_archives'].items()}
    expected_loads={swaps.get(path,path):(archive_proofs[swaps[path]]['sha256'] if path in swaps else digest)
                    for path,digest in B['map_LOAD_SHA'].items()}
    assert mapped==expected_loads,'Actual map closure differs from exact three archive replacement'
    assert mapped[R['link']['old_helper']]==R['link']['old_helper_sha256']
    elf=out/'release/managed-ack-entry'
    run('readelf-dynamic',['/usr/bin/readelf','-dW',str(elf)],R['build'],30)
    run('ldd',['/usr/bin/ldd',str(elf)],R['build'],30)
    dsos={}
    for line in (out/'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m=re.search(r'=>\s+(/\S+)',line) or re.match(r'\s*(/\S+)',line)
        if m:
            path=str(pathlib.Path(m.group(1)).resolve()); dsos[path]=sha(path)
    assert dsos==B['DSOs']
    run('inline-symbols',['/usr/bin/nm','-C',str(elf)],R['build'],30)
    symbols=(out/'inline-symbols.log').read_text().splitlines()
    sequence=[line for line in symbols if line.endswith(' ack_batch_diag::sequence')]
    assert len(sequence)==1 and sequence[0].split()[-2] in ('u','V','B','D'),sequence
    for deps in new_deps.values():
        for path,digest in deps.items(): pinned(path,digest)
    dependency_guard(); originals(); source()
    objects={path:digest for path,digest in B['objects'].items() if path not in changed}
    assert len(objects)==50
    objects.update(new_objects); assert len(objects)==53
    e.update(status='BUILT_DIAGNOSTIC_NOT_RUN',ELF=str(elf),ELF_sha256=sha(elf),
             objects=objects,new_dependencies=new_deps,inherited_dependencies=B['dependencies'],
             map_LOAD_SHA=mapped,DSOs=dsos,archive_member_proofs=archive_proofs,
             inline_sequence_symbol=sequence,original_inputs_unchanged=True,
             source_stable=True,flags='Actual original Release O3/NDEBUG/noSan',
             retained_helper_dependency_provenance=B['helper_dependency_provenance'])
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error))
    raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    if not e['parent_resources_stable'] and e['status']=='BUILT_DIAGNOSTIC_NOT_RUN':
        e['status']='FAILED_RESOURCE_IMBALANCE_PRESERVED'
    save()
assert e['status']=='BUILT_DIAGNOSTIC_NOT_RUN' and e['parent_resources_stable']
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha256':e['ELF_sha256'],
                  'actual_new_TUs':3,'retained_TUs':50,'complete_origin_TUs':53,'business_run':False}))
