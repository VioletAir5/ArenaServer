from pathlib import Path
import subprocess,json,time
root=Path.cwd()
paths=set(subprocess.check_output(['git','diff','--name-only','--diff-filter=ACMR'],text=True).splitlines())
paths.update(subprocess.check_output(['git','ls-files','--others','--exclude-standard'],text=True).splitlines())
paths=sorted(p for p in paths if Path(p).suffix in ('.cpp','.h','.c') and (root/p).is_file())
out=root/'.cache/day34-real/native-changed-files.json'
out.write_text(json.dumps(paths,indent=2)+'\n')
print(json.dumps(dict(files=len(paths),output=str(out))),flush=True)
p=Path('/home/wzt/ArenaServer/.cache/64day-progress.json');state=json.loads(p.read_text());w=state['active_work']
w['status']='Day34 production audit fixes implemented; real Service20/Coordinator8/Worker13 passed; full build and full fault/migration hard gates pending'
w['service_tests']=20;w['worker_client_coordinator_tests']=25
w['pending_source_fixes']=[]
w['pending']=['1000 distinct Room migrations and P99<=2s','four phase x three role crash<=10s matrix plus real splitbrain/delayed reply','normal modified-scope regression, commit/push; graph pending']
w['latest_review_fixes']={'service_evidence':'.cache/day34-authority/service-20261103-210006-evidence.json','coordinator_evidence':'.cache/room-coordinator-acceptance/lanes-green-2.json','worker_evidence':'.cache/room-coordinator-acceptance/worker-green-3.json','source_uncommitted':True}
state['status']='active';p.write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')