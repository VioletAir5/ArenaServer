#!/usr/bin/env python3
"""Single authorized old/new version.h effect check; no object or plan writes."""
from pathlib import Path
import argparse, hashlib, json, os, re, selectors, shlex, signal, subprocess, time, traceback
HERE=Path(__file__).resolve().parent
PLAN=HERE/'header-preprocess-plan.json'
VERSION='/usr/include/linux/version.h'
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(65536),b''):h.update(b)
    return h.hexdigest()
def identity(pid):
    try:
        f=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':pid,'birth':int(f[19]),'pgid':int(f[2])}
    except (OSError,ValueError,IndexError):return None
def group(pgid):
    return [x for p in Path('/proc').iterdir() if p.name.isdecimal() for x in [identity(p.name)] if x and x['pgid']==pgid]
def resources():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'tid':len(list(Path('/proc/self/task').iterdir()))}
def md(path,cwd):
    assert Path(path).stat().st_size<=4*1024*1024,'MD bound'
    text=Path(path).read_text().replace('\\\n',' ')
    return {str((Path(cwd)/v).resolve()) for v in shlex.split(text.partition(':')[2])}
def recipe(row,shadow,dep):
    src=row['source'];a=row['argv'];assert a.count('-c')==1 and a[a.index('-c')+1]==src and a.count('-o')==1
    out=[a[0],'-I'+str(shadow)];i=1
    while i<len(a):
        v=a[i]
        if v in ('-o','-MF','-MT','-MQ'):i+=2;continue
        if v in ('-c','-MD','-MMD'):i+=1;continue
        assert v not in ('-E','-P','-M','-MM') and not v.startswith(('-MF','-MT','-MQ')),('ambiguous recipe',v)
        out.append(v);i+=1
    return out+['-E','-MD','-MF',str(dep),'-MT','header-effect-check']
