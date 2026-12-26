#!/usr/bin/env python3
"""Rebuild all affected current-header origins and helper; preserve old archives readonly.
No CMake, archive writer, old object writer or workload is invoked; helper content stays exact.
"""
import argparse,hashlib,json,os,re,shlex,shutil,signal,subprocess,time,traceback
from pathlib import Path
HERE=Path(__file__).resolve().parent
PLAN=HERE/'build-plan.json'
P=json.loads(PLAN.read_text())
ROOT=Path(P['root'])
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda:source.read(1048576),b''):h.update(block)
    return h.hexdigest()
def save(path,value):path.write_text(json.dumps(value,indent=2)+'\n')
def git(*argv):return subprocess.check_output(['git',*argv],cwd=ROOT,text=True).strip()
def identity(pid):
    try:
        f=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':pid,'starttoken':int(f[19]),'pgid':int(f[2])}
    except FileNotFoundError:return None
def group_members(pgid):
    result=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdecimal():continue
        try:
            f=(p/'stat').read_text().rsplit(')',1)[1].split()
            if int(f[2])==pgid:result.append({'pid':int(p.name),'starttoken':int(f[19]),'pgid':pgid})
        except FileNotFoundError:pass
        except (OSError,ValueError,IndexError) as error:
            result.append({'pid':int(p.name),'expected_owned_pgid':pgid,'incomplete':True,'gap':type(error).__name__})
    return result
def resources():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
def archive_members(path):
    data=Path(path).read_bytes();assert data[:8]==b'!<arch>\n','Only ordinary ar archives supported'
    at=8;longnames=b'';members={};order=[]
    while at<len(data):
        header=data[at:at+60];assert len(header)==60 and header[58:60]==b'`\n'
        size=int(header[48:58]);raw=data[at+60:at+60+size];assert len(raw)==size
        name=header[:16].decode().strip();body=raw
        if name=='//':longnames=raw
        elif name in ('/','/SYM64/'):pass
        else:
            if name.startswith('#1/'):
                length=int(name[3:]);name=raw[:length].decode();body=raw[length:]
            elif name.startswith('/'):
                offset=int(name[1:]);end=longnames.find(b'/\n',offset);assert end>=offset
                name=longnames[offset:end].decode()
            else:name=name.rstrip('/')
            assert name and name not in members,('Duplicate ar member',path,name)
            members[name]=hashlib.sha256(body).hexdigest();order.append(name)
        at+=60+size+(size%2)
    assert at==len(data)
    return {'members':members,'order':order}
def source_and_pins():
    assert P['state']=='ROOT_BOUND_CURRENT_HEADER_AFFECTED_REBUILD_AFTER_NORMAL193','Root must bind passed ordinary193 validation and the committed current production source first'
    assert P['source_commit'] and P['normal_commit_binding'] and P['normal_commit_binding']['commit']==P['source_commit']
    assert P['normal_commit_binding']['ordinary_unique_current']==193
    assert sha(__file__)==P['builder_sha256']
    assert git('rev-parse','HEAD')==P['source_commit'] and not git('status','--porcelain','--untracked-files=no')
    assert sha(P['baseline_evidence'])==P['baseline_evidence_sha256']
    assert sha(P['original_helper_source'])==P['original_helper_source_sha256']
    assert len(P['units'])==P['expected_counts']['fresh_total']
    assert {item['old_object'] for item in P['units'].values()}==set(P['dependency_rebuild_delta']['affected_object_set'])|{P['baseline_helper']}
    for item in P['units'].values():
        assert item['production_source_sha256'] and sha(item['production_source'])==item['production_source_sha256']
        assert item['production_source']==item['original']['source']
        assert '-O3' in item['argv'] and '-DNDEBUG' in item['argv'] and '-std=gnu++23' in item['argv']
        assert not any('fsanitize' in arg for arg in item['argv'])
    for path,wanted in P['protected_inputs'].items():assert sha(path)==wanted,('Protected baseline/input drift',path)
    for ref in ('normal_evidence','normal_audit'):assert sha(P[ref]['path'])==P[ref]['sha256']
