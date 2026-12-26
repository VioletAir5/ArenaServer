from pathlib import Path
import json,hashlib,subprocess
root=Path.cwd();out=root/'.cache/day35-integration/normal-20261104-214925';e=json.loads((out/'evidence.json').read_text())
a=e['artifacts_before_tests'];b=e['artifacts_after_smoke'];co=root/'services/lobby/src/RoomCoordinator.cpp'
summary=dict(out=str(out),accepted=e['accepted'],stage=e['stage'],passed_tests=e['passed_tests'],source_commit=e['source_commit'],co_actual_sha256=hashlib.sha256(co.read_bytes()).hexdigest(),sources_unchanged=e['sources_unchanged'],artifacts_stable_after_ctest=e['artifacts_stable_after_ctest'],artifacts_stable_after_smoke=e['artifacts_stable_after_smoke'],artifact_counts=dict(binaries=len(a['binaries']),libraries=len(a['libraries']),generated_headers=len(a['generated_headers'])),build=e['build'],ctest=e['ctest'],process_smoke=e['process_smoke'],normal_build_configuration=e['normal_build_configuration'],post_badalloc_fallback='Precise post allocation-failure injection not yet performed; validation gap',after_component='not executed')
assert summary['co_actual_sha256']=='e42b06efbd5afff04d37bcc2b246f1455f7acc9efad056aef67e921d553616c0'
diff=subprocess.run(['git','diff','--check'],text=True,capture_output=True);assert diff.returncode==0,diff.stdout+diff.stderr
summary['diff_check_pass']=True;summary['git_status']=subprocess.check_output(['git','status','--short'],text=True)
(out/'co-final-summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2))
