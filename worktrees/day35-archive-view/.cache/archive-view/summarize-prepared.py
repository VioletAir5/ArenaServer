from pathlib import Path
import hashlib,json,re
c=Path(__file__).resolve().parent;r=c.parents[1]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
candidates=['ReplayArchiveView.candidate.cpp','ReplayArchive.candidate.cpp','ReplayArchive.candidate.h','ReplayArchiveDetail.candidate.h','ReplayExport.candidate.cpp','ReplayArchiveViewTest.candidate.cpp','tests-lobby-CMakeLists.candidate.txt']
red=json.loads((c/'normal-20261105-002519-red/meta.json').read_text())
actual={p:sha(r/p) for p in red['owned_before']}
summary={'stage':'cache-prepared-not-applied-not-built','actual_matches_first_red':actual==red['owned_before'],'candidates':{p:sha(c/p) for p in candidates},'new_tests':len(re.findall(r'TEST_F\(', (c/'ReplayArchiveViewTest.candidate.cpp').read_text())),'planned_phases':['old-candidate-fallback-precise-red','fixed-original7-green','all-registered102-green'],'baseline':'aa2c3b855edd466be59e82a6e9ba69b353c61ff9','root_cpu_window_required':True}
(c/'prepared-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))