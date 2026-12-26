from pathlib import Path
import os,re,json,hashlib,subprocess,shlex,signal,time,datetime
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
base=root/'.cache/day35-observability/co-running-index'
assert '--execute' in __import__('sys').argv,'Root must explicitly release CPU before --execute'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
manifest=json.loads((base/'source-manifest.json').read_text())
sources={str(root/p):digest for p,digest in manifest['files'].items()}
assert all(sha(Path(p))==digest for p,digest in sources.items())
candidate=base/'RoomJobIndexAllocationTest.candidate.cpp'
text=candidate.read_text()
if 'dataMapAllocationRollback' not in text:
    text=text.replace('#include <cstdlib>','#include <cstdlib>\n#include <cstdio>',1)
    at=text.index('int main()')
    text=text[:at]+'''namespace
{
void dataMapAllocationRollback()
{ failureRollsBackBothIndexes(Lane::Data,0); }
void dataIndexAllocationRollback()
{ failureRollsBackBothIndexes(Lane::Data,1); }
void controlMapAllocationRollback()
{ failureRollsBackBothIndexes(Lane::Control,0); }
void controlIndexAllocationRollback()
{ failureRollsBackBothIndexes(Lane::Control,1); }
}
int main()
{
    dataMapAllocationRollback();
    std::puts("PASS dataMapAllocationRollback");
    dataIndexAllocationRollback();
    std::puts("PASS dataIndexAllocationRollback");
    controlMapAllocationRollback();
    std::puts("PASS controlMapAllocationRollback");
    controlIndexAllocationRollback();
    std::puts("PASS controlIndexAllocationRollback");
    retryAllocationCannotReclaimAReleasedLoan();
    std::puts("PASS retryAllocationCannotReclaimAReleasedLoan");
}
'''
    formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
        '--assume-filename='+str(root/'tests/lobby'/candidate.name)],input=text,text=True,capture_output=True,check=True).stdout
    candidate.write_text(formatted)