def dep_paths(path,cwd):
    text=Path(path).read_text().replace('\\\n',' ')
    return sorted({str((Path(cwd)/p).resolve()) for p in shlex.split(text.partition(':')[2])})
def extraction_set(text,cwd):
    prefix=text.split('Discarded input sections',1)[0]
    rows=re.findall(r'(?m)^([^\s]+\.a)\(([^()\n]+)\)',prefix)
    return {(str((Path(cwd)/archive).resolve()),member) for archive,member in rows}
def object_for_member(archive,member):
    path=Path(archive);target=path.name[3:-2];prefix=str(path.parent/'CMakeFiles'/(target+'.dir'))+'/'
    found=[p for p in P['qualified_baseline_objects'] if p.startswith(prefix) and Path(p).name==member]
    assert len(found)==1,('Ambiguous archive member origin',archive,member,found)
    return found[0]
def member_proof():
    needed={archive for archive,_ in P['baseline_project_member_set']};proof={}
    for archive in needed:
        parsed=archive_members(archive);assert sha(archive)==P['archives'][archive]
        checked={}
        for a,member in P['baseline_project_member_set']:
            if a!=archive:continue
            origin=object_for_member(a,member);wanted=P['qualified_baseline_objects'][origin]
            assert parsed['members'].get(member)==wanted,('Member payload does not match sealed origin',a,member)
            checked[member]={'object':origin,'sha256':wanted}
        proof[archive]={'sha256':P['archives'][archive],'order':parsed['order'],'selected_baseline_members':checked}
    return proof
ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--run',action='store_true');ap.add_argument('--out',type=Path);args=ap.parse_args()
assert args.prepare!=args.run,'Choose --prepare or a separately Root-authorized --run'
source_and_pins()
if args.prepare:
    assert args.out is None
    member_proof()
    print(json.dumps({'status':'CURRENT_PRODUCTION_METADATA_READY_NOT_BUILT_NOT_RUN','current_compile_forecast':len(P['units']),'retained_qualified_available':P['expected_counts']['retained_available'],'qualified_available_origins':53,'actual_project_link_origins_expected':36,'old_members_forbidden':P['forbidden_selected_members'],'readonly_ARs':23}))
    raise SystemExit(0)
