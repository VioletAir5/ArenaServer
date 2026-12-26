from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
names=('arena_room_aggregate_tests','arena_room_service_recovery_tests','arena_lobby_codec_tests',
       'arena_lobby_authority_tests','arena_lobby_service_tests')
for name in names:
    result=subprocess.run([str(root/'build/tests/lobby'/name)],cwd=root,
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    (root/'.cache/agent-room-aggregate'/(name+'.log')).write_text(result.stdout)
    print(name,'exit',result.returncode)
    print(result.stdout[-7000:] if result.returncode else result.stdout[-700:])
    if result.returncode:raise SystemExit(result.returncode)
