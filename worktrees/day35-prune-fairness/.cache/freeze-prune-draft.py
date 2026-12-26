from pathlib import Path
import ast,difflib,hashlib,json,re,subprocess
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-prune-fairness');c=r/'.cache/prune-fairness';sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();m=json.loads((c/'source-manifest.json').read_text());co=r/'services/lobby/src/RoomCoordinator.cpp';s=co.read_text();old='''            if (expired)
                next->items.push_back({id, WorkKind::Prune, {}});
            // Pruning and Data own independent loans.''';new='''            if (expired)
            {
                next->items.push_back({id, WorkKind::Prune, {}});
            }
            // Pruning and Data own independent loans.''';assert s.count(old)==1;co.write_text(s.replace(old,new,1));subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','-i',str(co)],check=True)
scan=ast.parse(Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/freeze-publication-wake.py').read_text());exec(compile(ast.Module(body=[x for x in scan.body if isinstance(x,ast.FunctionDef) and x.name in ['body','tests']],type_ignores=[]),'reviewed_body_scanner','exec'))
test='tests/lobby/RoomCoordinatorTest.cpp';before=tests((c/'before'/test).read_text());after=tests((r/test).read_text());changed=[k for k,v in before.items() if after.get(k)!=v];assert changed==['RoomCoordinator,ReceiptMemoRechecksMixedExpiryAndRollbackBeforeData'];assert len(before)==32 and len(after)==33
s=co.read_text();needle='''            if (expired)
            {
                next->items.push_back({id, WorkKind::Prune, {}});
            }
''';replacement='''            if (expired)
            {
                next->items.push_back({id, WorkKind::Prune, {}});
                continue;
            }
''';assert s.count(needle)==1;red=s.replace(needle,replacement,1);(c/'RoomCoordinator.prune-hides-data.reference.cpp').write_text(red);(c/'reference-only.diff').write_text(''.join(difflib.unified_diff(s.splitlines(True),red.splitlines(True),fromfile='GREEN',tofile='REFERENCE-prune-continue')))
oldco=(c/'before/services/lobby/src/RoomCoordinator.cpp').read_text()
for sig in ['bool sameBase(','bool sameHandoff(','void requestPass() noexcept']:
 assert body(oldco,oldco.index('{',oldco.index(sig)))==body(s,s.index('{',s.index(sig))),sig
for name in m['before']:
 target=c/'green'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((r/name).read_bytes())
m.update(status='ISOLATED_TWO_FILE_REVIEW_READY_NO_BUILD_NO_TEST',after={name:sha(r/name) for name in m['before']},legacy_test_bodies={'old_count':32,'new_total':33,'unchanged_byte_exact':31,'legitimately_changed':changed,'new_tests':[k for k in after if k not in before]},fences_byte_exact=['sameBase','sameHandoff','requestPass'],old_mixed_expiry_adjustment='No actualTick during expiry observations, then actualTick afterrollback whileControlheld. Original receipt/revision/image/pending/owner/epoch/rejected assertions retained. The old pre-Tick setup ASSERT+wait is deliberately removed because now-Tick eligibility would contradict those observations.',reference={'path':str(c/'RoomCoordinator.prune-hides-data.reference.cpp'),'sha':sha(c/'RoomCoordinator.prune-hides-data.reference.cpp'),'diff_sha':sha(c/'reference-only.diff'),'only_change':'Restore exactly one continue inexpiredPrune branch; same2R reserve/fixtures/TestTU/flags/headers/libraries.','case':'RoomCoordinator.PendingTickDoesNotWaitForExpiredReceiptControl','expected_red':'Realsetup reachesheldControl andpendingexpiredunappliedreceipt; only then actualTick requested. No DataACK whileheld before100ms; newapplied/pending.applied assertions fail. Original eventualrelease/prune/physicalclose assertions expectedpass; any setup/timeout/otherfailure isnotcausalRED.','expected_green':'Data actualcanonicalACK beforeconfiguredprobe200ms whileControlCreatephysicalreplystillheld,noRejectcounterchange,nootherroompublish; expiredunappliedreceiptnotremovedbeforeACK; afterreleaseControlactualPrune removesnowappliedoldreceipts.','run_state':'NOT_COMPILED_NOT_RUN'})
subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--dry-run','--Werror',*[str(r/x) for x in m['before']]],check=True);subprocess.run(['git','diff','--check'],cwd=r,check=True);assert set(subprocess.check_output(['git','diff','--name-only'],cwd=r,text=True).splitlines())==set(m['before']);(c/'task.diff').write_text(subprocess.check_output(['git','diff','--']+list(m['before']),cwd=r,text=True));(c/'source-manifest.json').write_text(json.dumps(m,indent=2)+'\n');print(json.dumps({'status':m['status'],'after':m['after'],'manifest_sha':sha(c/'source-manifest.json'),'reference':m['reference'],'old_tests':m['legacy_test_bodies']},indent=2));print(subprocess.check_output(['git','diff','--stat'],cwd=r,text=True));print((c/'reference-only.diff').read_text())