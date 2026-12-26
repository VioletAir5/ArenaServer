from pathlib import Path
import os,json,hashlib
root=Path(__file__).resolve().parents[2]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
src=root/'services/lobby/src/RoomMigration.cpp';obj=root/'build/services/lobby/CMakeFiles/arena_lobby_migration.dir/src/RoomMigration.cpp.o'
a=json.loads((root/'.cache/archive-manifest/normal-20261104-222508-red/scope-audit.json').read_text())
red=next(x for x in a['compiled_tus'] if x['source'].endswith('/RoomMigration.cpp'))
assert sha(obj)==red['object_sha'];assert sha(src)=='4019fc1f7d1163889fde89c074de52013ba164fa8f076567f7a4674cabcee3a9'
diagnosis={'meaning':'Invalid source-to-object mapping, not candidate product RED: Copy-Item preserved old candidate mtime and make reused actual rejecting RED object. Raw failed output is preserved.','candidate_sha':sha(src),'reused_red_object_sha':sha(obj),'source_mtime':src.stat().st_mtime_ns,'object_mtime':obj.stat().st_mtime_ns,'ordinary_make_recompile_required':True}
(root/'.cache/archive-manifest/normal-20261104-222749-green/mapping-diagnosis.json').write_text(json.dumps(diagnosis,indent=2))
os.utime(src,None)
print(json.dumps({'source_bytes_unchanged':sha(src),'source_mtime_after':src.stat().st_mtime_ns,'object_sha_before':sha(obj)}))