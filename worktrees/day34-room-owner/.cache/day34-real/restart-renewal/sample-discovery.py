from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/discovery-live.py');s=p.read_text().replace('import asyncio,ctypes,json,os,socket,struct,subprocess,sys,time','import asyncio,ctypes,json,os,socket,struct,subprocess,sys,time,threading')
s=s.replace('def native_health(test,node):','''clock_samples=[]
clock_stop=threading.Event()
def sample_clocks():
 while not clock_stop.wait(.02):
  before=time.time()*1000;kernel=raw_civil_ms();after=time.time()*1000
  clock_samples.append(dict(monotonic=time.monotonic(),parent_ms=(before+after)/2,kernel_ms=kernel,
   ahead_ms=kernel-(before+after)/2,uncertainty_ms=after-before))
  if len(clock_samples)>5000:del clock_samples[:1000]
threading.Thread(target=sample_clocks,daemon=True).start()
def native_health(test,node):''')
s=s.replace("  room_wire_probes={node:native_health(test,node) for node in test.room_roles})", "  room_wire_probes={node:native_health(test,node) for node in test.room_roles},\n  clock_samples=clock_samples.copy())")
p.write_text(s)
import ast;ast.parse(s)
print('cache-only 20ms raw/fixture sampler enabled; no clock changes')