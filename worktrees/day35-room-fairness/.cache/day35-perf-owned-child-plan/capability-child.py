#!/usr/bin/env python3
# Capability target only, no repository imports, sockets, services or secrets.
import json,os,sys,time
from pathlib import Path
root=Path(sys.argv[1]);stat=Path('/proc/self/stat').read_text();token=int(stat[stat.rindex(')')+2:].split()[19])
print(json.dumps({'event':'READY','pid':os.getpid(),'starttoken':token}),flush=True)
end=time.monotonic()+5
while not (root/'go').exists():
 if time.monotonic()>=end:raise SystemExit(10)
 time.sleep(.01)
start_cpu=time.process_time();end_cpu=start_cpu+1.0;end_wall=time.monotonic()+3.0;n=0
while time.process_time()<end_cpu and time.monotonic()<end_wall:
 for i in range(10000):n=(n*1664525+i+1013904223)&0xffffffff
print(json.dumps({'event':'CPU_DONE','pid':os.getpid(),'cpu_seconds':time.process_time()-start_cpu,'checksum':n}),flush=True)
end=time.monotonic()+5
while not (root/'release').exists():
 if time.monotonic()>=end:raise SystemExit(11)
 time.sleep(.01)
print(json.dumps({'event':'EXITING','pid':os.getpid()}),flush=True)
