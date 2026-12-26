#!/usr/bin/env python3
"""Private Debug B64 timeline builder. Never runs a test or edits original artifacts."""
import argparse,datetime,hashlib,json,os,pathlib,re,shlex,shutil,signal,subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
O=json.loads(pathlib.Path(P['origins']['path']).read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def save_json(p,value): p.write_text(json.dumps(value,indent=2)+'\n')
def git(*args): return subprocess.check_output(['git',*args],cwd=O['mirror'],text=True).strip()
def inputs():
    assert sha(P['origins']['path'])==P['origins']['sha256']
    assert sha(__file__)==P['builder_sha256']
    assert P['private_source_pins'] and all(P['private_source_pins'].values()),'Private sources not frozen/bound'
    assert P['source_review_pins'],'Independent source reviews not bound'
    for path,h in {**P['private_source_pins'],**P['source_review_pins']}.items(): assert sha(path)==h,('input drift',path)
def strip_debug(path):
    output=[];block=None
    for line in pathlib.Path(path).read_bytes().splitlines(keepends=True):
        start=re.match(rb'\s*// \[DEBUG-D35-B64\] BEGIN(?: (.*?))?\s*$',line)
        end=re.match(rb'\s*// \[DEBUG-D35-B64\] END(?: (.*?))?\s*$',line)
        if start: assert block is None; block=start.group(1) or b''
        elif end: assert block==(end.group(1) or b''); block=None
        elif block is None: output.append(line)
    assert block is None,'Unclosed private marker'
    result=b''.join(output)
    if pathlib.Path(path).name=='RoomCoordinatorTest.cpp':
        before=b'                [self](auto error, auto) { \nself->close(); }\n'
        after=b'                [self](auto, auto) { self->close(); }\n'
        assert result.count(before)==1, 'Documented callback inverse changed'
        result=result.replace(before,after)
    return result
def source():
    inputs()
    assert git('rev-parse','HEAD')==O['base_commit']
    changed=set(git('diff','HEAD','--name-only').splitlines())
    assert changed==set(O['uncommitted_expected_paths']),('Unexpected WIP scope',changed)
    for path,h in O['baseline_source_pins'].items(): assert sha(pathlib.Path(O['mirror'])/path)==h,('baseline source drift',path)
    assert sha(O['baseline_failure']['path'])==O['baseline_failure']['sha256']
    for name,row in O['compiles'].items():
        assert strip_debug(HERE/name)==pathlib.Path(row['source']).read_bytes(),('Non-instrumentation delta',name)
def deps(path):
    content=pathlib.Path(path).read_text().replace(chr(92)+chr(10),' ')
    result=[]
    for word in shlex.split(content.split(':',1)[1]):
        p=pathlib.Path(word)
        if not p.is_absolute():p=pathlib.Path(O['build'])/p
        p=p.resolve();assert p.is_file(),('missing dependency',str(p))
        result.append(str(p))
    return list(dict.fromkeys(result))
def ar_members(path):
    data=pathlib.Path(path).read_bytes();assert data.startswith(b'!<arch>\n')
    pos=8;names=b'';result={}
    while pos<len(data):
        h=data[pos:pos+60];assert len(h)==60 and h[58:60]==bytes((96,10))
        size=int(h[48:58]);name=h[:16].decode().strip();payload=data[pos+60:pos+60+size]
        assert len(payload)==size;pos+=60+size+(size%2)
        if name=='//':names=payload;continue
        if name in ('/','/SYM64/'):continue
        if name.startswith('#1/'):
            count=int(name[3:]);name=payload[:count].decode().rstrip('\0');payload=payload[count:]
        elif name.startswith('/') and name[1:].isdigit():
            offset=int(name[1:]);end=names.find(b'/\n',offset);assert end>=0;name=names[offset:end].decode()
        else:name=name.rstrip('/')
        assert name not in result;result[name]=hashlib.sha256(payload).hexdigest()
    assert pos==len(data);return result
def protected_check():
    assert P['prepared_protected_inputs']
    for path,h in P['prepared_protected_inputs'].items():assert sha(path)==h,('Protected input drift',path)
    source()
def identity(pid):
    f=(pathlib.Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'starttoken':int(f[19])}
def same(old):
    try:return identity(old['pid'])==old
    except (FileNotFoundError,ProcessLookupError):return False
def group(pid):
    found=[]
    for p in pathlib.Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            if int((p/'stat').read_text().rsplit(')',1)[1].split()[2])==pid:found.append(int(p.name))
        except (FileNotFoundError,ProcessLookupError,PermissionError):pass
    return found
ap=argparse.ArgumentParser()
mode=ap.add_mutually_exclusive_group(required=True)
mode.add_argument('--prepare',action='store_true')
mode.add_argument('--build',action='store_true')
ap.add_argument('--out',type=pathlib.Path)
a=ap.parse_args()
if a.prepare:
    assert P['grants']['prepare'] and not a.out and P['prepared_protected_inputs'] is None,'Separate Root metadata grant required'
    source()
    all_deps=set()
    for path in O['old_dependency_files']:all_deps.update(deps(path))
    paths=set(O['metadata_files']+O['old_dependency_files']+O['original_objects']+list(O['archive_recipes'])+O['explicit_linked_shared_files'])
    paths.update(all_deps);paths.add(O['link']['original_ELF'])
    paths.add(O['baseline_failure']['path']);paths.update(P['private_source_pins']);paths.update(P['source_review_pins'])
    paths.add(str(HERE/'debug-origins.json'));paths.add(str(HERE/'build.py'))
    paths.add(O['compiles']['RoomCoordinator.cpp']['original_argv'][0])
    paths.update(['/usr/bin/ar','/usr/bin/ranlib'])
    before={path:sha(path) for path in sorted(paths)}
    for archive,row in O['archive_recipes'].items():
        expected=dict(zip(row['member_names'],(sha(p) for p in row['objects'])))
        actual=ar_members(archive)
        assert actual==expected and list(actual)==list(expected),('Original archive/object mismatch',archive)
    for path,h in before.items():assert sha(path)==h,('Input changed during metadata preparation',path)
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    shutil.copy2(PLAN,HERE/('plan.before-prepare-'+stamp+'.json'))
    P.update(prepared_protected_inputs=before,prepared_dependency_allowlist=sorted(all_deps),
             prepared_compile_dependency_allowlists={name:deps(row['original_dependency_file']) for name,row in O['compiles'].items()},prepared_at=stamp,
             state='HASH_PREPARED_PRIVATE_DIAGNOSTIC_NOT_BUILT_NOT_RUN')
    save_json(PLAN,P);print(json.dumps({'state':P['state'],'plan_sha256':sha(PLAN),'protected_count':len(before)}))
    raise SystemExit(0)
assert P['grants']['build'] and a.out and P['prepared_at'],'Separate Root build grant required'
protected_check()
out=a.out.resolve();assert out.is_relative_to(HERE) and not out.exists()
out.mkdir()
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()));tid_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'BUILD_STARTED_DIAGNOSTIC_NOT_SLO','diagnostic_not_SLO':True,'formal_slo':False,'business_run':False,
   'origin_commit':O['base_commit'],'source_description':P['source_description'],'baseline_failure':O['baseline_failure'],
   'plan_sha256':sha(PLAN),'source_pins':P['private_source_pins'],'commands':[],'forced':False,
   'actual_current_compile_executions':0,'complete_linked_TUs':O['planned_linked_TUs'],'retained_linked_TUs':O['planned_retained_linked_TUs'],
   'all_fresh':False,'fd_before':fd_before,'threads_before':tid_before}
