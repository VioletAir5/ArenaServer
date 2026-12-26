from pathlib import Path
import datetime,hashlib,json,re,shutil,subprocess
root=Path.cwd(); out=root/'.cache/day34-real/normal-full-20261104-005209'; dest=out/'interrupted-preserved'; dest.mkdir(exist_ok=True)
log=(out/'ctest.log').read_text(); completed=re.findall(r'^\s*\d+/1060 Test\s+#\d+: (\S+).*?((?:Passed)|(?:\*\*\*Failed))\s+([0-9.]+) sec',log,re.M)
files=[out/'ctest.log',out/'inventory.json',out/'command.json']+list((root/'build/tests').rglob('*report.json'))
for r in (root/'build/tests/lobby').glob('*restart*'):
 if r.is_file() and r not in files: files.append(r)
records=[]
for src in files:
 rel=src.relative_to(root); target=dest/rel;target.parent.mkdir(parents=True,exist_ok=True);data=src.read_bytes();target.write_bytes(data);records.append(dict(source=str(rel),copy=str(target.relative_to(root)),sha256=hashlib.sha256(data).hexdigest()))
ps=subprocess.check_output(['ps','-eo','pid,ppid,stat,etime,args'],text=True); (dest/'processes.txt').write_text(ps)
boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
evidence=dict(status='interrupted',accepted=False,observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),boot_id=boot,old_session=36852,old_session_state='tool handle missing; ps confirms runner/ctest/Arena test children absent after WSL restart',completed_count=len(completed),passed_count=sum(row[1]=='Passed' for row in completed),failed=[dict(name=n,seconds=float(s)) for n,v,s in completed if v!='Passed'],last_started=re.findall(r'Start\s+\d+: (\S+)',log)[-1],expected=1060,not_completed=1060-len(completed),source_binary_stability='not provable across interrupted whole run: before manifests existed only in lost runner memory; no final comparison',files=records)
(dest/'audit.json').write_text(json.dumps(evidence,indent=2)+'\n')
p=root.parents[2]/'64day-progress.json'
# The persistent progress file is in the main checkout cache.
p=Path('/home/wzt/ArenaServer/.cache/64day-progress.json'); state=json.loads(p.read_text()); state['active_work']['full_normal'].update(dict(status='interrupted',live=False,expected=1060,completed_count=len(completed),passed_count=evidence['passed_count'],failed_tests_so_far=len(evidence['failed']),last_test=evidence['last_started'],interruption_evidence=str(dest/'audit.json'),source_and_binary_hashes=evidence['source_binary_stability']));state['last_goal_turn_classification']='progress: revalidated missing session and restarted WSL boot; preserved interrupted1060 run (1009 complete, two failures), delegated minimal performance fix and restart diagnosis';state['updated_unix_ns']=__import__('time').time_ns();p.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:v for k,v in evidence.items() if k!='files'},indent=2));print(dest/'audit.json')