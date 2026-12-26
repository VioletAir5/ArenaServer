from pathlib import Path
import hashlib
import json
import subprocess

root=Path(__file__).resolve().parents[2]
out=Path(__file__).resolve().parent
prior=root.parent/'day35-multiplex-rpc/.cache/normal-check'
parent='65995ee778db1bbb51ae25a3df292e403c434d25'
def read(p):return json.loads(Path(p).read_text())
def git(*a):return subprocess.check_output(['git',*a],cwd=root,text=True).strip()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert git('rev-parse','HEAD')==parent
assert not git('diff','--cached','--name-only')
current=sorted(set(git('diff','--name-only').splitlines()+git('ls-files','--others','--exclude-standard').splitlines()))
debug=read(out/'latest-debug.json')
assert sha(debug['evidence'])==debug['sha256']
tested=read(debug['evidence'])
r=read(out/'native-release-built.json')
assert tested['status']=='passed' and tested['parent']==r['parent']==parent
assert r['status']=='built_pending_commit'
assert tested['source_pins']=={f:sha(root/f) for f in current} and r['source_pins'].items()>=tested['source_pins'].items()
assert all(sha(root/f)==h for f,h in r['source_pins'].items())
assert all(sha(Path(r['view'])/f)==h for f,h in r['ELFs'].items())
assert 'CMAKE_BUILD_TYPE:STRING=Release' in (Path(r['view'])/'CMakeCache.txt').read_text()
tests=tested['cases']
assert (tests['mux']['count'],tests['lobby']['count'],tests['fixture']['count'])==(9,4,9)
assert tests['gateway']['count']>=5
preliminary=read(out/'preliminary-release.json')
assert sha(preliminary['evidence'])==preliminary['sha256']=='f9132b474ecef530add3c421ffc1180da0354d0672c80faa20de27831c2b4842'
pre=read(preliminary['evidence'])
small_path=out/'ordinary-production-mux-preflight-result.json'
assert sha(small_path)=='6f752bb27f05f8cba88efcc543607ad23503a20dc636827f921a1601fb97ab32'
small=read(small_path)
assert small['release_evidence_sha256']==preliminary['sha256'] and small['source_parent']==parent
assert small['gateway_mux']['replies']==small['lobby_mux']['completed']==6
assert small['postgres_cleaned'] and small['all_owned_services_exit_zero']
assert pre['ELFs']==r['ELFs'] and all(sha(root/f)==h for f,h in pre['source_pins'].items())
git('diff','--check')
git('add','--',*current)
git('diff','--cached','--check')
print(git('commit','-m','Route production RoomInput through a bounded opt-in mux lane'),flush=True)
head=git('rev-parse','HEAD')
assert not git('status','--porcelain')
r.update(status='passed',source_commit=head,verified_normal_tests=debug)
p=out/'native-release-evidence.json'
p.write_text(json.dumps(r,indent=2)+'\n')
(out/'latest-release.json').write_text(json.dumps({'evidence':str(p),'sha256':sha(p)},indent=2)+'\n')
small.update(source_commit=head,release_evidence_sha256=sha(p),
             preflight_report_sha256=sha(small_path),
             tested_pre_commit_release_sha256=preliminary['sha256'])
(out/'ordinary-production-mux-result.json').write_text(json.dumps(small,indent=2)+'\n')
previous=read(prior/'graph-preflight-multiplex-rpc-input.json')
assert previous['targetCommit']==parent
graph_sha=sha(prior/'graph-preflight-multiplex-rpc.json')
assert graph_sha=='0e9da209be690ee64ec18e0a6407745056d0982b3cf5fc7927c551b0eb9a56a0'
changes=[{'status':status,'path':path} for status,path in (row.split('\t') for row in
         git('diff','--name-status','--no-renames',previous['baselineCommit'],head).splitlines())]
supported=('.h','.cpp','.py')
previous.update(targetCommit=head,priorCommit=parent,priorReportSha256=graph_sha,
                trackedClean=True,operationDescription='Incremental graph after production opt-in RoomInput multiplex path',
                changedFiles=changes,freshFiles=[f for f in current if Path(f).suffix in supported],
                ordinaryValidation=debug,
                sourcePins={item['path']:sha(root/item['path']) for item in changes
                    if item['status']!='D' and Path(item['path']).suffix in supported})
(out/'graph-preflight-multiplex-live-input.json').write_text(json.dumps(previous,indent=2)+'\n')
print(head,flush=True)
