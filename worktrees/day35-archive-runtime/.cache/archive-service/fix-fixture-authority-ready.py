from pathlib import Path
import json,hashlib,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';rel='tests/lobby/LobbyServiceTest.cpp';actual=root/rel;p=green/rel;old=p.read_text();assert actual.read_text()==old
failed=cache/'verification-20261105-232706';(failed/'fixture-before-fix.cpp').write_text(old)
assert old.count('    EXPECT_FALSE(stopping.authority.stopping);')==1
new=old.replace('    EXPECT_FALSE(stopping.authority.stopping);','''    // Authority.stop() synchronously clears ready under its stats mutex.
    EXPECT_TRUE(stopping.authority.ready);''',1)
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(actual)],input=new.encode(),capture_output=True,check=True).stdout
p.write_bytes(formatted);actual.write_bytes(formatted);m=json.loads((cache/'manifest.json').read_text());m['files'][rel]['green_sha256']=hashlib.sha256(formatted).hexdigest();(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n')
original=cache/'original';patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((green/relative).read_bytes()).hexdigest()==item['green_sha256']
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['green_sha256']
 patch.extend(difflib.unified_diff((original/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'candidate.patch').write_text(''.join(patch));r=json.loads((cache/'review.json').read_text());r['fixture_compile_correction']='Authority Stats has no stopping field; held-manifest uses ready=true, which public stop clears synchronously under same mutex. Journal notclosed/pending/fulldrain assertions retained. Failed firstbuild is setup/compile failure, not runtime RED.';r['candidate_sha256']={p:x['green_sha256'] for p,x in m['files'].items()};(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n');proof={'classification':'FIXTURE COMPILE ERROR, NOT PRODUCT RED','original_failed_run':str(failed),'before_sha256':hashlib.sha256(old.encode()).hexdigest(),'after_sha256':m['files'][rel]['green_sha256'],'source_rationale':'LobbyAuthority.cpp3899-3908 stop clears counts.ready synchronously; stats3940 uses same mutex; initialized held-manifest owner has no ready-reset path','format14':True,'case_count_and_timeouts_unchanged':True};(cache/'fixture-compile-correction.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof,indent=2))