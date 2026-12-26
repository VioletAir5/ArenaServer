from pathlib import Path
import hashlib
import json
import subprocess

main=Path('/home/wzt/ArenaServer')
root=main/'.cache/worktrees/day35-multiplex-transport'
out=root/'.cache/normal-check'
prev=root.parent/'day35-input-capacity/.cache/normal-check'
parent='d349d60e3abc203b8dc75f26e02305bcf7c1f9de'
files=sorted(('shared/CMakeLists.txt',
              'shared/include/rpc/MultiplexedChannel.h',
              'shared/include/security/SecureErase.h',
              'shared/src/rpc/MultiplexFrame.h',
              'shared/src/rpc/MultiplexedChannel.cpp',
              'tests/shared/rpc/CMakeLists.txt',
              'tests/shared/rpc/MultiplexWireTest.cpp',
              'tests/shared/rpc/MultiplexedChannelTest.cpp'))
def read(p):return json.loads(Path(p).read_text())
def git(*a):return subprocess.check_output(['git',*a],cwd=root,text=True).strip()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert git('rev-parse','HEAD')==parent
assert not git('diff','--cached','--name-only')
current=set(git('diff','--name-only').splitlines()+git('ls-files','--others','--exclude-standard').splitlines())
assert current==set(files)
debug=read(out/'latest-debug.json')
asan=read(out/'latest-asan.json')
assert sha(debug['evidence'])==debug['sha256']=='ca0ec8c574e58c6c24a016ecae6f3af2acea3b86b4ede155ed5061d1b355c0a6'
assert sha(asan['evidence'])==asan['sha256']
d=read(debug['evidence']);a=read(asan['evidence'])
assert d['status']==a['status']=='passed'
assert d['parent']==a['parent']==parent
assert d['source_pins']==a['source_pins']=={f:sha(root/f) for f in files}
assert {k:v['count'] for k,v in d['cases'].items()}=={'mux':6,'server':5,'client':1}
assert d['final_ubsan']['concurrency_repeats']==20 and a['cases']==6 and a['leak_detection']
subs=[f for f in files if Path(f).suffix in ('.cpp','.h')]
for f in subs:
    p=root/f
    subprocess.run(['clang-format',f'--style=file:{main/".clang-format"}',
                    '--dry-run','--Werror',str(p)],check=True)
git('diff','--check')
git('add','--',*files)
git('diff','--cached','--check')
print(git('commit','-m','Add bounded multiplexed RPC channel transport'),flush=True)
head=git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(sha(root/f)==d['source_pins'][f] for f in files)
prev_input=read(prev/'graph-preflight-input-capacity-input.json')
assert prev_input['targetCommit']==parent
prior_sha=sha(prev/'graph-preflight-input-capacity.json')
assert prior_sha=='eaa2cd882c8379ddc5eea3df55478e70e1d6ec0371f24dc8aa1d1dcd89b52260'
changes=[{'status': status,'path': path} for status,path in
         (line.split('\t') for line in
          git('diff','--name-status','--no-renames',prev_input['baselineCommit'],head).splitlines())]
prev_input.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
            trackedClean=True,operationDescription='Incremental graph after bounded multiplex TCP channel transport',
            changedFiles=changes,freshFiles=subs,ordinaryValidation=debug,addressValidation=asan,
            sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status']!='D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-multiplex-transport-input.json').write_text(json.dumps(prev_input,indent=2)+'\n')
print(head,flush=True)
