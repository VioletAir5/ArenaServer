from pathlib import Path
import json,hashlib,ast,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service/export-callers';green=cache/'green';cache.mkdir(exist_ok=True);sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();files=['tests/lobby/LobbyProcessIntegrationTest.py','tests/lobby/RoomMigrationProcessTest.py','tests/storage/PersistentGatewayTest.py','tests/room/FullJourneyIntegrationTest.py'];manifest={'status':'CACHE ONLY; no native; minimal known production Store path caller wiring','base':'a7ad80c86d31139e38e8412269bec49b0d3d00cb','files':{},'inherited_coverage':{'tests/lobby/RoomMigrationFaultTest.py':'inherits RoomMigrationProcessTest.Acceptance.export_and_check; no independent invocation','tests/runtime/ConfigDiscoveryIntegrationTest.py':'uses PersistentGatewayTest acceptance path; no independent exporter call','tests/lobby/ServiceRestartAcceptanceTest.py':'no exporter CLI call/argument; no change'},'unchanged_legacy_cpp':'ReplayArchiveViewTest.cpp passes explicit archive-dir in archive-head cases and intentionally omits it for no-head CLI tests; preserve both','scope_note':'Root scripts/ directory absent. Actual tests/ and tools/ searched; CMake only passes exporter executable, not state/archive directory. All changed callers use production ServiceStack default Lobby state/archives.'};patch=[]
for relative in files:
 source=root/relative;old=source.read_text();new=old
 if relative=='tests/lobby/LobbyProcessIntegrationTest.py':
  anchor="""        command=[str(self.args.replay_export),'--state-dir',str(self.cluster.root/'lobby-state'),
                 '--output-dir',str(directory)]""";replacement="""        state=self.cluster.root/'lobby-state'
        command=[str(self.args.replay_export),'--state-dir',str(state),
                 '--archive-dir',str(state/'archives'),'--output-dir',str(directory)]"""
 elif relative=='tests/lobby/RoomMigrationProcessTest.py':
  anchor="""        exported=subprocess.run([str(self.args.replay_export),'--state-dir',str(self.cluster.root/'lobby-state'),
            '--output-dir',str(output)],""";replacement="""        exported=subprocess.run([str(self.args.replay_export),'--state-dir',str(self.cluster.root/'lobby-state'),
            '--archive-dir',str(self.cluster.root/'lobby-state'/'archives'),'--output-dir',str(output)],"""
 elif relative=='tests/storage/PersistentGatewayTest.py':
  anchor="""            str(self.cluster.root/'lobby-state'), '--output-dir', str(directory)],""";replacement="""            str(self.cluster.root/'lobby-state'), '--archive-dir',
            str(self.cluster.root/'lobby-state'/'archives'), '--output-dir', str(directory)],"""
 else:
  anchor='''            [str(args.replay_export), "--state-dir", str(stack.cluster.root / "lobby-state"),
             "--output-dir", str(directory)],''';replacement='''            [str(args.replay_export), "--state-dir", str(stack.cluster.root / "lobby-state"),
             "--archive-dir", str(stack.cluster.root / "lobby-state" / "archives"),
             "--output-dir", str(directory)],'''
 assert old.count(anchor)==1,relative;new=old.replace(anchor,replacement,1);ast.parse(new);q=green/relative;q.parent.mkdir(parents=True,exist_ok=True);q.write_text(new);manifest['files'][relative]={'source_sha256':sha(source),'candidate_sha256':sha(q),'rationale':'real ArenaLobby default Store at exact known state/archives, exists even when no archive head yet; pass explicit capability, do not create/guess directory'};patch.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch));print(json.dumps({'cache_only':True,'files':list(manifest['files']),'no_product_or_cmake_changes':True,'native_not_run':True,'patch_bytes':(cache/'candidate.patch').stat().st_size},indent=2))