#!/usr/bin/env python3
"""Freeze future committed AH implementation/test only. Never compile or run native."""
from pathlib import Path
import argparse,hashlib,json,re,subprocess
R=Path("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness");C=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=argparse.ArgumentParser();a.add_argument('--commit',required=True);a.add_argument('--ah-sha',required=True);a.add_argument('--test-sha',required=True);args=a.parse_args();P=C/'plan.json';plan=json.loads(P.read_text())
assert plan['target_commit'] is None,'already frozen'
assert re.fullmatch('[0-9a-f]{40}',args.commit)
assert all(re.fullmatch('[0-9a-f]{64}',v) for v in [args.ah_sha,args.test_sha])
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()==args.commit
assert not subprocess.check_output(['git','status','--porcelain'],cwd=R,text=True).strip()
delta=set(subprocess.check_output(['git','diff','--name-only',plan['base_commit'],args.commit],cwd=R,text=True).splitlines());assert delta==set(plan['allowed_source_delta']),delta
expected={plan['ah_source']:args.ah_sha,plan['ah_test']:args.test_sha}
for p,v in expected.items():assert sha(R/p)==v,p
baseline=subprocess.check_output(['git','show',plan['base_commit']+':'+plan['ah_source']],cwd=R)
assert hashlib.sha256(baseline).hexdigest()==plan['baseline_ah_source_sha'],'baseline AH differs from reused canonical AH Release source'
for p,v in plan['immutable_files'].items():assert sha(p)==v,p
for p,v in plan['prepared_files'].items():assert sha(C/p)==v,p
plan.update(target_commit=args.commit,expected_fix_source_sha=expected,phase='AH_FORMAL_RELEASE_EXACT_COMMITTED_SOURCE_FROZEN_NOT_BUILT_NOT_RUN',activation_proof={'clean':True,'exact_source_test_only_delta':sorted(delta),'no_header_change':True,'no_native':True})
P.write_text(json.dumps(plan,indent=2)+'\n');print(json.dumps({'phase':plan['phase'],'target_commit':args.commit,'plan_sha':sha(P),'cache':str(C)}),flush=True)
