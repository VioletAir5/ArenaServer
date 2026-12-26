from pathlib import Path
import hashlib,json,subprocess,tarfile,io,time
root=Path.cwd();base='3ace7e994c8b23d8d22314165ac4615ddee9283e';proposal=root/'.cache/day35-fairness/coalesced-pass-proposal';manifest=json.loads((proposal/'manifest.json').read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()==base
source=root/'services/lobby/src/RoomCoordinator.cpp';assert sha(source)==manifest['original_sha256']
candidate=proposal/'RoomCoordinator.candidate.cpp';assert sha(candidate)==manifest['candidate_sha256']=='e42b06efbd5afff04d37bcc2b246f1455f7acc9efad056aef67e921d553616c0'
archive=subprocess.check_output(['git','archive',base,'shared','services','domain','CMakeLists.txt','CMakePresets.json']);before={}
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
 for member in tar.getmembers():
  if not member.isfile():continue
  p=Path(member.name)
  if p.suffix not in ('.cpp','.cc','.c','.h','.hpp','.proto') and p.name not in ('CMakeLists.txt','CMakePresets.json'):continue
  data=tar.extractfile(member).read();assert (root/member.name).read_bytes()==data,'nonbaseline input '+member.name
  before[member.name]=hashlib.sha256(data).hexdigest()
source.write_bytes(candidate.read_bytes())
subprocess.run(['clang-format-14','-style=file:/home/wzt/ArenaServer/.clang-format','-i',str(source)],check=True)
actual=sha(source);assert actual==manifest['candidate_sha256'],'clang14 output differs from reviewed candidate'
after={name:sha(root/name) for name in before};changed=[name for name in before if before[name]!=after[name]];assert changed==['services/lobby/src/RoomCoordinator.cpp'],changed
out=root/'.cache/day35-integration'/('co-apply-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
(out/'manifest.json').write_text(json.dumps(dict(base=base,source_hashes_before=before,source_hashes_after=after,changed=changed,candidate_sha256=actual,formatter='clang-format14; /home/wzt/ArenaServer/.clang-format',post_badalloc_precise_injection='not yet performed; validation gap'),indent=2)+'\n')
check=subprocess.run(['git','diff','--check'],capture_output=True,text=True);assert check.returncode==0,check.stdout+check.stderr
(out/'applied.patch').write_bytes(subprocess.check_output(['git','diff','--','services/lobby/src/RoomCoordinator.cpp']))
print(json.dumps(dict(stage='approved candidate applied and clang14 verified',source_sha256=actual,changed=changed,evidence=str(out))),flush=True)
