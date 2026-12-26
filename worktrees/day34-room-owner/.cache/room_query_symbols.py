from pathlib import Path
import subprocess,json,re
cmd=['nm','-C','--undefined-only','build/services/room/libarena_room_query.a'];r=subprocess.run(cmd,capture_output=True,text=True)
forbidden=[line for line in r.stdout.splitlines() if re.search(r'RoomRuntime::|RoomActor::|Clock::now|fdatasync|NativeServer',line)]
result={'command':cmd,'returncode':r.returncode,'undefined_symbols':r.stdout,'forbidden_runtime_symbols':forbidden,'passed':r.returncode==0 and not forbidden}
Path('.cache/room-query-acceptance/query-symbols.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))