from pathlib import Path
import sys,hashlib,json
root=Path(__file__).resolve().parents[2];cache=Path(__file__).resolve().parent
mode=sys.argv[1]
assert mode in ['fallback-red','fixed']
files={'ReplayArchive.candidate.h':'services/lobby/include/lobby/ReplayArchive.h','ReplayArchive.candidate.cpp':'services/lobby/src/ReplayArchive.cpp','ReplayArchiveDetail.candidate.h':'services/lobby/src/ReplayArchiveDetail.h','ReplayArchiveView.candidate.cpp':'services/lobby/src/ReplayArchiveView.cpp','ReplayExport.candidate.cpp':'services/lobby/tools/ReplayExport.cpp','ReplayArchiveViewTest.candidate.cpp':'tests/lobby/ReplayArchiveViewTest.cpp','tests-lobby-CMakeLists.candidate.txt':'tests/lobby/CMakeLists.txt'}
if mode=='fallback-red':files['ReplayArchiveView.pre-fallback-review.cpp']=files.pop('ReplayArchiveView.candidate.cpp')
manifest=[]
for source,target in files.items():
 data=(cache/source).read_bytes()
 (root/target).write_bytes(data)
 manifest.append({'candidate':source,'actual':target,'sha256':hashlib.sha256(data).hexdigest()})
(cache/('applied-'+mode+'.json')).write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest,indent=2))