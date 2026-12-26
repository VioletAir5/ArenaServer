#!/usr/bin/env python3
"""Focused ordinary metadata validation; no native work without --execute."""
from pathlib import Path
import argparse,datetime,hashlib,importlib.util,json,os,re,shlex,signal,subprocess,time,traceback
import xml.etree.ElementTree as ET
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-metadata-flat-index');CACHE=Path(__file__).resolve().parent
QOS=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-ingress-qos');CAN=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
REF=QOS/'.cache/ingress-qos/continuation-20261107-050053-623165-93213/evidence.json'
BASE='12ab146dc640efdaff6aac0bee1eb01e2ec8c42e'
FILES={'services/lobby/src/LobbyAuthority.cpp':'73b0b474cee54658fc0ae2da0dbea4bfb75ecf70d7f5c8268c3d7c8e1f8425fd','services/lobby/src/MetadataFirstIndex.h':'02b47ec619dbafafcd0ea5932079c47671e65c9aa2263795cfb65c2ce5060996','tests/lobby/LobbyAuthorityTest.cpp':'c9be50784741d7b1d3779fbec1d094b960b253497e23563ebacbc27cc80d822c'}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,x):Path(p).write_text(json.dumps(x,indent=2)+'\n')
def stamp():return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid())
def git(*a):return subprocess.check_output(['git',*a],cwd=ROOT,text=True).strip()
def identity(pid):
    try:
        z=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();return {'pid':int(pid),'starttoken':int(z[19]),'pgid':int(z[2])}
    except (OSError,ValueError,IndexError):return None
def group(pgid):return [n for q in Path('/proc').iterdir() if q.name.isdecimal() for n in [identity(q.name)] if n and n['pgid']==pgid]
def resources():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
def depmap(obj,cwd):
    dp=Path(str(obj)+'.d');raw=shlex.split(dp.read_text().replace('\\\n',' ').split(':',1)[1]);resolved=[str((Path(x) if Path(x).is_absolute() else Path(cwd)/x).resolve(strict=True)) for x in raw]
    return dp,raw,resolved
def cases(rel):return [a+'.'+b for a,b in re.findall(r'TEST(?:_F)?\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)',(ROOT/rel).read_text())]
def members(path):
    # Use the already-reviewed archive parser without importing products/tests.
    code=Path(QOS/'.cache/ingress-qos/continue.py').read_text();tree=__import__('ast').parse(code);node=next(x for x in tree.body if isinstance(x,__import__('ast').FunctionDef) and x.name=='members');namespace={'pathlib':__import__('pathlib'),'hashlib':hashlib};exec(compile(__import__('ast').Module(body=[node],type_ignores=[]),'reviewed_archive_reader','exec'),namespace);return namespace['members'](path)
