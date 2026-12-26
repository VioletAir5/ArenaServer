from pathlib import Path
import subprocess,time,json,hashlib,xml.etree.ElementTree as ET
out=Path('.cache/day34-real/worker-recovery-final');out.mkdir(exist_ok=True)
rows=[]
for name,command,expected in [('worker',['build/tests/room/arena_room_worker_tests'],17),('coordinator',['build/tests/lobby/arena_lobby_room_coordinator_tests'],14)]:
 cmd=command+['--gtest_output=xml:'+str(out/(name+'-green.xml'))];t=time.monotonic();r=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=90);(out/(name+'-green.log')).write_text(r.stdout);attrs=ET.parse(out/(name+'-green.xml')).getroot().attrib;row=dict(name=name,exit=r.returncode,seconds=time.monotonic()-t,expected=expected,tests=attrs);rows.append(row);print(json.dumps(row),flush=True)
 if r.returncode:print(r.stdout[-14000:],flush=True);break
(out/'green.json').write_text(json.dumps(dict(rows=rows,passed=len(rows)==2 and all(r['exit']==0 and int(r['tests']['tests'])==r['expected'] for r in rows)),indent=2)+'\n')