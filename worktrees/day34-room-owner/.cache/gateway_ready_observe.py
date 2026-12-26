from pathlib import Path
import subprocess,time,json,os,hashlib
out=Path('.cache/gateway-ready-publication');cmd=['python3','tests/shared/clock/RunWithClock.py','--clock-shim','build/tests/shared/clock/libarena_test_clock.so','--sanitizer-binary','build/tests/arena_tests','--','gdb','--batch','-x',str(out/'observe-window.gdb'),'--args','build/tests/arena_tests','--gtest_filter=RemoteLobbyClientTest.AutomaticHeartbeatsUseFiniteRoundRobinBatchesAndTrackBound']
t=time.monotonic();r=subprocess.run(cmd,capture_output=True,text=True,timeout=25,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
log=r.stdout+r.stderr;(out/'old-window-2.log').write_text(log)
proof={'returncode':r.returncode,'elapsed':time.monotonic()-t,'source_sha256':hashlib.sha256(Path('services/gateway/src/net/LobbyClient.cpp').read_bytes()).hexdigest(),'binary_sha256':hashlib.sha256(Path('build/tests/arena_tests').read_bytes()).hexdigest(),'command':cmd}
markers={}
for line in log.splitlines():
 for name in ['READY_PUBLICATION_BEFORE','READY_PUBLICATION_AFTER']:
  if line.startswith(name+' '):markers[name]=json.loads(line[len(name)+1:])
proof['markers']=markers;proof['invariant_violated']=bool(markers.get('READY_PUBLICATION_BEFORE',{}).get('dependencyReady')) and markers.get('READY_PUBLICATION_AFTER',{}).get('observer_stats_predicate')==False
(out/'old-window-2.json').write_text(json.dumps(proof,indent=2));print(json.dumps(proof,indent=2));print(log[-5500:])