def prepare():
    assert git('rev-parse','HEAD')==BASE and all(sha(ROOT/p)==h for p,h in FILES.items())
    ref=json.loads(REF.read_text());assert sha(REF)=='1295494988dfb9c30ce834488a333808f95712e7eeadc20373544f304711ba0e' and ref['union_unique']==169 and ref['all_children_gone']
    old=json.loads(Path(ref['plan']).read_text());earlier=json.loads(Path(old['continuation']['prior_evidence']).read_text());full=json.loads(Path(earlier['plan']).read_text());units={Path(x['object']).name:x for x in full['compiles']}
    objects={**ref['reused_objects'],**ref['objects']};reuse={p:h for p,h in objects.items() if Path(p).name not in ['LobbyAuthority.cpp.o','LobbyAuthorityTest.cpp.o','BaselineLobbyAuthority.cpp.o']};assert len(reuse)==6
    expected={**old['reused_dependency_pins'],**ref['dependency_hashes']};old_d={**old['reused_d_files'],**ref['raw_dependency_file_pins']};pins={str(REF):sha(REF),str(Path(ref['plan'])):sha(ref['plan'])};proof=[]
    for obj,h in reuse.items():
        assert sha(obj)==h;pins[obj]=h;unit=units[Path(obj).name];dp,raw,resolved=depmap(obj,unit['cwd']);assert sha(dp)==old_d[str(dp)];pins[str(dp)]=sha(dp);mapped=[]
        for original in sorted(set(resolved)):
            target=Path(original)
            for base in [QOS,CAN]:
                try:rel=target.relative_to(base)
                except ValueError:continue
                if rel.parts[0] not in ['build','build-release','.cache']:target=ROOT/rel
                break
            # Reuse trusted compiler/system headers; verify actual project and generated dependencies.
            if target.is_relative_to(ROOT) or original.startswith(str(CAN)+'/build/'):
                h=expected[original];assert sha(target)==h,(obj,original,str(target));pins[str(target)]=h;mapped.append({'raw_resolved':original,'current_source':str(target),'sha256':h})
        proof.append({'object':obj,'raw_depfile':str(dp),'raw_depfile_sha256':sha(dp),'compile_cwd':unit['cwd'],'raw_entries':len(raw),'canonical_unique_entries':len(set(resolved)),'project_dependency_map':mapped})
    pins[str(QOS/'.cache/ingress-qos/continue.py')]=sha(QOS/'.cache/ingress-qos/continue.py')
    for p,h in FILES.items():pins[str(ROOT/p)]=h
    for name in ['/usr/bin/g++-15','/usr/bin/ar','/usr/bin/ranlib','/usr/bin/ld']:
        pins[name]=sha(name)
    for rel in ['CMakeLists.txt','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']:pins[str(ROOT/rel)]=sha(ROOT/rel)
    inherited=dict(old['inherited']);prior_out=Path(ref['outdir'])
    for label in ['service','coordinator','archiver']:
        p=str(prior_out/('lib'+label+'.a'));inherited[p]=ref['archives'][p]
    for p,v in inherited.items():assert sha(p)==v['sha256'];pins[p]=v['sha256']
    out=CACHE/('normal-'+stamp());compiles=[]
    for name in ['LobbyAuthority.cpp.o','LobbyAuthorityTest.cpp.o']:
        unit=json.loads(json.dumps(units[name]));unit['argv']=[x.replace(str(QOS),str(ROOT)).replace('-I'+str(CAN)+'/services/','-I'+str(ROOT)+'/services/').replace('-I'+str(CAN)+'/domain/','-I'+str(ROOT)+'/domain/').replace('-I'+str(CAN)+'/shared/','-I'+str(ROOT)+'/shared/') for x in unit['argv']];assert '-g' in unit['argv'] and '-fsanitize=undefined' in unit['argv'] and not any('fsanitize=address' in x or 'fsanitize=thread' in x for x in unit['argv']);compiles.append(unit)
    obj_by_name={Path(p).name:p for p in reuse};links=[]
    for link in old['links']:
        if link['label']=='AHSourceBaseline':continue
        link=json.loads(json.dumps(link));argv=[]
        for x in link['argv']:
            name=Path(x).name
            if name=='LobbyAuthorityTest.cpp.o':x='{OUT}/LobbyAuthorityTest.cpp.o'
            elif name in obj_by_name:x=obj_by_name[name]
            elif name in ['libservice.a','libcoordinator.a','libarchiver.a']:x=str(prior_out/name)
            argv.append(x)
        link['argv']=argv;links.append(link)
    inv={'AH':cases('tests/lobby/LobbyAuthorityTest.cpp'),'Service':cases('tests/lobby/LobbyServiceTest.cpp'),'Co':cases('tests/lobby/RoomCoordinatorTest.cpp')};assert [len(inv[x]) for x in inv]==[97,32,42] and len(set(sum(inv.values(),[])))==171
    v={'status':'SOURCE_ONLY_PREPARED_NOT_RUN','root':str(ROOT),'base':BASE,'runner_sha256':sha(__file__),'sources':FILES,'pins':pins,'reference':str(REF),'reference_sha256':sha(REF),'reference_plan':ref['plan'],'out':str(out),'compiles':compiles,'room_ingress_object':obj_by_name['RoomIngress.cpp.o'],'links':links,'inventories':inv,'reuse_objects':reuse,'reuse_dep_proof':proof,'inherited':inherited,'scope':'2freshTU (AH/AHTest), 1newAH2memberAR, reuse6objects/3privateAR+19ordinaryAR closure;3links;current97+32+42=171uniqueordinary/no baseline. Debug inheritedUBSan only; no services/fault/benchmark. System headers retain prior accepted toolchain provenance instead of thousands of new system pins. Project deps canonicalized relativeactualcwd, including ../../ privateheaders.','timeouts':{'compile':240,'link':90,'suite':180,'global':900}}
    p=CACHE/('plan-'+stamp()+'.json');save(p,v);print(json.dumps({'plan':str(p),'sha256':sha(p),'runner_sha256':sha(__file__),'pins':len(pins),'reuse_objects':len(reuse),'inventories':{k:len(x) for k,x in inv.items()},'fresh_TUs':2,'new_AR':1,'links':3},indent=2))
