#!/usr/bin/env python3
"""Build one J64 configuration helper TU; never run the component."""
import argparse, hashlib, json, os, pathlib, re, shlex, signal, subprocess
HERE=pathlib.Path(__file__).resolve().parent
PLAN=HERE/'plan.json'
P=json.loads(PLAN.read_text())
T=json.loads((HERE/'retained-release.json').read_text())
def sha(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def guard():
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=P['root'],text=True).strip()==P['source_commit']
    assert not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=P['root'],text=True).strip()
    for group in (P['pins'],T['all_original_inputs'],T['complete_origin_dependencies']):
        for p,h in group.items(): assert sha(p)==h,('changed original/input',p)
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
ap.add_argument('--out')
ap.add_argument('--bind-source')
ap.add_argument('--run',action='store_true')
a=ap.parse_args()
if a.bind_source:
    assert not a.run and not a.out and P['source_commit'] is None
    assert a.bind_source == P['candidate_source_commit']
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=P['root'],text=True).strip()==a.bind_source
    assert not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=P['root'],text=True).strip()
    for group in (P['pins'],T['all_original_inputs'],T['complete_origin_dependencies']):
        for path,h in group.items(): assert sha(path)==h,('changed input',path)
    P['source_commit']=a.bind_source
    PLAN.write_text(json.dumps(P,indent=2)+'\n')
    print(json.dumps({'status':'SOURCE_BOUND_NOT_BUILT','plan_sha':sha(PLAN)}))
    raise SystemExit(0)
assert a.run and a.out,'Explicit build grant required' 
out=pathlib.Path(a.out).resolve()
assert out.is_relative_to(HERE) and not out.exists(),'New independent configuration output required'
guard();out.mkdir()
fd_before=len(list(pathlib.Path('/proc/self/fd').iterdir()))
threads_before=len(list(pathlib.Path('/proc/self/task').iterdir()))
e={'status':'CONFIGURATION_BUILD_STARTED_NOT_RUN','source_commit':P['source_commit'],'plan_sha':sha(PLAN),
   'commands':[],'forced':False,'business_run':False,'formal_slo':False,
   # Legacy supervisor field counts complete origin closure, not new compiles.
   'fresh_TU_count':53,'current_recompiled_TU_count':1,'retained_TU_count':52,'retained_compatible_TU_count':52,'complete_linked_TUs':53,
   'all_repo_objects_from_fresh_build':True,'prepared_files':P['prepared_files'],
   'base_evidence_sha':T['base_evidence_sha256'],'base_ELF_sha':T['base_ELF_sha256'],
   'fd_before':fd_before,'threads_before':threads_before}
def save(): (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
def expand(values):return [v.replace('<OUT>',str(out)) for v in values]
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
    save()
    run('compile-j64-helper',expand(P['compile']['argv']),P['compile']['cwd'],180)
    run('link-j64-helper',expand(P['link']['argv']),P['link']['cwd'],120)
    loads={}
    for line in (out/'managed.map').read_text().splitlines():
        if not line.startswith('LOAD '):continue
        p=pathlib.Path(line[5:].strip())
        if not p.is_absolute():p=pathlib.Path(P['link']['cwd'])/p
        p=p.resolve()
        if p.is_file():loads[str(p)]=sha(p)
    actual_ar={p:h for p,h in loads.items() if pathlib.Path(p).suffix=='.a'}
    assert actual_ar==T['archives'],'Actual retained archive map differs'
    assert str(out/'j64-helper.o') in loads
    assert P['original_helper_object'] not in loads,'Original helper shadow-loaded'
    run('readelf-dynamic',['/usr/bin/readelf','-dW',str(out/'managed-entry')],P['root'],30)
    run('ldd',['/usr/bin/ldd',str(out/'managed-entry')],P['root'],30)
    dsos={}
    for line in (out/'ldd.log').read_text().splitlines():
        assert 'not found' not in line
        m=re.search(r'=>\s+(/\S+)',line) or re.match(r'\s*(/\S+)',line)
        if m:
            p=pathlib.Path(m.group(1)).resolve();dsos[str(p)]=sha(p)
    assert dsos==P['expected_DSOs'],'Actual DSO closure differs'
    guard();assert sha(PLAN)==e['plan_sha']
    e.update(status='BUILT_NOT_RUN',ELF=str(out/'managed-entry'),
             ELF_sha=sha(out/'managed-entry'),source_stable=True,original_inputs_unchanged=True,
             objects={**T['retained_objects'],str(out/'j64-helper.o'):sha(out/'j64-helper.o')},
             map_LOAD_SHA=loads,DSOs=dsos,dependencies=T['complete_origin_dependencies'],
             dependency_provenance=P['dependency_provenance'],
             complete_closure_origin='52 compatible actual V18 freshly-built origin objects plus 1 current J64 helper; not 53 new compiles')
except Exception as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=str(error))
    raise
finally:
    e.update(fd_after=len(list(pathlib.Path('/proc/self/fd').iterdir())),
             threads_after=len(list(pathlib.Path('/proc/self/task').iterdir())))
    e['parent_resources_stable']=e['fd_after']==fd_before and e['threads_after']==threads_before
    save()
print(json.dumps({'status':e['status'],'ELF':e['ELF'],'ELF_sha':e['ELF_sha'],
                  'new_TUs':1,'retained_TUs':52}))
