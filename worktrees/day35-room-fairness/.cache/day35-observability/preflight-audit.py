from pathlib import Path
import json,hashlib,re,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-observability';sha=lambda b:hashlib.sha256(b).hexdigest()
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip();assert head=='91c10856a44fccbf78211967480ecabf60bb252d'
w='services/room/worker/src/RoomWorker.cpp';old=subprocess.check_output(['git','show','HEAD:'+w],cwd=root);assert old==(root/w).read_bytes();candidate=(cache/'RoomWorker.green.cpp').read_bytes()
fields={'pending_operations':'pendingOperations','pending_bytes':'pendingBytes','computing':'computing','dropped':'dropped','max_round_operations':'maxRoundOperations','completion_failed':'completionFailed'}
text=candidate.decode()
for field,state in fields.items():
 line='        s.set_'+field+'(state.'+state+');\n';assert text.count(line)==1;text=text.replace(line,'')
assert re.sub(r'\s+','',text)==re.sub(r'\s+','',old.decode()),'non-whitespace semantic Worker drift outside six setters'
p='shared/proto/room.proto';prior=subprocess.check_output(['git','show','HEAD:'+p],cwd=root,text=True);new=(root/p).read_text()
without=lambda s:re.sub(r'\s+','',re.sub(r'//[^\n]*','',s))
a=without(new)
for i,(name,state) in enumerate(fields.items(),12):
 token=('bool' if name=='completion_failed' else 'uint64')+name+'='+str(i)+';';assert a.count(token)==1;a=a.replace(token,'')
assert a==without(prior),'unexpected proto semantic drift'
r={'head':head,'worker_head_sha256':sha(old),'worker_cache_sha256':sha(candidate),'semantic_worker_diff':'exact six named state->health setter assignments; remaining diff is whitespace','proto_semantic_diff':'exact six additive fields 12..17 in WorkerStats; all existing tags/types/messages unchanged after comment/whitespace normalization','fields':fields,'cache_plan_old_base':'5e5dc3221d327135c8d0e4959c2f59311ca87aab','worker_head_equals_plan_base':old==subprocess.check_output(['git','show','5e5dc3221d327135c8d0e4959c2f59311ca87aab:'+w],cwd=root)}
(cache/'preflight-semantic-audit.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps(r,indent=2))