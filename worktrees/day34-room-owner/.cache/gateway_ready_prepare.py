from pathlib import Path
root=Path.cwd();out=Path('.cache/gateway-ready-publication');out.mkdir(exist_ok=True)
source=Path('services/gateway/src/net/LobbyClient.cpp').read_text().splitlines()
line=next(i+1 for i,value in enumerate(source) if 'self->dependencyReady = false;' in value)
gdb=f'''set pagination off
set confirm off
set print thread-events off
python
import gdb,json
class After(gdb.Breakpoint):
 def stop(self):
  ready=bool(int(gdb.parse_and_eval('self._M_ptr->dependencyReady._M_base._M_i')))
  stopping=bool(int(gdb.parse_and_eval('self._M_ptr->stopping._M_base._M_i')))
  version=int(gdb.parse_and_eval('self._M_ptr->probeVersion._M_i'))
  print('READY_PUBLICATION_AFTER '+json.dumps(dict(dependencyReady=ready,stopping=stopping,probeVersion=version,observer_stats_predicate=(not stopping and ready and version==0))))
  gdb.execute('quit 0')
  return True
class Before(gdb.Breakpoint):
 def stop(self):
  ready=bool(int(gdb.parse_and_eval('self._M_ptr->dependencyReady._M_base._M_i')))
  status=int(gdb.parse_and_eval('response._impl_.status_'))
  if ready and status==0:
   print('READY_PUBLICATION_BEFORE '+json.dumps(dict(dependencyReady=ready,responseStatus=status)))
   self.enabled=False
   After('{root}/services/gateway/src/net/LobbyClient.cpp:{line+1}',internal=True)
  return False
Before('{root}/services/gateway/src/net/LobbyClient.cpp:{line}',internal=True)
end
run
'''
(out/'observe-window.gdb').write_text(gdb)
print('cache debugger ready line',line,'after',line+1)