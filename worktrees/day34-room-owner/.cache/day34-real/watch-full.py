from pathlib import Path
import os,json,time
root=Path.cwd();out=root/'.cache/day34-real/normal-full-20261104-133258';lines=(out/'ctest.log').read_text(errors='replace').splitlines();watch=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  args=(p/'cmdline').read_bytes().split(b'\0');binary=args[0].decode(errors='replace')
  if not binary.startswith(str(root/'build')):continue
  stat=(p/'stat').read_text().rsplit(')',1)[1].split();status=dict(x.split(':',1) for x in (p/'status').read_text().splitlines() if ':' in x);name=Path(binary).name
  watch.append(dict(pid=int(p.name),binary=name,state=stat[0],cpu_seconds=(int(stat[11])+int(stat[12]))/os.sysconf('SC_CLK_TCK'),rss=status.get('VmRSS','').strip(),rss_peak=status.get('VmHWM','').strip(),fds=len(list((p/'fd').iterdir()))))
 except (OSError,IndexError):pass
migration_progress=None
progress=root/'build/tests/lobby/room-migration-process-report.progress.json'
if progress.exists() and progress.stat().st_mtime >= (out/'command.json').stat().st_mtime:
 try:migration_progress=json.loads(progress.read_text())
 except (OSError,json.JSONDecodeError):pass
failed=[x.strip()[:400] for x in lines if '***Failed' in x or '***Timeout' in x]
gates=[x.strip()[:400] for x in lines if any(n in x for n in ('FullJourneyProductionGateway','LobbyProcessAcceptance','RoomMigrationProcessAcceptance','RoomMigrationFaultAcceptance','ServiceRestartAcceptance')) and ('Passed' in x or '***' in x)]
print(json.dumps(dict(utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),last=lines[-1].strip()[:280] if lines else '',failed=failed,gates=gates,migration_progress=migration_progress,processes=watch),indent=2))