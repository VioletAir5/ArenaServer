from pathlib import Path
import hashlib
import json
import subprocess

main=Path('/home/wzt/ArenaServer')
root=main/'.cache/worktrees/day35-multiplex-rpc'
out=root/'.cache/normal-check'
prev=root.parent/'day35-multiplex-transport/.cache/normal-check'
parent='9dc3e902e68ec01fbd602d79d28a2cc087cf5041'
files = ['services/lobby/CMakeLists.txt', 'services/lobby/app/main.cpp', 'services/lobby/include/lobby/LobbyRpcHandlers.h', 'services/lobby/src/LobbyRpcHandlers.cpp', 'shared/CMakeLists.txt', 'shared/include/rpc/MultiplexedChannel.h', 'shared/include/rpc/MultiplexedClient.h', 'shared/include/rpc/MultiplexedServer.h', 'shared/src/rpc/Client.cpp', 'shared/src/rpc/MultiplexFrame.h', 'shared/src/rpc/MultiplexedChannel.cpp', 'shared/src/rpc/MultiplexedClient.cpp', 'shared/src/rpc/MultiplexedServer.cpp', 'shared/src/rpc/RequestContract.cpp', 'shared/src/rpc/RequestContract.h', 'shared/src/rpc/Server.cpp', 'tests/lobby/LobbyServiceTest.cpp', 'tests/shared/rpc/CMakeLists.txt', 'tests/shared/rpc/MultiplexWireTest.cpp', 'tests/shared/rpc/MultiplexedRpcTest.cpp']

def read(p):return json.loads(Path(p).read_text())
def git(*a):return subprocess.check_output(['git',*a],cwd=root,text=True).strip()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert git('rev-parse','HEAD')==parent
assert not git('diff','--cached','--name-only')
current=set(git('diff','--name-only').splitlines()+git('ls-files','--others','--exclude-standard').splitlines())
assert current==set(files)
debug=read(out/'latest-debug.json')
asan=read(out/'latest-asan.json')
assert sha(debug['evidence'])==debug['sha256']=='9288d793ffc2e6a350140f9c7449bd4d34f97ec90606091322c2d11ac38884aa'
assert sha(asan['evidence'])==asan['sha256']
d=read(debug['evidence']);a=read(asan['evidence'])
assert d['status']==a['status']=='passed'
assert d['parent']==a['parent']==parent
assert d['source_pins']==a['source_pins']=={f:sha(root/f) for f in files}
assert {k:v['count'] for k,v in d['cases'].items()}=={'mux':9,'server':5,'client':1,'lobby':4}
assert {key:entry['count'] for key,entry in a['cases'].items()}=={'mux':9,'lobby':1}
assert a['leak_detection']
repeat=out/'ordinary-repeats.json'
assert sha(repeat)=='b446cb571ef74ff35a02d09176866aee5d4c0e61ed1a6c262be92a64dd052a3c'
rr=read(repeat)
assert rr['status']=='passed' and rr['base']==debug
assert {entry['kind']:entry['repetitions'] for entry in rr['repeats']}=={'native':15,'durable':3}
assert all(sha(entry['log'])==entry['sha256'] for entry in rr['repeats'])
old=git('show',parent+':services/lobby/app/main.cpp')
a_old=old.index('[weakService](auto request, auto context, auto complete)',old.index('"lobby.execute",'))
old_handler=old[a_old:old.index('\n    );',a_old)].strip()
production=(root/'services/lobby/src/LobbyRpcHandlers.cpp').read_text()
a_new=production.index('[weakService]')
new_handler=production[a_new:production.rindex('};')+1].strip()
assert ''.join(old_handler.split())==''.join(new_handler.split()),'typed unary handler drift'
subs=[f for f in files if Path(f).suffix in ('.cpp','.h')]
for f in sorted(set(subs).intersection(git('ls-files','--others','--exclude-standard').splitlines())):
    p=root/f
    subprocess.run(['clang-format',f'--style=file:{main/".clang-format"}',
                    '--dry-run','--Werror',str(p)],check=True)
git('diff','--check')
git('add','--',*files)
git('diff','--cached','--check')
print(git('commit','-m','Handle authenticated logical calls on multiplexed RPC'),flush=True)
head=git('rev-parse','HEAD')
assert not git('status','--porcelain')
assert all(sha(root/f)==d['source_pins'][f] for f in files)
prev_input=read(prev/'graph-preflight-multiplex-transport-input.json')
assert prev_input['targetCommit']==parent
prior_sha=sha(prev/'graph-preflight-multiplex-transport.json')
assert prior_sha=='52a2c1cdaa78385d914a58b5dfbeb4772ac5ace9d8080fd6926abb68aafca8f7'
changes=[{'status': status,'path': path} for status,path in
         (line.split('\t') for line in
          git('diff','--name-status','--no-renames',prev_input['baselineCommit'],head).splitlines())]
prev_input.update(targetCommit=head,priorCommit=parent,priorReportSha256=prior_sha,
            trackedClean=True,operationDescription='Incremental graph after native multiplex request lifecycle and Lobby durable proof',
            changedFiles=changes,freshFiles=subs,ordinaryValidation=debug,addressValidation=asan,
            sourcePins={item['path']:sha(root/item['path']) for item in changes
            if item['status']!='D' and Path(item['path']).suffix in ('.h','.cpp','.py')})
(out/'graph-preflight-multiplex-transport-input.json').write_text(json.dumps(prev_input,indent=2)+'\n')
print(head,flush=True)
