from pathlib import Path
import subprocess
import sys
root=Path('/home/wzt/ArenaServer')
mode=sys.argv[1] if len(sys.argv)>1 else 'debug'
if mode=='debug':
    commands=[['cmake','--build','build','-j','4'],['ctest','--test-dir','build','-E','Performance','--output-on-failure','-j','4']]
else:
    commands=[['cmake','--build','build-release','-j','4'],['ctest','--test-dir','build-release','-R','MessageDispatch|PersistentStorage|OnlineProtocol|OnlineRegistry|MatchQueue|RoomService|FullJourney|RoomTransport|OnlinePresence|MatchmakingTransport|AccountLoginTransport','--output-on-failure','-j','4']]
path=root/'build'/('day29-'+mode+'-acceptance.log')
with path.open('w') as log:
    for command in commands:
        print('Running '+ ' '.join(command),flush=True)
        result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT)
        log.flush()
        if result.returncode:
            print(path.read_text()[-18000:])
            raise SystemExit(result.returncode)
print(path.read_text()[-6500:])