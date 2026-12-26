from pathlib import Path
import json,subprocess
root=Path.cwd()
inv=json.loads(subprocess.check_output(['ctest','--test-dir','build','--show-only=json-v1'],text=True))
print('current_inventory',len(inv['tests']))
for filename in ['.cache/day34-real/run-normal-full.py','.cache/day34-migration/run_count1000.py','.cache/day34-real/run-remainder.py']:
 p=root/filename;s=p.read_text()
 if p.name=='run-normal-full.py':
  s=s.replace("len(inv['tests']) != 1061", "len(inv['tests']) != 1066")
 marker='child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)'
 replacement=marker+"\n (out/'process.json').write_text(json.dumps(dict(pid=child.pid,pgid=child.pid,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),started_unix=time.time()),indent=2)+'\\n')"
 assert marker in s;s=s.replace(marker,replacement)
 p.write_text(s)
p=root/'.cache/day34-real/run-cleanup-focused.py';s=p.read_text().replace("'lobby/arena_lobby_room_coordinator_tests',12","'lobby/arena_lobby_room_coordinator_tests',14").replace("'room/arena_room_worker_tests',13","'room/arena_room_worker_tests',17");p.write_text(s)