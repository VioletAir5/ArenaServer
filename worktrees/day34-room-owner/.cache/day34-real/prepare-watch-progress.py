from pathlib import Path
p=Path('.cache/day34-real/watch-full.py');s=p.read_text();old="print(json.dumps(dict(utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),last=lines[-1].strip()[:280] if lines else '',processes=watch),indent=2))"
new="""migration_progress=None
progress=root/'build/tests/lobby/room-migration-process-report.progress.json'
if progress.exists() and progress.stat().st_mtime >= (out/'command.json').stat().st_mtime:
 try:migration_progress=json.loads(progress.read_text())
 except (OSError,json.JSONDecodeError):pass
failed=[x.strip()[:400] for x in lines if '***Failed' in x or '***Timeout' in x]
gates=[x.strip()[:400] for x in lines if any(n in x for n in ('FullJourneyProductionGateway','LobbyProcessAcceptance','RoomMigrationProcessAcceptance','RoomMigrationFaultAcceptance','ServiceRestartAcceptance')) and ('Passed' in x or '***' in x)]
print(json.dumps(dict(utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),last=lines[-1].strip()[:280] if lines else '',failed=failed,gates=gates,migration_progress=migration_progress,processes=watch),indent=2))"""
assert old in s;p.write_text(s.replace(old,new));compile(p.read_text(),str(p),'exec');print('lightweight monitor prepared')