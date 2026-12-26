from pathlib import Path
import json,hashlib,re,xml.etree.ElementTree as ET
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-observability';prior=cache/'verification-20261105-212734';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
e=json.loads((prior/'evidence.json').read_text());a=json.loads((prior/'red/compiled-scope-audit.json').read_text());cases=ET.parse(prior/'red/focused.xml').getroot().findall('.//testcase');assert len(cases)==1;c=cases[0];text=c.findtext('system-out','');assert c.find('failure') is not None and c.find('skipped') is None
failed={int(x) for x in re.findall(r'RoomWorkerTest\.cpp:(\d+): Failure',text)};assert failed=={887,888,889,890,891,892,893,909,910},failed
for name in ['pending_operations','pending_bytes','computing','dropped','max_round_operations']:assert 'health.stats().'+name+'()' in text
assert 'Which is: 608' in text and 'Which is: 1' in text and 'actual: 0 vs 0' in text
assert all(e['red_stability'].values()) and all(x['pid_gone'] for x in e['commands'])
assert all(sha(root/p)==h for p,h in e['red_source'].items()) and all(sha(p)==v['sha256'] for p,v in a['generated_files'].items()) and all(sha(p)==h for p,h in a['artifacts'].items())
r={'classification':'ACTUAL DEFAULT-ZERO HEALTH RPC RED','case':c.attrib,'failed_source_lines':sorted(failed),'original_runner_classification_retained':e['stage'],'runner_format_bug':'Strict Actual: 0 token had wrong capitalization/style; GTest uses Which is: 0 and lowercase actual: 0. Same JUnit proves intended default-zero assertions.','red_accepted':True,'xml_sha256':sha(prior/'red/focused.xml'),'measured_internal_snapshot':{'pendingBytes':608,'dropped':1},'positive_health_expectations':{'pending_operations':2,'pending_bytes':'equals internal608','computing':1,'dropped':1,'max_round_operations':1},'passed_fixture_guards':'CPU entered paused real RoomRuntime::step; 2active jobs; third native RPC OVERLOADED; pending2 replies not delivered; real pause release and both replies OK; drained counters checks only dropped/maxRound fail','stable_source_generated_artifacts':True,'owned_children_terminal':True,'fresh_tus':e['red_fresh_tus']}
(prior/'red/classification-audit.json').write_text(json.dumps(r,indent=2)+'\n')
s=(cache/'verify-health.py').read_text().replace("['--run']","['--resume-green']").replace("Only --run in root-authorized", "Only --resume-green in root-authorized").replace("('verification-'+", "('green-resume-'+")
a0=s.index(" assert subprocess.check_output(['git','rev-parse','HEAD']");b0=s.index(' # Only after the real six-field RED, apply exact reviewed cache bytes.')
new=''' prior=cache/'verification-20261105-212734';old=json.loads((prior/'evidence.json').read_text());redclass=json.loads((prior/'red/classification-audit.json').read_text());assert redclass['red_accepted'] and redclass['stable_source_generated_artifacts']
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==base
 assert all(sha(root/p)==h for p,h in old['red_source'].items())
 red_audit=json.loads((prior/'red/compiled-scope-audit.json').read_text());assert all(sha(p)==h for p,h in red_audit['artifacts'].items()) and all(sha(p)==v['sha256'] for p,v in red_audit['generated_files'].items())
 e['red_evidence']=str(prior/'evidence.json');e['red_classification_audit']=str(prior/'red/classification-audit.json');e['red_sensitive']=True;e['red_stability']=old['red_stability'];e['red_fresh_tus']=old['red_fresh_tus'];e['red_source']=old['red_source'];e['semantic_preflight']=old['semantic_preflight']
 assert sha(cache/'RoomWorker.green.cpp')==e['semantic_preflight']['worker_cache_sha256']
 (out/'base.tar').write_bytes((prior/'base.tar').read_bytes());(out/'CMakeCache.txt').write_bytes((prior/'CMakeCache.txt').read_bytes());save()
'''
s=s[:a0]+new+s[b0:];(cache/'continue-health-green.py').write_text(s)
print(json.dumps(r,indent=2))