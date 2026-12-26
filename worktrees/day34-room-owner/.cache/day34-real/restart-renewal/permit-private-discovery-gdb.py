from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/discovery-live.py');s=p.read_text()
marker='original=m.Acceptance.publish\n'
assert marker in s
s=s.replace(marker,marker+'''# Permit read-only sibling inspection of this one short-lived diagnostic child.
original_popen=subprocess.Popen
prctl=ctypes.CDLL(None,use_errno=True).prctl
def diagnostic_popen(command,*args,**kwargs):
 if isinstance(command,(list,tuple)) and Path(command[0]).name=='ArenaLobby':
  if kwargs.get('preexec_fn') is not None:raise RuntimeError('unexpected child setup')
  def permit_private_inspection():
   if prctl(0x59616d61,ctypes.c_ulong(-1).value,0,0,0)!=0:os._exit(126)
  kwargs['preexec_fn']=permit_private_inspection
 return original_popen(command,*args,**kwargs)
subprocess.Popen=diagnostic_popen
''',1)
s=s.replace(" out=test.args.report.parent;out.mkdir(exist_ok=True,parents=True)\n fixture_before=", """ out=test.args.report.parent;out.mkdir(exist_ok=True,parents=True)
 try:
  cmd=['gdb','-q','-nx','-batch','-p',str(test.children['lobby'].process.pid),'-ex','set pagination off',
   '-ex','source '+str(root/'.cache/day34-real/restart-renewal/discovery-gdb.py'),'-ex','detach']
  process=subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
  (out/'gdb-lobby.log').write_text(process.stdout)
 except Exception as error:(out/'gdb-lobby.log').write_text(type(error).__name__)
 fixture_before=""",1)
# Capture only RED before teardown. A successful partial run is no evidence of a fix.
s=s.replace('  result=original_run(test)\n  capture(test)\n  return result','  return original_run(test)')
p.write_text(s)
p=Path('.cache/day34-real/restart-renewal/run-discovery-live.py');s=p.read_text()
s=s.replace("if (out/'live-clock.json').exists():print((out/'live-clock.json').read_text())", "if (out/'live-clock.json').exists():\n m=json.loads((out/'live-clock.json').read_text());print(json.dumps({k:m[k] for k in ('current_case','minimum_unpreloaded_ahead_ms','maximum_unpreloaded_ahead_ms','room_wire_probes')},indent=2))")
p.write_text(s)
print('cache-only private Lobby ptracer permission prepared; no global setting changed')