from pathlib import Path
import importlib.util
import json
import os
import subprocess
import sys
root=Path('/home/wzt/ArenaServer')
def command(args, name, env=None):
    result=subprocess.run(args,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=90)
    (root/'build'/(name+'.log')).write_text(result.stdout)
    if result.returncode:
        print(result.stdout[-5000:])
        raise SystemExit(result.returncode)
    return result.stdout
command(['cmake','-S','.', '-B','build'],'day31-clock-configure')
command(['cmake','--build','build','--target','arena_test_clock','-j','2'],'day31-clock-build')
probe=root/'.cache/day31-clock-probe'
command(['/usr/bin/gcc-15','-std=gnu11','-pthread',str(root/'.cache/day31-clock-probe.c'),'-o',str(probe)],'day31-clock-probe-build')
shim=root/'build/tests/shared/clock/libarena_test_clock.so'
reverse=root/'build/day29-room-clock-reversal.so'
report={'fixture':str(shim),'probe':{}}
for mode,preload in [('injected_reversal',str(reverse)),('stable_fixture',str(shim)+' '+str(reverse))]:
    environment=dict(os.environ,LD_PRELOAD=preload)
    result=command([str(probe)],'day31-clock-probe-'+mode,environment)
    report['probe'][mode]=json.loads(result)
a,b=report['probe']['injected_reversal'],report['probe']['stable_fixture']
assert a['realtime_elapsed'] < -5 and a['monotonic_elapsed'] > .3
assert abs(b['realtime_elapsed']-b['monotonic_elapsed'])<.02
assert abs(b['gettimeofday_difference'])<.02 and abs(b['coarse_difference'])<.02
assert abs(b['time_difference'])<=1 and b['concurrent_initialization_failures']==0
# Use the same production Gateway and unchanged hard assertions for red/green.
base=[sys.executable,str(root/'tests/room/FullJourneyIntegrationTest.py'),str(root/'build/services/gateway/app/ArenaServer'),str(root/'build/services/room/arena_replay')]
environment=dict(os.environ,LD_PRELOAD=str(reverse))
red=subprocess.run(base,cwd=root,env=environment,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=45)
(root/'build/day31-clock-journey-red.log').write_text(red.stdout)
assert red.returncode != 0 and ('authentication required' in red.stdout or "\\x08\\xeb\\x07" in red.stdout or '1003' in red.stdout), red.stdout[-3000:]
output=command(base+['--clock-shim',str(shim),'--report-dir',str(root/'build/tests/room/clock-stable-journey')],'day31-clock-journey-green',environment)
journey=json.loads(output)
assert journey['passed'] and journey['clock_fixture']['enabled']
report.update(passed=True,old_injected_journey_exit=red.returncode,unchanged_assertions_new_fixture_passed=True,journey=journey)
(root/'build/day31-clock-fixture-report.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'passed':True,'probe':report['probe'],'journey_scenarios':len(journey['scenarios']),'old_injected_exit':red.returncode},indent=2))