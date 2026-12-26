from pathlib import Path
import subprocess,json,time
root=Path.cwd();out=root/'.cache/orphan-stage-audit'
cmd=['cmake','--build','build','--target','arena_lobby_room_coordinator_tests','-j2'];start=time.monotonic()
with (out/'build-green.log').open('w') as f:p=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
print(json.dumps(dict(stage='build',exit_code=p.returncode,seconds=time.monotonic()-start)),flush=True)
if p.returncode:raise SystemExit(p.returncode)
start=time.monotonic()
p=subprocess.run([str(root/'build/tests/lobby/arena_lobby_room_coordinator_tests'),'--gtest_output=xml:'+str(out/'green.xml')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=90)
(out/'green.log').write_text(p.stdout);res=dict(exit_code=p.returncode,seconds=time.monotonic()-start,output=p.stdout);(out/'green.json').write_text(json.dumps(res,indent=2)+'\n');print(json.dumps(res));raise SystemExit(p.returncode)