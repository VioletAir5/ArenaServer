#!/usr/bin/env python3
"""One explicitly granted read-only terminal279 audit; no build, test or product import."""
from pathlib import Path
import argparse,hashlib,json,re,shlex,xml.etree.ElementTree as ET
PLAN=Path(__file__).resolve().parent/'plan-20261107-131644-703483-144978.json'
PLAN_SHA='4ed9baee9fcbbfdf58b7458287aa8931f4c9da4899e240043f44be4e0d8691e2'
RUNNER_SHA='ee044fb7cba8b30c4cd9f7076b0584046748a384a4339848b4b5584f3cdffd72'
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def proc(pid):
    try:
        s=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
        return {'pid':int(pid),'starttoken':int(s[19]),'pgid':int(s[2])}
    except (OSError,ValueError,IndexError):return None
def dep_paths(unit,obj):
    raw=Path(str(obj)+'.d').read_text().replace('\\\n',' ')
    return sorted({str((Path(unit['directory'])/p).resolve()) for p in shlex.split(raw.partition(':')[2])})
def ar_members(p):
    b=Path(p).read_bytes();assert b.startswith(b'!<arch>\n');pos=8;longs=b'';result={}
    while pos<len(b):
        header=b[pos:pos+60];assert len(header)==60 and header[58:60]==b'`\n'
        length=int(header[48:58]);name=header[:16].decode().strip();body=b[pos+60:pos+60+length];assert len(body)==length
        pos+=60+length+(length&1)
        if name=='//':longs=body;continue
        if name in ['/','/SYM64/']:continue
        if name.startswith('#1/'):
            n=int(name[3:]);name=body[:n].decode().rstrip('\x00');body=body[n:]
        elif name.startswith('/') and name[1:].isdigit():
            at=int(name[1:]);name=longs[at:longs.index(b'\n',at)].decode().rstrip('/')
        else:name=name.rstrip('/')
        assert name not in result
        result[name]={'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}
    assert pos==len(b);return result
ap=argparse.ArgumentParser();ap.add_argument('--execute-offline-audit',action='store_true');ap.add_argument('--evidence-sha',required=True);args=ap.parse_args()
if not args.execute_offline_audit:raise SystemExit('PREPARED_ONLY: Root terminal/offline grant required')
assert sha(PLAN)==PLAN_SHA
plan=json.loads(PLAN.read_text());out=Path(plan['out']);ep=out/'evidence.json';assert sha(ep)==args.evidence_sha
E=json.loads(ep.read_text());assert E['status']!='RUNNING' and all(c.get('rc') is not None for c in E['commands']),'Do not read growing run'
result=out/'independent-qa279-audit.json';assert not result.exists(),'Never overwrite earlier audit'
root=Path(plan['root']);source=Path(plan['source_root']);build=Path(plan['build']);checks={}
def check(k,v):checks[k]=bool(v)
raw=[PLAN,ep,PLAN.parent/'normal.py',PLAN.parent/'source-binding.json']+[Path(x['log']) for x in E['commands']]+[Path(x['xml']) for x in E['commands'] if 'xml' in x]
before={str(p):sha(p) for p in raw}
check('bound_actual279_plan_and_runner',plan['current_count']==plan['matrix_count']==279 and plan['retained_count']==0 and not plan['retained'] and E['plan_sha256']==PLAN_SHA and sha(PLAN.parent/'normal.py')==RUNNER_SHA==plan['runner_sha256'])
xml={};allnames=[]
for command in plan['commands']:
    if command['kind']!='cpp':continue
    label=command['suite'];path=Path(command['xml']);tree=ET.parse(path);cases=tree.findall('.//testcase');names=[x.attrib['classname']+'.'+x.attrib['name'] for x in cases]
    bad=[n for n,x in zip(names,cases) if x.attrib.get('status','run')!='run' or x.find('failure') is not None or x.find('error') is not None or x.find('skipped') is not None]
    xml[label]={'sha256':sha(path),'count':len(names),'unique':len(set(names)),'bad':bad,'names':names,'root_counts':tree.getroot().attrib}
    check('XML_'+label,not bad and len(names)==len(set(names))==len(plan['inventories'][label]) and set(names)==set(plan['inventories'][label]) and set(names)==set(E['actual_cases'][label]) and sha(path)==E['test_reports'][label]['xml_sha256'])
    allnames+=names
check('seven_suites279_unique_all_new_execution',len(xml)==7 and len(allnames)==len(set(allnames))==279 and set(allnames)==set(n for v in plan['inventories'].values() for n in v) and E['actual_unique_cases']==279)
check('source_snapshots_stable',E['source_before']==E['source_after']==plan['source_freeze'] and all(sha(source/p)==h==sha(root/p) for p,h in plan['source_freeze'].items()))
mirror_bad=[p for p,h in plan['mirror_expected_tracked'].items() if sha(source/p)!=h or sha(root/p)!=h]
check('entire_tracked_source_mirror_stable',not mirror_bad and E['mirror_sources_stable'])
check('runner_recorded_all_stability',all(E[k] for k in ['source_stable','pins_stable','runner_stable','worktree_stable','flags_proven','other_artifacts_unchanged','retained_stable']) and E['head_after']==plan['base'])
check('recorded_FD_TID4_1_balance',E['resource_before']==E['resource_after']=={'fd':4,'threads':1} and E['resource_stable'])
check('eight_commands_rc0_no_signals_groups',len(E['commands'])==8 and all(x['rc']==0 and not x.get('timed_out') and not x['signals'] and not x['remaining_group'] and sha(x['log'])==x['log_sha256'] for x in E['commands']) and not E['live_owned_groups'])
ubsan_diagnostics=[]
for command in E['commands']:
    with Path(command['log']).open(errors='replace') as f:
        for line_number,line in enumerate(f,1):
            if re.search(r'runtime error:|UndefinedBehaviorSanitizer',line,re.IGNORECASE):
                ubsan_diagnostics.append({'command':command['name'],'log':command['log'],'line':line_number,'text':line.rstrip()})
check('inherited_UBSan_no_actual_recover_diagnostics',not ubsan_diagnostics)
ids=[x['identity'] for x in E['commands']];groups={x['pgid'] for x in ids};live=[]
for x in ids:
    now=proc(x['pid'])
    if now and now['starttoken']==x['starttoken']:live.append(now)
for p in Path('/proc').iterdir():
    if p.name.isdecimal():
        now=proc(p.name)
        if now and now['pgid'] in groups:live.append(now)
check('independent_owned_child_births_groups_gone',len(ids)==8 and all(x['pid']==x['pgid'] for x in ids) and not live)
log=Path(E['commands'][0]['log']).read_text();compile=[];links=[]
for line in log.splitlines():
    if not ('g++' in line or '/c++' in line) or ' -o ' not in line:continue
    argv=shlex.split(line)
    if '-c' in argv:compile.append({'source':argv[argv.index('-c')+1],'output':argv[argv.index('-o')+1],'debug':'-g' in argv,'ubsan':'-fsanitize=undefined' in argv})
    else:links.append({'output':argv[argv.index('-o')+1],'command':line})
expected_sources={u['file'] for u in plan['expected_compile_units'].values()}
check('actual_seven_fresh_TUs_by_verbose_and_object_list',len(compile)==7 and {x['source'] for x in compile}==expected_sources and set(E['actual_recompiled_objects'])==set(plan['expected_compile_units']))
check('actual_compile_inherited_Debug_UBSan',all(x['debug'] and x['ubsan'] for x in compile))
metadata={}
for obj,unit in plan['expected_compile_units'].items():
    dp=Path(obj+'.d');deps=dep_paths(unit,obj);source_hashes={p:sha(p) for p in deps if Path(p).is_relative_to(root) and not Path(p).is_relative_to(build)}
    metadata[obj]={'object_sha256':sha(obj),'d_sha256':sha(dp),'actual_source':unit['file'],'resolved_dependency_count':len(deps),'project_source_dependency_hashes':source_hashes,'changed_dependency_hits':[p for p in plan['changed_paths'] if str(root/p) in deps]}
    check('actual_object_dep_'+Path(obj).name,sha(obj)==E['artifacts'][obj] and sha(dp)==E['artifacts'][str(dp)] and str(Path(unit['file']).resolve()) in deps and bool(metadata[obj]['changed_dependency_hits']))
archives={}
for path in plan['backups']:
    if not path.endswith('.a'):continue
    p=Path(path);target=p.name[3:-2];members=ar_members(p);objects={Path(k).name:sha(k) for k in E['artifacts'] if k.endswith('.o') and '/CMakeFiles/'+target+'.dir/' in k}
    archives[path]={'sha256':sha(p),'before_sha256':plan['backups'][path],'bytes_changed':sha(p)!=plan['backups'][path],'members':members,'expected_object_hashes':objects}
    check('archive_members_match_actual_objects_'+target,bool(objects) and set(members)==set(objects) and all(members[k]['sha256']==objects[k] for k in objects) and sha(p)==E['artifacts'][path])
check('four_full_archives_5members',len(archives)==4 and sum(len(x['members']) for x in archives.values())==5)
link_report=[]
for path in plan['backups']:
    p=Path(path)
    if p.suffix in ['.o','.d','.a']:continue
    linked=[x for x in links if Path(x['output']).name==p.name];actual=sha(p);changed=actual!=plan['backups'][path]
    link_report.append({'path':path,'actual_sha256':actual,'before_sha256':plan['backups'][path],'bytes_changed':changed,'actual_link_command_count':len(linked),'scope':'ArenaLobby buildonly' if p.name=='ArenaLobby' else 'new XML execution of suite even if ELF/link unchanged'})
    check('actual_target_present_'+p.name,actual==E['artifacts'][path] and (bool(linked) or not changed))
check('eight_target_ELFs_reported',len(link_report)==8)
backup_bad=[p for p,h in plan['backups'].items() if sha(out/'prebuild'/Path(p).relative_to(build))!=h]
check('26_prebuild_backups_preserved',len(plan['backups'])==26 and not backup_bad and E['backup_hashes']==plan['backups'])
after={str(p):sha(p) for p in raw};check('sealed_raw_inputs_unchanged',before==after)
audit={'status':'INDEPENDENT_FULL279_QA_AUDIT_PASS' if all(checks.values()) else 'INDEPENDENT_FULL279_QA_AUDIT_GAPS_PRESERVED','plan_sha256':PLAN_SHA,'evidence_sha256':args.evidence_sha,'audit_script_sha256':sha(__file__),'checks':checks,'issues':[k for k,v in checks.items() if not v],'XML_reports':xml,'actual_compile_lines':compile,'UBSan_diagnostics':ubsan_diagnostics,'actual_dependency_metadata':metadata,'actual_archives':archives,'target_link_report':link_report,'mirror_mismatches':mirror_bad,'mirror_tracked_count':len(plan['mirror_expected_tracked']),'prebuild_backup_mismatches':backup_bad,'closure':{'recorded_resources_before_after':[E['resource_before'],E['resource_after']],'recorded_owned_children':ids,'independent_live_owned_children_or_groups':live},'raw_before':before,'raw_after':after,'limits':['All279 are newly executed tests, not279 fresh compilation units; only7 actual compile lines expected.','Archive member byte equality and link-changed flags are reported truthfully; no assertion all7suite ELFs or every archive member must change.','This audit independently hashes7 actual objects/deps,4 fullarchives,8 targetELFs and current source snapshots/mirror; it does not claim an independent fresh hash of every transitive DSO/archive outside these four.','No performance, allocation-count reduction, full1000 SLO or exact race/OOM injection claim.','All failures/raw remain immutable; no retry or source adjustment. No native/build/test/perf execution by this audit.']}
result.write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps({'audit':str(result),'sha256':sha(result),'status':audit['status'],'issues':audit['issues'],'xml_counts':{k:v['count'] for k,v in xml.items()},'fresh_TUs':len(compile),'archives':len(archives),'link_report':link_report},indent=2));raise SystemExit(0 if all(checks.values()) else 1)
