from pathlib import Path
import json,hashlib,ast,re,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-receipt-summary');cache=root/'.cache/receipt-summary';manifest=json.loads((cache/'source-manifest.json').read_text());sha=lambda b:hashlib.sha256(b).hexdigest()
# Reuse the already reviewed C++ test-body scanner, not its filesystem driver.
scan=ast.parse(Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/freeze-publication-wake.py').read_text());exec(compile(ast.Module(body=[n for n in scan.body if isinstance(n,ast.FunctionDef) and n.name in ['body','tests']],type_ignores=[]),'reviewed_body_scanner','exec'))
manifest['after']={};manifest['old_test_bodies']={}
for name in manifest['before']:
 p=root/name;b=p.read_bytes();manifest['after'][name]=sha(b);target=cache/'green'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b)
 if name.startswith('tests/'):
  old=tests((cache/'before'/name).read_text());new=tests(b.decode());assert all(new.get(k)==v for k,v in old.items()),name
  manifest['old_test_bodies'][name]={'byte_identical':len(old),'added':[k for k in new if k not in old]}
co='services/lobby/src/RoomCoordinator.cpp';old=(cache/'before'/co).read_text();new=(root/co).read_text();signature='void requestPass() noexcept';assert body(old,old.index('{',old.index(signature)))==body(new,new.index('{',new.index(signature)))
manifest['requestPass_body_byte_identical']=True
manifest['status']='ISOLATED_FIVE_FILE_READY_FOR_REVIEW_NOT_COMPILED_NOT_RUN'
manifest['fields']={'RoomDirectory.weakRecord':'weak_ptr<constRoomRouteRecord>, direct record control-block, not alias Directory/Snapshot','WorkView.ReceiptMemo':'RoomIdentity + weak Record + int64 evaluatedAt + bool expired + optional<int64> nextFuture','WorkView.receipts':'sorted vector, <=current roomImages entries, reuse via linear merge from previous complete view','validity':'both owner_before false + now>=evaluatedAt + optional future absent or now<future','ownership':'only one route.lock temporary in build iteration; no strong record/Directory/Snapshot in memo'}
manifest['format']='clang-format14 + main project style on all new/modified code. Legacy baseline RoomDirectory/Migration test formatting preserved to avoid unrelated churn and retain all old test bodies byte-identical.'
manifest['remaining_verification']=['No native build/test/profile/SAN yet; expected registration count is source-only until actual inventory.','Actual performance reuse count and new allocator failure have not been measured. Existing actual27receipt-scan samples remain performanceRED source evidence, not a future speedup claim.','No forced raw-address reuse or dedicated INT64_MAX production RPC fixture; code uses weak owner_before and optional future, existing invariants retained.']
(cache/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');(cache/'task.diff').write_text(subprocess.check_output(['git','diff','--']+list(manifest['before']),cwd=root,text=True));subprocess.run(['git','diff','--check'],cwd=root,check=True)
assert set(subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines())==set(manifest['before'])
print(json.dumps(manifest,indent=2));print('MANIFEST_SHA',sha((cache/'source-manifest.json').read_bytes()))