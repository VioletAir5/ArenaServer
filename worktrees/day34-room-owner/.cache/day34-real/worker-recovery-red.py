from pathlib import Path
import subprocess,time,json
out=Path('.cache/day34-real/worker-recovery');out.mkdir(exist_ok=True)
cmd=['build/tests/room/arena_room_worker_tests','--gtest_filter=RoomWorker.RestartReleasesDeadInstanceImagesAndPreservesEpochFences:RoomWorker.StartupFenceCleanupWaitsForRealSyncAndStopDrainsItsLoan','--gtest_output=xml:'+str(out/'red.xml')]
t=time.monotonic(); r=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=45);(out/'red.log').write_text(r.stdout); (out/'red.json').write_text(json.dumps(dict(command=cmd,exit=r.returncode,seconds=time.monotonic()-t),indent=2)+'\n'); print(r.stdout);print('exit',r.returncode)