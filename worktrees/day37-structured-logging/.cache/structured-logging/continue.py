#!/usr/bin/env python3
"""Incremental fixture-only continuation; no product/test import during prepare."""
from pathlib import Path
import argparse,datetime,hashlib,importlib.util,json,os,re,shutil,subprocess,sys
CACHE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('day37_closed_normal_runner',CACHE/'normal.py')
n=importlib.util.module_from_spec(spec);spec.loader.exec_module(n)
FIRST=CACHE/'normal-20261107-060120-359851-99707'
OLDPLAN=CACHE/'plan-20261107-060120-359851-99707.json'
TEST='tests/shared/logging/StructuredLogTest.cpp'
NEW='850a2533c7902230556e861e97c36750a5a5b524adcc577bd28cdd9df2e0c291'
OLD='8362ceebd658535688f64cffabd594b87e72ca99def25c1a8c73d1561fd1a099'
NORMAL_SHA='0d76871035c39fdd6ae90569f7cb8f85eb48e53ab34746631804e8d97df14e85'
def first():
    assert n.sha(CACHE/'normal.py')==NORMAL_SHA
    assert n.sha(FIRST/'evidence.json')=='51ed48a43877e4d8242b0c43ebcd9d9dc4e1f335fc2fcfe0a08d2a56641100b9'
    assert n.sha(FIRST/'post-audit.json')=='5b2ac7e5801835ab4c48375fb9defbc5823118aa00e605b5c03b6b16723d48de'
    e=json.loads((FIRST/'evidence.json').read_text());p=json.loads(OLDPLAN.read_text())
    assert e['status']=='ORDINARY_FOUNDATION_CASES_PASS' and e['source_after'][TEST]==OLD
    return e,p
def prepare():
    e,old=first();assert n.sha(n.ROOT/TEST)==NEW and n.inventories()==old['inventory']
    pins=n.inputs();assert set(pins)==set(old['pins']) and all(h==old['pins'][p] for p,h in pins.items() if p!=str(n.ROOT/TEST))
    assert all(n.sha(p)==h for p,h in e['build_and_result_artifacts'].items())
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());snapshot=CACHE/('first-artifact-snapshot-'+stamp);snapshot.mkdir()
    preserved={}
    for i,(name,h) in enumerate(sorted(e['build_and_result_artifacts'].items())):
        source=Path(name);target=snapshot/(str(i)+'-'+source.name);shutil.copy2(source,target);assert n.sha(target)==h;preserved[name]={'backup':str(target),'sha256':h}
    oldsource=CACHE/'StructuredLogTest.tested-8362.cpp';assert n.sha(oldsource)==OLD
    preserved[str(n.ROOT/TEST)]={'backup':str(oldsource),'sha256':OLD}
    out=CACHE/('continuation-'+stamp);xml=out/'structured-log.xml';report=out/'structured-log-report.json';build=Path(old['build'])
    commands=[old['commands'][1],{'name':'cpp_once','timeout_s':20,'argv':[str(build/'tests/shared/logging/arena_logging_tests'),'--gtest_output=xml:'+str(xml)]},{'name':'python_once','timeout_s':20,'argv':[n.PYTHON,'-B',str(n.ROOT/'tests/shared/logging/StructuredLogSchemaTest.py'),'--repository-root',str(n.ROOT),'--xml',str(xml),'--report',str(report)]}]
    plan={**old,'status':'CONTINUATION_PREPARED_NOT_RUN','continuation_sha256':n.sha(__file__),'runner_sha256':NORMAL_SHA,'pins':pins,'source_sha256':{p:n.sha(n.ROOT/p) for p in n.OWNED},'tracked_diff_sha256':hashlib.sha256(subprocess.check_output(['git','diff','HEAD','--'],cwd=n.ROOT)).hexdigest(),'out':str(out),'cpp_xml':str(xml),'python_report':str(report),'commands':commands,'prior_evidence':str(FIRST/'evidence.json'),'prior_evidence_sha256':n.sha(FIRST/'evidence.json'),'prior_post_audit_sha256':n.sha(FIRST/'post-audit.json'),'first_artifact_snapshots':preserved,'reuse_artifact_pins':{p:h for p,h in e['build_and_result_artifacts'].items() if p.endswith(('.o','.a')) and not p.endswith('StructuredLogTest.cpp.o')},'previous_25_pass_retained_as_current_cases':0,'actual_scope':'One changed testTU+one relink through existing CMake target, no reconfigure/new production compile. Re-run changed C++14 and dependent Python11 against NEW XML; 25 executions, no new unique cases relative to original25. First-pass source/artifacts preserved under hash-bound snapshots.'}
    path=CACHE/('continuation-plan-'+stamp+'.json');n.save(path,plan);print(json.dumps({'plan':str(path),'plan_sha256':n.sha(path),'continuation_sha256':n.sha(__file__),'normal_sha256':NORMAL_SHA,'inventory':plan['inventory'],'reused_object_archive_pins':len(plan['reuse_artifact_pins']),'preserved_first_artifacts':len(preserved),'commands':commands},indent=2))
def execute(path):
    plan=json.loads(path.read_text());e,old=first();assert n.sha(__file__)==plan['continuation_sha256']
    for source,v in plan['first_artifact_snapshots'].items():assert n.sha(v['backup'])==v['sha256']
    assert all(n.sha(p)==h for p,h in e['build_and_result_artifacts'].items())
    assert n.sha(n.ROOT/TEST)==NEW and plan['source_sha256'][TEST]==NEW
    rc=1
    try:n.execute(path)
    except SystemExit as stopped:rc=int(stopped.code)
    out=Path(plan['out']);current=json.loads((out/'evidence.json').read_text())
    reused=all(n.sha(p)==h for p,h in plan['reuse_artifact_pins'].items());preserved=all(n.sha(v['backup'])==v['sha256'] for v in plan['first_artifact_snapshots'].values())
    log=(out/'build_target_only.log').read_text();compile_lines=[line for line in log.splitlines() if re.search(r'/(?:[^ /]*g\+\+[^ /]*|c\+\+)(?: |$)',line) and ' -c ' in line]
    build_scope=len(compile_lines)==1 and 'StructuredLogTest.cpp' in compile_lines[0] and 'cmake --build' not in compile_lines[0]
    post={'status':'INCREMENTAL_CURRENT25_PASS_CLOSED' if rc==0 and reused and preserved and build_scope else 'FAILED_PRESERVED','current_source_sha256':n.sha(n.ROOT/TEST),'old_source_sha256':OLD,'new_source_sha256':NEW,'first_raw_evidence_preserved':n.sha(FIRST/'evidence.json')==plan['prior_evidence_sha256'],'first_artifact_backups_unchanged':preserved,'three_unchanged_objects_and_three_archives_stable':reused,'actual_compile_lines':compile_lines,'one_changed_test_TU_proven':build_scope,'current_actual_unique_cases':current['actual_current_unique_cases'],'retained_as_current':0,'no_new_unique_cases_over_original25':True,'evidence_sha256':n.sha(out/'evidence.json'),'resource_stable':current['resource_stable'],'groups_gone':current['all_owned_groups_gone']}
    n.save(out/'continuation-check.json',post);print(json.dumps(post,indent=2));raise SystemExit(0 if post['status']=='INCREMENTAL_CURRENT25_PASS_CLOSED' else 1)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert a.prepare != a.execute
    if a.prepare:prepare()
    else:assert a.plan;execute(a.plan.resolve())