out=base/('allocation-native-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
out.mkdir()
e={'status':'running','out':str(out),'source_header_before':sources,
'candidate_sha256':sha(candidate),'commands':[],'forced_cleanup':False,
'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1',
'scope':'actual private helper only; 4 nodeallocation faults+noalloc release/retrysequence; noGTest/product ELF override; not exact State.done callbackOOM'}
(out/'evidence.json').write_text(json.dumps(e,indent=2))
env=dict(os.environ,UBSAN_OPTIONS=e['UBSAN_OPTIONS'])
def run(label,args,cwd,budget):
    start=time.monotonic()
    with (out/(label+'.stdout')).open('w') as stdout,(out/(label+'.stderr')).open('w') as stderr:
        p=subprocess.Popen(args,cwd=cwd,env=env,stdout=stdout,stderr=stderr,start_new_session=True)
        record={'label':label,'argv':args,'cwd':str(cwd),'pid':p.pid}
        e['commands'].append(record)
        try: record['exit']=p.wait(timeout=budget)
        except subprocess.TimeoutExpired:
            e['forced_cleanup']=True
            os.killpg(p.pid,signal.SIGTERM)
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
            record['timeout']=True;record['exit']=p.returncode
        record['seconds']=time.monotonic()-start
        record['pid_gone']=not Path('/proc',str(p.pid)).exists()
    if record['exit']!=0 or e['forced_cleanup']: raise RuntimeError(label+' failed '+str(record))
    return (out/(label+'.stdout')).read_text()
try:
    dbpath=root/'build/compile_commands.json'
    db=json.loads(dbpath.read_text())
    records=[r for r in db if Path(r['file']).resolve()==(root/'tests/lobby/RoomCoordinatorTest.cpp')]
    assert len(records)==1
    record=records[0];argv=record.get('arguments') or shlex.split(record['command'])
    e['compiler_origin']={'compileDB_SHA':sha(dbpath),'entry':record}
    assert any('fsanitize=undefined' in a for a in argv)
    assert not any('fsanitize=address' in a or 'fsanitize=thread' in a for a in argv)
    flags=[];i=1
    while i<len(argv):
        a=argv[i]
        if a in ('-o','-c','-MF','-MT','-MQ'):i+=2;continue
        if a in ('-MD','-MMD','-MP'):i+=1;continue
        flags.append(a);i+=1
    obj=out/'candidate.o';dep=out/'candidate.o.d';elf=out/'allocation-check'
    command=[argv[0],*flags,'-I'+str(root/'services/lobby/src'),'-MD','-MF',str(dep),'-c',str(candidate),'-o',str(obj)]
    linkpath=root/'build/tests/lobby/CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt'
    link=shlex.split(linkpath.read_text());e['link_origin']={'path':str(linkpath),'SHA':sha(linkpath),'argv':link}
    keep=[];removed=[];i=1
    normal_artifacts={}
    linkcwd=linkpath.parent.parent.parent
    while i<len(link):
        a=link[i]
        if a=='-o':removed.extend(link[i:i+2]);i+=2;continue
        if not a.startswith('-'):
            p=Path(a);p=p if p.is_absolute() else linkcwd/p
            if p.is_file():normal_artifacts[str(p.resolve())]=sha(p)
            removed.append(a);i+=1;continue
        if a.startswith('-l') or '--wrap' in a or '--start-group' in a or '--end-group' in a:
            removed.append(a)
        else:keep.append(a)
        i+=1
    e['removed_link_inputs']=removed
    e['normal_artifacts_before']=normal_artifacts
    linkcommand=[link[0],*keep,str(obj),'-o',str(elf)]
    assert not any('gtest' in a.lower() or '.a'==Path(a).suffix or '--wrap' in a for a in linkcommand)
    run('compile',command,Path(record['directory']),30)
    e['object_sha256']=sha(obj)
    deplist=shlex.split(dep.read_text().replace('\\\n',' ').split(':',1)[1])
    paths=[Path(p) if Path(p).is_absolute() else Path(record['directory'])/p for p in deplist]
    header=(root/'services/lobby/src/RoomJobIndex.h').resolve()
    assert header in [p.resolve() for p in paths]
    assert candidate.resolve() in [p.resolve() for p in paths]
    e['d_SHA']=sha(dep);e['actual_dependencies_after_compile']={str(p.resolve()):sha(p) for p in paths}
    run('link',linkcommand,linkcwd,15);e['ELF_sha256']=sha(elf)
    ldd=run('ldd',['ldd',str(elf)],root,10)
    assert 'not found' not in ldd
    dsos={}
    for line in ldd.splitlines():
        if not line.strip() or 'linux-vdso' in line:continue
        match=re.search(r'(?:=>\s*)?(/[^\s]+)\s+\(',line)
        assert match,line
        p=Path(match.group(1)).resolve();dsos[str(p)]=sha(p)
    assert any('libubsan' in p for p in dsos)
    assert not any('libgtest' in p for p in dsos)
    e['DSO_before']=dsos
    stdout=run('run',[str(elf)],root,10)
    stderr=(out/'run.stderr').read_text()
    names=['dataMapAllocationRollback','dataIndexAllocationRollback','controlMapAllocationRollback',
        'controlIndexAllocationRollback','retryAllocationCannotReclaimAReleasedLoan']
    e['cases_run']=re.findall(r'^PASS (\w+)$',stdout,re.M)
    assert e['cases_run']==names
    assert not re.search(r'runtime error:|UndefinedBehaviorSanitizer|ubsan:',stdout+stderr,re.I)
    e['source_stable']=all(sha(Path(p))==digest for p,digest in sources.items())
    e['candidate_stable']=sha(candidate)==e['candidate_sha256']
    e['dependencies_stable']=all(sha(Path(p))==digest for p,digest in e['actual_dependencies_after_compile'].items())
    e['normal_artifacts_stable']=all(sha(Path(p))==digest for p,digest in normal_artifacts.items())
    e['ELF_object_stable']=sha(elf)==e['ELF_sha256'] and sha(obj)==e['object_sha256']
    e['DSO_stable']=all(sha(Path(p))==digest for p,digest in dsos.items())
    assert all(e[k] for k in ['source_stable','candidate_stable','dependencies_stable','normal_artifacts_stable','ELF_object_stable','DSO_stable'])
    assert all(c['pid_gone'] for c in e['commands']) and not e['forced_cleanup']
    e['status']='PASS';e['cases_passed']=5;e['no_UBSan_diagnostic']=True
except Exception as exc:
    e['status']='FAIL';e['error']=repr(exc)
finally:
    (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
print(json.dumps({k:v for k,v in e.items() if k in ['out','status','error','candidate_sha256','cases_run','cases_passed','forced_cleanup','no_UBSan_diagnostic','source_stable','normal_artifacts_stable','DSO_stable']},indent=2))
raise SystemExit(0 if e['status']=='PASS' else 1)