def execute(path):
    plan=json.loads(path.read_text());assert sha(__file__)==plan['runner_sha256'] and git('rev-parse','HEAD')==BASE and all(sha(p)==h for p,h in plan['pins'].items());out=Path(plan['out']);out.mkdir();e={'status':'RUNNING','plan':str(path),'plan_sha256':sha(path),'runner_identity':identity(os.getpid()),'resource_before':resources(),'commands':[],'fresh_objects':{},'new_archives':{},'binaries':{},'tests':{}};deadline=time.monotonic()+plan['timeouts']['global']
    def render(x):return str(x).replace('{OUT}',str(out))
    def run(name,argv,cwd,timeout):
        row={'name':name,'argv':[render(x) for x in argv],'cwd':str(cwd),'log':str(out/(name+'.log')),'signals':[]};e['commands'].append(row);save(out/'evidence.json',e)
        with Path(row['log']).open('w') as log:
            p=subprocess.Popen(row['argv'],cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);row['identity']=identity(p.pid);save(out/'evidence.json',e);print(json.dumps({'phase':name,'identity':row['identity'],'out':str(out)}),flush=True)
            try:row['rc']=p.wait(timeout=max(.1,min(timeout,deadline-time.monotonic())))
            except subprocess.TimeoutExpired:
                row['timeout']=True
                for sig in [signal.SIGTERM,signal.SIGKILL]:
                    now=identity(p.pid)
                    if now and now==row['identity'] and os.getpgid(p.pid)==p.pid:os.killpg(p.pid,sig);row['signals'].append(int(sig))
                    try:row['rc']=p.wait(timeout=5);break
                    except subprocess.TimeoutExpired:continue
                raise
        row['remaining_group']=group(p.pid);save(out/'evidence.json',e);assert row['rc']==0 and not row['remaining_group'],name
    try:
        e['dependency_records']=[]
        for unit in plan['compiles']:
            name=Path(unit['source']).stem;run('compile-'+name,unit['argv'],unit['cwd'],plan['timeouts']['compile']);obj=Path(render(unit['object']));e['fresh_objects'][str(obj)]=sha(obj);dp,raw,resolved=depmap(obj,unit['cwd']);names=set(resolved)
            for rel in ['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/IngressQos.h','services/lobby/src/MetadataFirstIndex.h']:assert str((ROOT/rel).resolve()) in names,(name,rel)
            assert all(p==str((ROOT/'services/lobby/src/MetadataFirstIndex.h').resolve()) for p in names if p.endswith('/MetadataFirstIndex.h'))
            e['dependency_records'].append({'object':str(obj),'raw_depfile':str(dp),'raw_depfile_sha256':sha(dp),'compile_cwd':unit['cwd'],'raw_to_resolved':list(zip(raw,resolved)),'project_dependency_sha256':{p:sha(p) for p in names if p.startswith(str(ROOT)+'/')}})
        ar=out/'libauthority.a';run('archive-authority',['/usr/bin/ar','qc',str(ar),str(out/'LobbyAuthority.cpp.o'),plan['room_ingress_object']],out,15);run('index-authority',['/usr/bin/ranlib',str(ar)],out,15);ms=members(ar);assert [x['member'] for x in ms]==['LobbyAuthority.cpp.o','RoomIngress.cpp.o'];assert ms[0]['sha256']==e['fresh_objects'][str(out/'LobbyAuthority.cpp.o')] and ms[1]['sha256']==plan['reuse_objects'][plan['room_ingress_object']];e['new_archives'][str(ar)]={'sha256':sha(ar),'members':ms}
        for link in plan['links']:run('link-'+link['label'],link['argv'],link['cwd'],plan['timeouts']['link']);e['binaries'][render(link['binary'])]=sha(render(link['binary']))
        for link in plan['links']:
            label=link['label'];xml=out/(label+'.xml')
            try:run('run-'+label,[render(link['binary']),'--gtest_output=xml:'+str(xml)],out,plan['timeouts']['suite'])
            finally:
                if xml.exists():
                    tree=ET.parse(xml);cs=tree.findall('.//testcase');e['tests'][label]={'names':[x.attrib['classname']+'.'+x.attrib['name'] for x in cs],'failures':len(tree.findall('.//failure')),'errors':len(tree.findall('.//error')),'skipped':len(tree.findall('.//skipped')),'xml_sha256':sha(xml)}
            result=e['tests'][label];assert sorted(result['names'])==sorted(plan['inventories'][label]) and result['failures']==result['errors']==result['skipped']==0
        union=sum([x['names'] for x in e['tests'].values()],[]);assert len(union)==len(set(union))==171;e['unique_current_cases']=171;e['status']='ORDINARY_CURRENT171_PASS'
    except BaseException:e['status']='FAILED_PRESERVED';e['traceback']=traceback.format_exc()
    finally:
        e['source_stable']=all(sha(ROOT/p)==h for p,h in plan['sources'].items());e['pins_stable']=all(sha(p)==h for p,h in plan['pins'].items());e['artifact_hashes']={p:sha(p) for p in list(e['fresh_objects'])+list(e['new_archives'])+list(e['binaries'])};e['resource_after']=resources();e['resources_stable']=e['resource_before']==e['resource_after'];e['live_owned_groups']=[n for x in e['commands'] if x.get('identity') for n in group(x['identity']['pgid'])]
        if not(e['source_stable'] and e['pins_stable'] and e['resources_stable'] and not e['live_owned_groups']):e['status']='FAILED_PRESERVED'
        save(out/'evidence.json',e);print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'unique':e.get('unique_current_cases'),'source_stable':e['source_stable'],'resources_stable':e['resources_stable'],'all_owned_groups_gone':not e['live_owned_groups']},indent=2),flush=True)
    raise SystemExit(0 if e['status']=='ORDINARY_CURRENT171_PASS' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert a.prepare!=a.execute
    if a.prepare:prepare()
    else:assert a.plan;execute(a.plan.resolve())
