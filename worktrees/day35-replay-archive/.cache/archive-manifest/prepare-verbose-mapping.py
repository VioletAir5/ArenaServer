from pathlib import Path
import hashlib,json,os
root=Path(__file__).resolve().parents[2]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
old=root/'.cache/archive-slice'
red=json.loads((old/'normal-20261104-211933-red/scope-audit.json').read_text())
fixed=json.loads((old/'normal-20261104-213541-green/scope-audit.json').read_text())
final=json.loads((old/'normal-20261104-213847-green/scope-audit.json').read_text())
def tu(a):return next(v for v in a['translation_units'] if v['source'].endswith('/ReplayArchiveStore.cpp'))
r,f,l=tu(red),tu(fixed),tu(final)
assert r['object_sha256']!=f['object_sha256'] if 'object_sha256' in r else r['object_sha']!=f['object_sha']
assert f['object_sha']==l['object_sha']
proof={'red_source_sha':r['source_sha'],'red_object_sha':r['object_sha'],'e68_source_sha':f['source_sha'],'e68_object_sha':f['object_sha'],'final19_object_same_as_compiled_e68':f['object_sha']==l['object_sha'],'compilation_summary_line_present':'Building CXX object services/lobby/CMakeFiles/arena_lobby_replay_store.dir/src/ReplayArchiveStore.cpp.o' in (old/'normal-20261104-213541-green/build.log').read_text(),'actual_compiler_command_from_compile_commands':f['command'],'prior_log_boundary':'prior nonverbose log has actual CXX compile summary; final rerun below records actual full compiler -c invocation'}
assert proof['compilation_summary_line_present'];assert proof['e68_source_sha']=='e68af823fb2f0f3f7a2b88f8d41921d978820a217f1778de4f6aba4f6c2a66be'
paths=[root/'services/lobby/src/RoomDirectory.cpp',root/'services/lobby/src/RoomMigration.cpp',root/'tests/lobby/RoomArchiveMigrationTest.cpp',root/'services/lobby/src/ReplayArchiveStore.cpp',root/'build/services/lobby/generated/lobby_state.pb.cc']
force=[]
for p in paths:
 assert p.is_file(),p
 force.append({'source':str(p),'sha_before':sha(p),'mtime_before':p.stat().st_mtime_ns});os.utime(p,None);assert sha(p)==force[-1]['sha_before']
proof['force_verbose_sources']=force
(root/'.cache/archive-manifest/verbose-source-mapping-input.json').write_text(json.dumps(proof,indent=2))
print(json.dumps(proof,indent=2))