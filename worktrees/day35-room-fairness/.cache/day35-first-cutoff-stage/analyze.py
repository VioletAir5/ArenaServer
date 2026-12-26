from collections import Counter,defaultdict
from pathlib import Path
from math import ceil
import hashlib,json,sys
run=Path(sys.argv[1])
e=json.loads((run/'evidence.json').read_text())
audit_file=run/'runtime-audit-dual-splice.json'
a=json.loads(audit_file.read_text())
assert a['fixture_closed'] and a['all_known_owned_births_gone'] and not e['formalDay35']
root=Path(e['root'])
lobby,=sorted((root/'logs').glob('lobby-*.log'))
names=('ServiceAdmitted ServiceTurn ServiceIngressBegin ServiceIngressResult '
       'ServiceIngressDone ServiceReceipt ServiceApplied ServiceReply ServiceFailure '
       'AuthorityEnqueue AuthorityPicked AuthorityExpired AuthorityBuild '
       'AuthoritySubmit AuthorityCallback JournalBegin JournalEncoded '
       'JournalWrote JournalSynced WorkerExecute WorkerProposal '
       'ApplyQueued ApplySubmitted ApplyComplete ApplyBuild '
       'CoWindowFull CoHeadBlocked CoSameRoomBlocked CoBatchSubmit '
       'CoCreditBlocked AuthorityQueues EarlyWorkerDispatch EarlyWorkerReply '
       'AuthorityPublished ServicePollEnter ServicePollSnapshot ClockAnchor FirstCutoffPublished').split()
room_phases={'FirstCutoffPublished','EarlyWorkerDispatch','EarlyWorkerReply',
             'ApplyQueued','ApplySubmitted','ApplyBuild','ApplyComplete'}
wal_phases={'AuthorityPublished','JournalBegin','JournalEncoded','JournalWrote','JournalSynced'}
states=defaultdict(lambda:defaultdict(list))
wal=defaultdict(dict)
control=Counter()
cap_events=[]
count=0
footer=None
for line in lobby.open():
    if line.startswith('day35_ready_capacity_end '):
        footer=tuple(map(int,line.split()[1:]))
    if not line.startswith('day35_ready_capacity '):
        continue
    i,phase,t,room,inc,sequence,detail=map(int,line.split()[1:])
    assert i==count
    count+=1
    name=names[phase]
    control[name]+=1
    if name in room_phases:
        states[room,inc,sequence][name].append((t,detail))
    elif name in wal_phases:
        assert name not in wal[inc]
        wal[inc][name]=t
    elif name in ('CoWindowFull','CoHeadBlocked','CoSameRoomBlocked','CoBatchSubmit','CoCreditBlocked','AuthorityQueues'):
        cap_events.append((t,name,room,inc,sequence,detail))
assert footer and footer[1]==262144 and count==min(footer)
assert control['ClockAnchor']==1
def dist(values):
    values=sorted(values)
    def q(p):return round(values[ceil(len(values)*p)-1]/1e6,3)
    return {'count':len(values),'p50_ms':q(.5),'p95_ms':q(.95),'p99_ms':q(.99),'max_ms':q(1)}
out=[]
missing=Counter()
for key,state in states.items():
    first=state.get('FirstCutoffPublished')
    if not first:
        continue
    assert len(first)==1
    fst,cut=first[0]
    assert wal[cut]['AuthorityPublished']<=fst
    complete=[t for t,d in state.get('ApplyComplete',()) if d==0]
    allow=('EarlyWorkerDispatch','EarlyWorkerReply','ApplyQueued','ApplySubmitted','ApplyBuild')
    if len(complete)!=1 or any(not state.get(n) for n in allow):
        missing['incomplete']+=1
        continue
    end=complete[0]
    def last_before(name,before):
        return max((t,d) for t,d in state[name] if fst<=t<=before)
    try:
        build,rev=last_before('ApplyBuild',end)
        submit,_=last_before('ApplySubmitted',build)
        queue,local=last_before('ApplyQueued',submit)
        reply,success=last_before('EarlyWorkerReply',queue)
        dispatch,logical=last_before('EarlyWorkerDispatch',reply)
        assert logical==0 and success
        publish=wal[rev]['AuthorityPublished']
        sync=wal[rev]['JournalSynced']
        assert sync>=build and sync<=publish<=end
    except (AssertionError,KeyError,ValueError):
        missing['unmatched']+=1
        continue
    cut_at=wal[cut]['AuthorityPublished']
    stages={
        'durableCutoffToDispatch':dispatch-cut_at,'workerRoundTrip':reply-dispatch,
        'workerReplyToApplyQueue':queue-reply,'applyQueueToSubmit':submit-queue,
        'applySubmitToBuild':build-submit,'applyBuildToWALSync':sync-build,
        'WALSyncToPublish':publish-sync,'publicationToCallback':end-publish,
        'durableCutoffToApplyPublish':publish-cut_at}
    out.append({'key':key,'cutoff_revision':cut,'apply_revision':rev,
                'local_apply':bool(local),'start':cut_at,'stages_ns':stages})
assert control['FirstCutoffPublished']==len(out)+sum(missing.values()) and out
groups={}
for label,items in [('all',out),('local', [r for r in out if r['local_apply']]), ('tail_over_1s',[r for r in out if r['stages_ns']['durableCutoffToApplyPublish']>=1e9])]:
    if items:
        groups[label]={name:dist([row['stages_ns'][name] for row in items]) for name in items[0]['stages_ns']}
result={'scope':'Instrumented public setup diagnostic. Full first-cutoff path only for exactly joined managed first/ordinary first room records after probe activation. Excludes open or unbound stages and does not measure scheduled tick lag.',
        'release_source':e['source_commit'],'runtime_sha256':hashlib.sha256(audit_file.read_bytes()).hexdigest(),
        'observed_events':count,'dropped':footer[0]-count,'stage_counts':dict(control),
        'complete_rooms':len(out),'excluded_rooms':dict(missing),'distributions':groups,
        'slowest_first_cutoffs':sorted(out,key=lambda x:-x['stages_ns']['durableCutoffToApplyPublish'])[:20]}
path=run/'first-cutoff-stage-audit.json'
path.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({k:v for k,v in result.items() if k not in ('slowest_first_cutoffs','stage_counts')}))