def execute(row,mode,root,dep,record,evidence,out):
    argv=recipe(row,root,dep);prefix=out/(str(record['index'])+'-'+mode);raw=hashlib.sha256();canonical=hashlib.sha256();pending=b'';size=errsize=replacements=0
    entry={'mode':mode,'argv':argv,'cwd':row['cwd'],'signals':[]};record['commands'].append(entry)
    def line(data):
        nonlocal replacements
        m=re.fullmatch(rb'(#[ \t]+[0-9]+[ \t]+")([^"\n]+)("(?:[ \t]+[0-9]+)*[ \t]*\r?\n?)',data)
        if m and m[2]==os.fsencode(root/'linux/version.h'):
            data=m[1]+os.fsencode(VERSION)+m[3];replacements+=1
        canonical.update(data)
    before=time.monotonic();child=subprocess.Popen(argv,cwd=row['cwd'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    own=identity(child.pid);entry['identity']=own;assert own and own['pgid']==child.pid
    sel=selectors.DefaultSelector();sel.register(child.stdout,selectors.EVENT_READ,'out');sel.register(child.stderr,selectors.EVENT_READ,'err')
    try:
        with prefix.with_suffix('.stderr').open('wb') as errors:
            while sel.get_map():
                assert time.monotonic()-before<45,'preprocessing timeout45s'
                for key,_ in sel.select(.1):
                    data=os.read(key.fileobj.fileno(),65536)
                    if not data:sel.unregister(key.fileobj);continue
                    if key.data=='err':
                        errsize+=len(data);assert errsize<=2*1024*1024,'stderr bound';errors.write(data);continue
                    size+=len(data);assert size<=256*1024*1024,'preprocessing output bound';raw.update(data);pending+=data
                    while b'\n' in pending:
                        value,_,pending=pending.partition(b'\n');assert len(value)<=1024*1024,'line bound';line(value+b'\n')
                    assert len(pending)<=1024*1024,'line bound'
            if pending:line(pending)
        entry['rc']=child.wait(timeout=max(.1,45-(time.monotonic()-before)));assert entry['rc']==0,'compiler preprocessing failed'
    finally:
        if child.poll() is None and identity(child.pid)==own:
            for sig in (signal.SIGTERM,signal.SIGKILL):
                if identity(child.pid)==own:
                    try:os.killpg(child.pid,sig);entry['signals'].append(int(sig))
                    except ProcessLookupError:pass
                try:child.wait(timeout=3);break
                except subprocess.TimeoutExpired:pass
        child.wait();sel.close();child.stdout.close();child.stderr.close();entry.update(rc=child.returncode,residue=group(child.pid),stdout_bytes=size,stderr_bytes=errsize,raw_sha256=raw.hexdigest(),canonical_sha256=canonical.hexdigest(),normalized_linemarkers=replacements,elapsed_s=time.monotonic()-before)
        (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
    assert not entry['signals'] and not entry['residue'] and replacements>0,'incomplete shadow coverage/closure'
    return entry

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--execute',action='store_true');ap.add_argument('--out',required=True,type=Path);a=ap.parse_args();p=json.loads(PLAN.read_text());assert a.execute and p['state']=='ROOT_REVIEWED_SINGLE_HEADER_EFFECT_CHECK' and p['approved_execution'] is True
    assert sha(__file__)==p['script_sha256'];out=a.out.resolve();assert str(out)==p['approved_output_dir'] and out.parent==HERE and not out.exists() and re.fullmatch(r'[A-Za-z0-9_.-]+',out.name)
    root=Path(p['root']);assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==p['source_commit'] and not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=root,text=True).strip()
    for name in ('CPATH','CPLUS_INCLUDE_PATH','C_INCLUDE_PATH','GCC_EXEC_PREFIX','DEPENDENCIES_OUTPUT','SUNPRO_DEPENDENCIES','SOURCE_DATE_EPOCH','LD_PRELOAD','LD_AUDIT'):assert not os.environ.get(name),'unsealed ambient environment '+name
    pins=p['input_pins'];assert all(sha(q)==h for q,h in pins.items());assert sha(VERSION)==p['current_header_sha256'] and sha(p['old_header'])==p['old_header_sha256']
    oldstat={q:[Path(q).stat().st_ino,Path(q).stat().st_size,Path(q).stat().st_mtime_ns] for q in p['protected_inputs']};out.mkdir();shadow={}
    for mode,source in [('old',p['old_header']),('new',VERSION)]:
        folder=out/(mode+'-shadow');f=folder/'linux/version.h';f.parent.mkdir(parents=True);f.write_bytes(Path(source).read_bytes());shadow[mode]=folder
    known={**p['protected_inputs'],**p['known_dependency_hashes']};e={'status':'RUNNING','scope':'Exact observed version.h effect under current fixed environment; not historical filesystem proof','resource_before':resources(),'rows':[],'plan_sha256':sha(PLAN),'requires_rebuild':True}
    try:
        for i,row in enumerate(p['rows']):
            assert sha(row['source'])==row['source_sha256'] and sha(row['old_MD'])==row['old_MD_sha256'];baseline=md(row['old_MD'],row['cwd']);assert row['source'] in baseline
            for q in baseline-{VERSION}:assert q in known and sha(q)==known[q],('unsealed baseline dependency',q)
            r={'index':i,'source':row['source'],'object':row['object'],'commands':[]};e['rows'].append(r);actual=[]
            for mode in ('old','new'):
                assert sha(VERSION)==p['current_header_sha256'] and sha(p['old_header'])==p['old_header_sha256'];dep=out/(str(i)+'-'+mode+'.d');item=execute(row,mode,shadow[mode],dep,r,e,out);deps=md(dep,row['cwd']);own=str(shadow[mode]/'linux/version.h');other=str(shadow['new' if mode=='old' else 'old']/'linux/version.h')
                assert own in deps and VERSION not in deps and other not in deps,'shadow bypass/mixed version header';normal=(deps-{own})|{VERSION};assert (normal==baseline if row['old_MD_includes_system'] else baseline<=normal),'dependency-set drift'
                for q in deps-{own}:assert q in known and sha(q)==known[q],('unknown/new dependency',q)
                assert sha(own)==p['old_header_sha256' if mode=='old' else 'current_header_sha256'];item.update(MD_sha256=sha(dep),normalized_dependencies=sorted(normal));actual.append((item['canonical_sha256'],normal))
            assert actual[0]==actual[1],'preprocessed text or dependency set differs';r['exact_header_effect_equal']=True;print(json.dumps({'row':i+1,'total':len(p['rows']),'source':row['source'],'equal':True}),flush=True)
        e['status']='OBSERVED_HEADER_EFFECT_EQUIVALENT_REQUIRES_ROOT_REVIEW';e['requires_rebuild']=False
    except BaseException as error:
        e.update(status='REQUIRES_AFFECTED_REBUILD_PROOF_FAILED',error=repr(error),traceback=traceback.format_exc());raise
    finally:
        e['resource_after']=resources();e['resources_balanced']=e['resource_before']==e['resource_after'];e['input_pins_stable']=all(sha(q)==h for q,h in pins.items());e['protected_metadata_stable']=all([Path(q).stat().st_ino,Path(q).stat().st_size,Path(q).stat().st_mtime_ns]==v for q,v in oldstat.items());e['plan_stable']=sha(PLAN)==e['plan_sha256'];e['all_children_closed']=all(not c['signals'] and not c['residue'] for r in e['rows'] for c in r['commands'])
        if not all(e[k] for k in ('resources_balanced','input_pins_stable','protected_metadata_stable','plan_stable','all_children_closed')):e.update(status='REQUIRES_AFFECTED_REBUILD_FINAL_GUARD_FAILED',requires_rebuild=True)
        (out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n');print(json.dumps({'status':e['status'],'out':str(out),'requires_rebuild':e['requires_rebuild']}),flush=True)
    return 1 if e['requires_rebuild'] else 0
if __name__=='__main__':raise SystemExit(main())
