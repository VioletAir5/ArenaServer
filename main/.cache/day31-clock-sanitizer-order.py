from pathlib import Path
import importlib.util
import json
import os
import subprocess
import sys
root=Path('/home/wzt/ArenaServer')
spec=importlib.util.spec_from_file_location('journey_fixture',root/'tests/room/FullJourneyIntegrationTest.py')
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
report=dict(passed=False,scope='fixture preload-order smoke, not a full sanitizer acceptance run',targets={})
shim=root/'build/tests/shared/clock/libarena_test_clock.so'
previous=str(root/'build/day29-room-clock-reversal.so')
for kind in ('address','thread'):
    target=root/'.cache'/('day31-clock-probe-'+kind)
    command=['/usr/bin/gcc-15','-std=gnu11','-pthread','-fno-omit-frame-pointer','-fsanitize='+kind,str(root/'.cache/day31-clock-probe.c'),'-o',str(target)]
    if kind=='thread':command+=['-no-pie']
    subprocess.run(command,cwd=root,check=True)
    environment=dict(os.environ,LD_PRELOAD=previous)
    metadata=module.gateway_clock_fixture(target,shim,environment)
    assert metadata['sanitizer_runtimes_first'],metadata
    assert environment['LD_PRELOAD'].split()[0]==metadata['sanitizer_runtimes_first'][0]
    assert environment['LD_PRELOAD'].endswith(previous)
    row=dict(metadata=metadata,preload_order=environment['LD_PRELOAD'].split(),sanitizer_options_changed=False)
    if kind=='address':
        result=subprocess.run([str(target)],env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=15)
        row.update(exit=result.returncode,stdout=result.stdout,stderr=result.stderr)
        assert result.returncode==0,(result.returncode,result.stderr)
        probe=json.loads(result.stdout)
        assert abs(probe['realtime_elapsed']-probe['monotonic_elapsed'])<.02
    else:
        row['execution']='not run; dynamic runtime detection/preload order verified from trusted target ldd'
    report['targets'][kind]=row
report['passed']=True
(root/'build/day31-clock-sanitizer-order.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))