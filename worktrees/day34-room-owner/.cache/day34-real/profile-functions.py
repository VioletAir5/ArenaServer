from pathlib import Path
import subprocess,re,json
root=Path.cwd();out=sorted((root/'.cache/day34-real').glob('lobby-profile-*'))[-1]
need=('LobbyAuthority::State::freeze','LobbyAuthority::State::working','LobbyAuthority::State::transact','RoomMigration::plan','RoomMigration::publish','AtomicJournal::State::','RoomCoordinator::State::pass','RoomCoordinator::State::cleanup','RoomCoordinator::State::schedule','validMetadata')
rows=[]
for data in sorted(out.glob('*.data')):
 r=subprocess.run(['perf','report','--stdio','--children','-g','none','--sort','symbol','--percent-limit','0.5','-i',str(data)],capture_output=True,text=True,timeout=20)
 demangled=subprocess.run(['c++filt','-n'],input=r.stdout,capture_output=True,text=True,timeout=10).stdout
 dest=data.with_suffix('.aggregate.txt');dest.write_text(demangled+r.stderr)
 selected=[]
 for line in demangled.splitlines():
  m=re.match(r'\s*([0-9.]+)%\s+([0-9.]+)%\s+\[.\]\s+(.*)',line)
  if m and any(n in m[3] for n in need):selected.append(dict(children=float(m[1]),self=float(m[2]),symbol=m[3].strip()[:240]))
 selected.sort(key=lambda x:-x['children']);rows.append(dict(data=data.name,selected=selected[:12]))
print(json.dumps(rows,indent=2),flush=True)
(out/'aggregate-selected.json').write_text(json.dumps(rows,indent=2)+'\n')