assert args.out is not None
out=args.out.resolve();assert out.parent==HERE and not out.exists(),'Use a unique output directory directly under this cache'
out.mkdir();stage=out/'archived-sources';stage.mkdir(parents=True)
e={'status':'CURRENT_PRODUCTION_BUILD_STARTED','source_commit':P['source_commit'],'plan_sha256':sha(PLAN),'diagnostic_only':False,'formal_SLO':False,'forced':False,'ordinary_test_evidence':False,'business_run':False,'actual_current_compile_executions':0,'commands':[],'resource_before':resources(),'source_and_baseline_stable':False,'available_origins':None,'actual_project_link_origins':None}
def checkpoint():save(out/'evidence.json',e)
def expand(argv):return [arg.replace('<OUT>',str(out)) for arg in argv]
def run(label,argv,cwd,timeout):
    row={'label':label,'argv':argv,'cwd':str(cwd),'signals':[],'log':str(out/(label+'.log'))};e['commands'].append(row);checkpoint()
    with Path(row['log']).open('wb') as log:
        process=subprocess.Popen(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        if label.startswith('compile-current-'):e['actual_current_compile_executions']+=1
        owned=identity(process.pid);assert owned and owned['pgid']==process.pid
        row['identity']=owned;checkpoint()
        try:row['rc']=process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            row['timed_out']=True
            for sig in (signal.SIGTERM,signal.SIGKILL):
                if identity(process.pid)==owned:
                    try:
                        if os.getpgid(process.pid)==process.pid:
                            os.killpg(process.pid,sig);row['signals'].append(int(sig))
                    except ProcessLookupError:
                        row.setdefault('signal_natural_exit_races',[]).append(int(sig))
                try:row['rc']=process.wait(timeout=3);break
                except subprocess.TimeoutExpired:pass
    row['group_remaining']=group_members(process.pid);row['log_sha256']=sha(row['log']);checkpoint()
    assert row.get('rc')==0 and not row.get('timed_out') and not row['signals'] and not row['group_remaining'],label
try:
    e['baseline_member_proof']=member_proof();newobjects={};newrows=[];e['MMD_proofs']={}
    for label,item in P['units'].items():
        src=Path(item['production_source']);archived=stage/(label+'-'+src.name)
        shutil.copy2(src,archived);assert sha(archived)==item['production_source_sha256']
        obj=out/('rebuilt-'+label+'.o');dep=out/('rebuilt-'+label+'.d')
        run('compile-current-'+label,expand(item['argv']),item['cwd'],300)
        deps=dep_paths(dep,item['cwd']);assert str(src) in deps and item['required_public_header'] in deps
        assert P['dependency_rebuild_delta']['observed_header'] in deps,'Affected rebuild must prove the changed header in full MD'
        for path in deps:
            if path==str(src):assert sha(path)==item['production_source_sha256']
            else:assert P['known_dependency_hashes'].get(path)==sha(path),('Actual MMD outside sealed headers',label,path)
        e['MMD_proofs'][label]={'file':str(dep),'file_sha256':sha(dep),'actual_dependencies':deps,'archived_source_sha256':sha(archived),'production_source':str(src),'production_source_sha256':item['production_source_sha256']}
        newobjects[str(obj)]=sha(obj);newrows.append({'source':str(src),'object':str(obj),'argv':expand(item['argv']),'cwd':item['cwd'],'fresh_in_this_invocation':True,'role':item['role'],'direct_link':item['direct_link']})
        source_and_pins();checkpoint()
    before_link={path:sha(path) for proof in e['MMD_proofs'].values() for path in proof['actual_dependencies']}
    run('link-current-production',expand(P['link']['argv']),P['link']['cwd'],120)
    mapfile=out/'managed.map';assert mapfile.stat().st_size<=64*1024*1024
    text=mapfile.read_text();selected=extraction_set(text,P['link']['cwd'])
    project={pair for pair in selected if pair[0].startswith(str(ROOT)+'/')}
    expected={tuple(x) for x in P['expected_project_member_set']}
    forbidden={tuple(x) for x in P['forbidden_selected_members']}
    assert project==expected and not selected&forbidden,('Unexpected selected project archive members',sorted(project-expected),sorted(expected-project))
    baseline_text=Path(P['baseline_evidence']).parent.joinpath('managed.map').read_text()
    old_system={pair for pair in extraction_set(baseline_text,P['link']['cwd']) if not pair[0].startswith(str(ROOT)+'/')}
    assert selected-project==old_system,'Implicit system extraction changed'
    loads={}
    for line in text.splitlines():
        if not line.startswith('LOAD '):continue
        path=(Path(P['link']['cwd'])/line[5:].strip()).resolve()
        if path.is_file():loads[str(path)]=sha(path)
    linkednew={str(out/('rebuilt-'+label+'.o')):newobjects[str(out/('rebuilt-'+label+'.o'))] for label,item in P['units'].items() if item['direct_link']}
    wanted={**P['baseline_all_LOADs'],**linkednew}
    assert loads==wanted,('LOAD path/hash drift',sorted(set(loads)-set(wanted)),sorted(set(wanted)-set(loads)))
    assert set(path for path in loads if path.endswith('.a'))==set(P['archives']) and len(P['archives'])==23
    assert all((str(out/('rebuilt-'+label+'.o')) in loads)==item['direct_link'] for label,item in P['units'].items()) and P['baseline_helper'] not in loads
    source_and_pins();assert all(sha(path)==h for path,h in before_link.items()),'Compile inputs changed during link'
    run('readelf-dynamic',['readelf','-d',str(out/'managed-entry')],ROOT,30)
    run('ldd',['ldd',str(out/'managed-entry')],ROOT,30)
    dynamic=(out/'readelf-dynamic.log').read_text();assert not any(x in dynamic for x in ('libasan','libubsan','libtsan'))
    dsos={}
    for line in (out/'ldd.log').read_text().splitlines():
        match=re.search(r'=>\s+(/[^\s]+)|^\s*(/[^\s]+)',line)
        if match:
            path=Path(match[1] or match[2]).resolve();dsos[str(path)]=sha(path)
    assert dsos==P['baseline_DSOs'],'DSO closure changed'
    available={k:v for k,v in P['qualified_baseline_objects'].items() if k not in P['old_override_objects']};available.update(newobjects)
    assert len(available)==53 and len(newobjects)==P['expected_counts']['fresh_total'] and len(project)==P['expected_counts']['retained_AR_members'] and len(project)+len(linkednew)==36
    retained_rows=[{**row,'fresh_in_this_invocation':False} for row in P['qualified_baseline_compile_rows'] if row['object'] not in P['old_override_objects']]
    assert len(retained_rows)==P['expected_counts']['retained_available'] and not any(row['object']==P['baseline_helper'] for row in retained_rows)
    e.update(status='BUILT_NOT_RUN',ELF=str(out/'managed-entry'),ELF_sha256=sha(out/'managed-entry'),ELF_sha=sha(out/'managed-entry'),objects=available,compile_rows=retained_rows+newrows,qualified_available_origins=53,retained_qualified_available=P['expected_counts']['retained_available'],actual_project_link_origins=36,retained_actual_project_origins=len(project),actual_current_compile_executions=len(newobjects),helper_recompiled=True,protected_archive_or_object_writes=False,all23archives_readonly=True,selected_project_archive_members=[list(x) for x in sorted(project)],forbidden_old_members_not_extracted=True,LOAD_SHA=loads,map_sha256=sha(mapfile),DSOs=dsos,source_and_baseline_stable=True,source_stable=True,current_production_TU_count=P['expected_counts']['fresh_production'],current_linked_TU_count=len(linkednew),current_new_helper_TU_count=P['expected_counts']['fresh_helper'],unlinked_current_production_TU_count=len(newobjects)-len(linkednew),retained_compatible_TU_count=len(retained_rows),origin_semantics='Qualified AVAILABLE53=29retained+23rebuiltproduction+1exactrebuilthelper; actualselected36=18retainedAR+17rebuiltproduction+1exactrebuilthelper; 6freshproductionorigins remainunlinked.',instrumentation_overhead_unmeasured=False,dependencies=before_link,source_pins={item['production_source']:item['production_source_sha256'] for item in P['units'].values()},normal_evidence=P['normal_evidence'],normal_audit=P['normal_audit'],normal_commit_binding=P['normal_commit_binding'],dependency_rebuild_delta=P['dependency_rebuild_delta'],expected_counts=P['expected_counts'])
except BaseException as error:
    e.update(status='FAILED_PRESERVED_NO_RETRY',error=repr(error),traceback=traceback.format_exc())
    raise
finally:
    e['resource_after']=resources();e['parent_resources_stable']=e['resource_before']==e['resource_after'];e['all_owned_groups_remaining']=[m for row in e['commands'] if row.get('identity') for m in group_members(row['identity']['pgid'])]
    if not e['parent_resources_stable'] or e['all_owned_groups_remaining']:e['status']='FAILED_PRESERVED_NO_RETRY'
    try:source_and_pins();e['readonly_input_guards_terminal']=True
    except BaseException as drift:e['readonly_input_guards_terminal']=False;e['terminal_drift']=repr(drift);e['status']='FAILED_PRESERVED_NO_RETRY'
    checkpoint();print(json.dumps({'status':e['status'],'out':str(out),'evidence_sha256':sha(out/'evidence.json'),'current_compile_executions':e['actual_current_compile_executions'],'qualified_available_origins':e.get('qualified_available_origins'),'actual_project_link_origins':e.get('actual_project_link_origins'),'diagnostic_only':False,'formal_SLO':False}),flush=True)
raise SystemExit(0 if e['status']=='BUILT_NOT_RUN' else 1)
