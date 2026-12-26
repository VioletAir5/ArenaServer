from pathlib import Path
import json,hashlib,subprocess,difflib,ast,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';rel='tests/lobby/LobbyServiceTest.cpp';p=green/rel;old=p.read_text();assert (root/rel).read_text()==old
run=cache/'verification-20261105-233150';(run/'fixture-manual-status-before-fix.cpp').write_text(old);a=re.search(r'\bTEST\s*\(\s*LobbyServiceTest\s*,\s*SharedArchivePublishesRealRoomHistoryAndReopens\s*\)',old).start();b=re.search(r'\bTEST\s*\(\s*LobbyServiceTest\s*,\s*StopKeepsAuthorityAliveUntilArchiveManifestSyncCompletes\s*\)',old).start()
block=old[a:b];assert block.count('h.roomStatus(1, alice)')==2
block=block.replace('''    const auto status = h.roomStatus(1, alice);''','''    const auto snapshot = [&]
    {
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        return h.execute(std::move(query));
    };
    const auto status = snapshot();''',1).replace('''    const auto current = h.roomStatus(1, alice);''','''    const auto current = snapshot();''',1)
block=block.replace('has_room_status_response()','has_room_snapshot_response()').replace('room_status_response().state().snapshot().room_id()','room_snapshot_response().state().room_id()')
# clang14 may have broken the chained expression across lines.
block=block.replace('room_status_response()\n            .state()\n            .snapshot()\n            .room_id()','room_snapshot_response().state().room_id()')
assert 'room_status_response' not in block,block[-800:]
new=old[:a]+block+old[b:];formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/rel)],input=new.encode(),capture_output=True,check=True).stdout;p.write_bytes(formatted);(root/rel).write_bytes(formatted)
m=json.loads((cache/'manifest.json').read_text());m['files'][rel]['green_sha256']=hashlib.sha256(formatted).hexdigest();(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['green_sha256'];patch.extend(difflib.unified_diff((cache/'original'/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'candidate.patch').write_text(''.join(patch))
prior=json.loads((run/'evidence.json').read_text());assert prior['failed_names']==['LobbyServiceTest.SharedArchivePublishesRealRoomHistoryAndReopens'];correction={'original_evidence_unchanged':True,'original_misnamed_cases_passed_field':prior['cases_passed'],'correct_cases_run':31,'correct_cases_passed':30,'failed':1,'skipped':0,'fixture_diagnosis':'RoomQuery.cpp130-132 rejects manual Kind::Status; use unchanged public Snapshot semantics and state room id. Archive publication/file and all close/recovery assertions remain.'};(run/'case-count-and-fixture-correction.json').write_text(json.dumps(correction,indent=2)+'\n')
runner=cache/'verify-service-prepared.py';s=runner.read_text();old_apply="  for rel in manifest['files']:(root/rel).write_bytes((cache/'green'/rel).read_bytes());os.utime(root/rel,None)";assert old_apply in s
s=s.replace(old_apply,"  expected=set()\n  for rel,item in manifest['files'].items():\n   q=root/rel\n   if sha(q)!=item['green_sha256']:q.write_bytes((cache/'green'/rel).read_bytes());os.utime(q,None)\n   if rel.endswith('.cpp') and not any(row['source']==str(q) and row['source_sha256']==item['green_sha256'] for row in prior.values()):expected.add(str(q));os.utime(q,None)\n  e['owned_cpp_needing_actual_compile']=sorted(expected)")
s=s.replace("  expected={str(root/p) for p in manifest['files'] if p.endswith('.cpp')}\n",'')
s=s.replace("e['cases_passed']=len(cases);e['diff_check']", "e['cases_run']=len(cases);e['cases_passed']=len(cases)-len(e['failed_names'])-len(e['skipped_names']);e['diff_check']")
runner.write_text(s);ast.parse(s);r=json.loads((cache/'review.json').read_text());r['fixture_manual_query_correction']=correction['fixture_diagnosis'];r['candidate_sha256']={p:x['green_sha256'] for p,x in m['files'].items()};(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps({'fixture_only':True,'new_test_sha':m['files'][rel]['green_sha256'],'prior_result_correction':correction,'runner_uses_exact_valid_actual_proof_to_avoid_unchanged_source_recompile':True,'native_not_started_yet':True},indent=2))