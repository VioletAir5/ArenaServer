from pathlib import Path
import ast,hashlib,json
p=Path('tests/lobby/ServiceStackFixture.py');s=p.read_text();before=hashlib.sha256(p.read_bytes()).hexdigest()
old="""        if role in self.room_roles:
            allowed=('PATH','LANG','LC_ALL','TZ','ASAN_OPTIONS','LSAN_OPTIONS','UBSAN_OPTIONS')
            environment={name:value for name,value in os.environ.items() if name in allowed}
"""
new="""        if role in self.room_roles:
            # Keep the same-rate civil clock shared by the existing test wrapper.
            # RPC deadlines must use one origin across every real service role.
            clock_keys=('LD_PRELOAD','ARENA_TEST_CLOCK_REALTIME_NS','ARENA_TEST_CLOCK_MONOTONIC_NS')
            allowed=('PATH','LANG','LC_ALL','TZ','ASAN_OPTIONS','LSAN_OPTIONS','UBSAN_OPTIONS',*clock_keys)
            environment={name:value for name,value in os.environ.items() if name in allowed}
"""
assert old in s;s=s.replace(old,new,1)
old="{name for name in environment if name.startswith('ARENA_')} =="
new="{name for name in environment if name.startswith('ARENA_') and name not in clock_keys} =="
assert old in s;s=s.replace(old,new,1)
ast.parse(s);p.write_text(s)
out=Path('.cache/day34-real/restart-renewal/service-stack-clock-fix.json')
out.write_text(json.dumps(dict(file=str(p),before_sha256=before,after_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
 scope='Forward only the existing normal-test clock preload and two exact origin keys to real Room children; unchanged role credential/endpoint allowlist',
 native_source_or_binaries_changed=False,deadlines_or_clock_rate_changed=False),indent=2)+'\n')
print(str(out))