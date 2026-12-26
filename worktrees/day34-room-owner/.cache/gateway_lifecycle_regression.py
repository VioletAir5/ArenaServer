from pathlib import Path
p=Path('tests/gateway/net/ApplicationLifecycleIntegrationTest.py');s=p.read_text();marker='\ndef websocket_upgrade(peer, port):';assert marker in s
helper='''
def startup_port_collisions(binary):
    # These failures occur after the remote routes retain an executor-backed client.
    for kind, business in (("health", "tcp"), ("health", "ws"),
                           ("external", "tcp"), ("external", "ws")):
        tcp_port, ws_port = ports()
        with contextlib.ExitStack() as scope:
            if kind == "external":
                held = scope.enter_context(socket.socket())
                held.bind(("127.0.0.1", 0))
                held.listen(1)
                occupied = held.getsockname()[1]
                if business == "tcp":
                    tcp_port = occupied
                else:
                    ws_port = occupied
                health_port, unused_lobby = ports()
                while health_port in (tcp_port, ws_port):
                    health_port, unused_lobby = ports()
            else:
                health_port = tcp_port if business == "tcp" else ws_port
                unused_lobby, _ = ports()
            result = subprocess.run(
                [binary, "asio", "handshake"], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=8,
                env=environment(tcp_port, ws_port, ARENA_HEALTH_PORT=str(health_port),
                    ARENA_LOBBY_PORT=str(unused_lobby), ARENA_LOBBY_TOKEN="L" * 48))
            output = result.stdout.decode(errors="replace")
            assert result.returncode == 2, (kind, business, result.returncode, output)
            assert "runtime error:" not in output and "AddressSanitizer" not in output, output
            assert "GATEWAY_READY" not in output, output
            if kind == "health":
                assert "Invalid runtime control configuration" in output, output
            else:
                assert "gateway runtime failed" in output, output

'''
s=s.replace(marker,'\n'+helper+marker);needle='''        invalid_configuration(str(args.binary))''';assert needle in s;s=s.replace(needle,needle+'\n        startup_port_collisions(str(args.binary))');p.write_text(s)
Path('.cache/gateway_startup_lifecycle.py').write_text('''from pathlib import Path
import subprocess,time,json,os,hashlib
out=Path('.cache/gateway-startup-lifetime');stem='lifecycle-invalid-red'
cmd=['python3','tests/shared/clock/RunWithClock.py','--clock-shim','build/tests/shared/clock/libarena_test_clock.so','--sanitizer-binary','build/services/gateway/app/ArenaServer','--','python3','tests/gateway/net/ApplicationLifecycleIntegrationTest.py','build/services/gateway/app/ArenaServer','invalid']
files=['services/gateway/app/main.cpp','tests/gateway/net/ApplicationLifecycleIntegrationTest.py']
def manifest():return {p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in files}
before=manifest();t=time.monotonic()
with (out/(stem+'.log')).open('w') as f:r=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1:print_stacktrace=1'},timeout=30)
after=manifest();(out/(stem+'.json')).write_text(json.dumps({'command':cmd,'returncode':r.returncode,'elapsed':time.monotonic()-t,'before':before,'after':after,'source_stable':before==after},indent=2));print(stem,r.returncode,(out/(stem+'.log')).read_text()[-1800:])
''')