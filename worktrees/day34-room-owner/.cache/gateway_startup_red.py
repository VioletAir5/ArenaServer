from pathlib import Path
import subprocess,json,time,os,socket,hashlib,sys
out=Path('.cache/gateway-startup-lifetime');out.mkdir(exist_ok=True)
binary=Path('build/services/gateway/app/ArenaServer').resolve()
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
for index in range(2):
 tcp,ws=port(),port()
 while tcp==ws:ws=port()
 env={k:v for k,v in os.environ.items() if not k.startswith('ARENA_') or k.startswith('ARENA_TEST_CLOCK_')}
 env.update(ARENA_TCP_PORT=str(tcp),ARENA_WS_PORT=str(ws),ARENA_HEALTH_PORT=str(tcp),ARENA_LOBBY_TOKEN='R'*48,ARENA_LOBBY_PORT=str(port()),UBSAN_OPTIONS='halt_on_error=1:print_stacktrace=1')
 t=time.monotonic();r=subprocess.run([str(binary),'asio','handshake'],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=3)
 stem='red-'+str(index+1);(out/(stem+'.log')).write_text(r.stdout)
 result={'returncode':r.returncode,'elapsed':time.monotonic()-t,'expected_exit':2,'has_ubsan':'runtime error:' in r.stdout,'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest()};(out/(stem+'.json')).write_text(json.dumps(result,indent=2));print(stem,result);print(r.stdout[:5200])