def save():save_json(out/'evidence.json',e)
def run(label,argv,cwd,seconds=120):
    row={'label':label,'argv':argv,'cwd':cwd,'signals':[]};e['commands'].append(row)
    with (out/(label+'.log')).open('wb') as log:
        child=subprocess.Popen(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:owned=identity(child.pid)
        except (FileNotFoundError,ProcessLookupError):owned={'pid':child.pid,'starttoken':None}
        row['identity']=owned;save()
        try:rc=child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            row['timeout']=True;e['forced']=True
            for sig in [signal.SIGTERM,signal.SIGKILL]:
                try:
                    if same(owned) and os.getpgid(child.pid)==child.pid:
                        os.killpg(child.pid,sig);row['signals'].append({'signal':sig.name,'identity':owned})
                except ProcessLookupError:pass
                try:rc=child.wait(timeout=5);break
                except subprocess.TimeoutExpired:rc=None
            if rc is None:row['cleanup_residual_requires_root_handling']=True
        row.update(rc=rc,pid_gone=not same(owned),remaining_group=group(child.pid))
    save()
    assert rc==0 and not row.get('timeout') and row['pid_gone'] and not row['remaining_group'],row
def expand(argv):return [v.replace('<OUT>',str(out)) for v in argv]
try:
    save()
    stage=out/'derived-sources'/'leaf'
    stage.mkdir(parents=True)
    assert not (out/'services').exists(), 'Quoted relative include could shadow original Test headers'
    staged={}
    for path,h in P['private_source_pins'].items():
        target=stage/pathlib.Path(path).name
        shutil.copyfile(path,target)
        assert sha(target)==h, ('Staged source differs',str(target))
        staged[str(target)]=h
    assert len(staged)==3
    e['staged_source_pins']=staged
    actual_dependencies={}
    for name,row in O['compiles'].items():
        allow=set(P['prepared_compile_dependency_allowlists'][name])|set(staged)
        run('compile-'+name,expand(row['private_argv']),row['cwd'],180)
        e['actual_current_compile_executions']+=1
        dep=out/(name+'.d');found=deps(dep)
        assert str(stage/'Timeline.h') in found and str(stage/name) in found
        assert set(found)<=allow,('New uncovered dependency',sorted(set(found)-allow))
        original_user_headers={p for p in P['prepared_compile_dependency_allowlists'][name] if p.startswith(O['mirror']+'/') and p!=row['source']}
        assert original_user_headers<=set(found), ('Original user dependency missing', sorted(original_user_headers-set(found)))
        actual_dependencies[str(dep)]={'sha256':sha(dep),'files':{p:sha(p) for p in found}}
        protected_check()
    private_ar=out/'libarena_lobby_room_coordinator.private.a'
    run('private-ar',['/usr/bin/ar','qc',str(private_ar),str(out/'RoomCoordinator.cpp.o')],str(out))
    run('private-ranlib',['/usr/bin/ranlib',str(private_ar)],str(out))
    members=ar_members(private_ar);assert members=={'RoomCoordinator.cpp.o':sha(out/'RoomCoordinator.cpp.o')}
    e['private_archive_member_proof']={'path':str(private_ar),'sha256':sha(private_ar),'members':members}
    run('link-private-test',expand(O['link']['private_argv']),O['link']['cwd'],180)
    loads={}
    for line in (out/'private.map').read_text().splitlines():
        if not line.startswith('LOAD '):continue
        p=pathlib.Path(line[5:].strip())
        if not p.is_absolute():p=pathlib.Path(O['link']['cwd'])/p
        p=p.resolve()
        if p.is_file():loads[str(p)]=sha(p)
    assert set(p for p in loads if p.endswith('.a'))==(set(O['archive_recipes'])-{O['co_archive']})|{str(private_ar)}
    assert str(out/'RoomCoordinatorTest.cpp.o') in loads
    assert O['compiles']['RoomCoordinatorTest.cpp']['original_object'] not in loads
    for dep,record in actual_dependencies.items():
        assert sha(dep)==record['sha256']
        for path,h in record['files'].items():assert sha(path)==h
    for path,h in staged.items():assert sha(path)==h, ('Staged source drift',path)
    protected_check();assert sha(PLAN)==e['plan_sha256']
    e.update(status='BUILT_DIAGNOSTIC_NOT_RUN',ELF=str(out/'arena_b64_timeline_tests'),ELF_sha256=sha(out/'arena_b64_timeline_tests'),
             actual_dependencies=actual_dependencies,map_LOAD_SHA=loads,protected_inputs_stable=True,
             source_stable=True,original_outputs_unchanged=True,actual_current_compile_executions=2)
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error));raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==tid_before
    save()
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha256':e['ELF_sha256'],'actual_current_compile_executions':e['actual_current_compile_executions'],'retained':e['retained_linked_TUs']}))
