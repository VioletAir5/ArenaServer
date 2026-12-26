from pathlib import Path
import json,hashlib,subprocess,datetime
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');logs=root/'.cache/day34-migration'
def run(args):return subprocess.run(args,cwd=root,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True).stdout
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
proof=json.loads((logs/'final-green.json').read_text())
assert proof['allPassed'] and proof['totalTests']==88 and proof['buildExitCode']==0 and proof['sourceUnchangedAcrossBuildAndTests']
for file,digest in proof['sourceSha256'].items():assert sha(root/file)==digest,file
for item in proof['results']:
    assert item['exitCode']==0 and item['passed'] and item['binaryUnchanged']
    assert int(item['gtest']['tests'])==item['expectedTests']
    assert int(item['gtest']['disabled'])==0
    assert sha(root/'build/tests/lobby'/item['target'])==item['binarySha256']
assert run(['git','branch','--show-current']).strip()=='codex/day34-room-owner'
assert run(['git','rev-parse','HEAD']).strip()==proof['sourceBaseline']
assert not run(['git','diff','--cached','--name-only']).strip()
files=sorted([*proof['sourceSha256'],'services/lobby/README.md'])
run(['git','add','--',*files]);assert sorted(run(['git','diff','--cached','--name-only']).splitlines())==files
run(['git','diff','--cached','--check'])
(logs/'final-task.diff').write_text(run(['git','diff','--cached','--binary']))
(logs/'final-task-stat.txt').write_text(run(['git','diff','--cached','--stat']))
message=logs/'commit-message.txt'
message.write_text('feat(lobby): add durable room handoff foundations\n\n'
    'Add quiescent per-room aggregates, a bounded route/epoch/inbox handoff\n'
    'model, and atomic versioned journal checkpoints without raising capacity.\n'
    'Keep publication behind the existing single-writer CAS and real sync ACK.\n\n'
    'This checkpoint does not wire production Room workers or claim the real\n'
    '1000-room migration gate. Document the remaining integration boundary.\n\n'
    'Validation: 88 focused tests, 12 C++ formatter checks, and diff checks.\n')
output=run(['git','commit','-F',str(message)]);print(output)
head=run(['git','rev-parse','HEAD']).strip()
for file,digest in proof['sourceSha256'].items():
    data=subprocess.check_output(['git','show',head+':'+file],cwd=root)
    assert hashlib.sha256(data).hexdigest()==digest,file
status=run(['git','status','--short']);assert not status.strip(),status
report=dict(status='committed',sourceCommit=head,baseCommit=proof['sourceBaseline'],branch='codex/day34-room-owner',files=files,focusedTests=88,normalAcceptanceOnly=True,proofSha256=sha(logs/'final-green.json'),sourceMatchesTestedManifest=True,workingTreeClean=True,pushed=False,day34Acceptance='incomplete; real Room RPC/owner/routing/migration gate still pending',graphStatus='MAIN graph updated at b519; branch source graph uninitialized until requested or main integration')
(logs/'commit-evidence.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report))
