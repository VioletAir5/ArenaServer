from pathlib import Path
import difflib,hashlib,json
root=Path.cwd();cache=root/'.cache/day35-fairness'
original=cache/'current-native-baseline-20261104-201532/native-baseline.cpp'
s=original.read_text()
s=s.replace('#include <unistd.h>','#include <unistd.h>\n#include <sys/prctl.h>\n#include <cstdio>')
s=s.replace('int main(int argc,char** argv){','int main(int argc,char** argv){\n if(prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY,0,0,0)!=0){perror("diagnostic fixture prctl");return 70;}')
s=s.replace('auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;std::size_t requests=0;','auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;auto debugDue=Mono::now()+1s;std::size_t requests=0;')
old='while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();if(now>=due){authority->requestTick();coordinator->wake();++requests;due+=50ms;}io.restart();io.run_for(5ms);}'
new='while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();if(now>=due){authority->requestTick();coordinator->wake();++requests;due+=50ms;}if(now>=debugDue){std::cout<<"[DEBUG-day35-profile] mono_ns="<<monoNanos()<<std::endl;debugState();sample("warmup_1s");debugDue=now+1s;}io.restart();io.run_for(5ms);}'
assert s.count(old)==1;s=s.replace(old,new)
out=cache/'current69-profile-prepared';out.mkdir(exist_ok=True)
(out/'native-profile.cpp').write_text(s)
(out/'harness-only.patch').write_text(''.join(difflib.unified_diff(original.read_text().splitlines(True),s.splitlines(True),fromfile=str(original),tofile='native-profile.cpp')))
(out/'prepare-manifest.json').write_text(json.dumps(dict(base='69a3d2551a4b113aab8e0ccb17707f8c6acd4e89',source_original=str(original),original_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),profile_sha256=hashlib.sha256(s.encode()).hexdigest(),diagnostic_only=True,changes=['owned-fixture PR_SET_PTRACER_ANY only','one monotonic debugState/sample per real second during the same unextended45s warmup'],not_executed=True),indent=2)+'\n')
print(str(out))
