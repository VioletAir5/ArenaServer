from pathlib import Path
p=Path('.cache/day34-real/run-normal-full.py');s=p.read_text()
old="expected={t['name'] for t in inv['tests']};(out/'inventory.json').write_text(json.dumps(inv,indent=2)+'\\n')"
new="""expected={t['name'] for t in inv['tests']};(out/'inventory.json').write_text(json.dumps(inv,indent=2)+'\\n')
required={'InternalRpcBoundary','PersistentGatewayJourney','PostgresDeadlineCancellation','RuntimeConfigDiscovery','RuntimeConfigParity','RuntimeConfigPython','ServiceRpcMetadata','StorageRpcAcceptance','RoomMigrationProcessAcceptance','RoomMigrationFaultAcceptance','ServiceRestartAcceptance','FullJourneyProductionGateway','LobbyProcessAcceptance'}
cache=(root/'build/CMakeCache.txt').read_text();required_options=['ARENA_ENABLE_RPC_TESTS:BOOL=ON','ARENA_ENABLE_POSTGRES_TESTS:BOOL=ON','ARENA_ENABLE_UBSAN:BOOL=ON','CMAKE_BUILD_TYPE:STRING=Debug']
disabled=[t['name'] for t in inv['tests'] if any(p['name']=='DISABLED' and p['value'] for p in t.get('properties',[]))]
if len(inv['tests']) != 1059 or not required <= expected or disabled or any(line not in cache.splitlines() for line in required_options):
 raise SystemExit('normal gate inventory/configuration mismatch: '+json.dumps(dict(count=len(inv['tests']),missing=sorted(required-expected),disabled=disabled)))
def binaries():
 paths={root/'build'/n for n in ['services/auth/ArenaAuth','services/lobby/ArenaLobby','services/room/worker/ArenaRoom','services/gateway/app/ArenaServer','services/room/arena_replay','services/lobby/arena_replay_export','tests/shared/clock/libarena_test_clock.so','shared/generated/rpc.desc','services/lobby/generated/lobby-private.desc']}
 paths.update(Path(t['command'][0]) for t in inv['tests'] if t.get('command') and str(t['command'][0]).startswith(str(root/'build')))
 return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths) if p.is_file()}
binary_before=binaries()"""
assert old in s;s=s.replace(old,new)
s=s.replace("after=manifest();failed=", "binary_after=binaries();after=manifest();failed=")
s=s.replace("and not failed and before==after,exit_code", "and not failed and before==after and binary_before==binary_after,normal_options=required_options,disabled=disabled,binaries_unchanged=binary_before==binary_after,binary_hashes=binary_before,exit_code")
s=s.replace("('source_hashes','report_sha256')", "('source_hashes','report_sha256','binary_hashes')")
p.write_text(s)
compile(s,str(p),'exec')
print('full1059 guard prepared; not executed')