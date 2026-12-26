
from pathlib import Path
import collections,hashlib,json,math,re,sys

names=('ServiceAdmitted ServiceTurn ServiceIngressBegin ServiceIngressResult '
       'ServiceIngressDone ServiceReceipt ServiceApplied ServiceReply ServiceFailure '
       'AuthorityEnqueue AuthorityPicked AuthorityExpired AuthorityBuild '
       'AuthoritySubmit AuthorityCallback JournalBegin JournalEncoded '
       'JournalWrote JournalSynced WorkerExecute WorkerProposal '
       'ApplyQueued ApplySubmitted ApplyComplete ApplyBuild '
       'CoWindowFull CoHeadBlocked CoSameRoomBlocked CoBatchSubmit CoCreditBlocked AuthorityQueues EarlyWorkerDispatch EarlyWorkerReply AuthorityPublished ServicePollEnter ServicePollSnapshot ClockAnchor FirstCutoffPublished').split()
cap_names=set(names[25:31])

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def distribute(values):
    if not values:
        return None
    values=sorted(values)
    def q(p):
        return round(values[math.ceil(len(values)*p)-1],3)
    return {'total':len(values),'p50_ms':q(.5),'p95_ms':q(.95),'p99_ms':q(.99),'max_ms':q(1)}

def analyze(run,root):
    runtime=run/'runtime-audit-dual-splice.json'
    runtime_data=json.loads(runtime.read_text())
    assert runtime_data['all_known_owned_births_gone'] and runtime_data['fixture_closed']
    lobby,=sorted((root/'logs').glob('lobby-*.log'))
    gateway,=sorted((root/'logs').glob('gateway-*.log'))
    jobs=collections.defaultdict(lambda:collections.defaultdict(list))
    seqs=collections.defaultdict(lambda:collections.defaultdict(list))
    wal=collections.defaultdict(lambda:collections.defaultdict(list))
    indexed=collections.defaultdict(lambda:collections.defaultdict(list))
    counts=collections.Counter()
    cap=collections.defaultdict(list)
    total=capacity=None
    expected=0
    anchor=[]
    for l in lobby.open():
        if l.startswith('day35_ready_capacity_end '):
            _,n,cap_limit=l.split()
            total,capacity=int(n),int(cap_limit)
        elif l.startswith('day35_ready_capacity '):
            _,i,p,t,key,a,b,d=l.split()
            i,p,t,key,a,b,d=map(int,(i,p,t,key,a,b,d))
            assert i==expected
            expected+=1
            phase=names[p]
            counts[phase]+=1
            if phase=='ClockAnchor':
                anchor.append((t,a))
            elif phase in cap_names:
                cap[phase].append((t,key,a,b,d))
            elif phase in ('WorkerExecute','WorkerProposal'):
                seqs[key,a,b][phase].append((t,d))
            elif phase.startswith('Apply') or phase.startswith('EarlyWorker'):
                indexed[key,a,b][phase].append((t,d))
            elif key:
                jobs[key][phase].append((t,a,b,d))
            else:
                wal[a][phase].append((t,b))
    assert capacity==262144 and total is not None and expected==min(capacity,total)
    assert len(anchor)==1
    public={}
    from datetime import datetime,timezone
    def wire_time(line):
        return datetime.fromisoformat(line[1:line.index(']')]).replace(tzinfo=timezone.utc).timestamp() * 1e9
    gateway_start={}
    gateway_end={}
    for l in gateway.open():
        start=re.search(r'event=request_start connection_id=(\d+) request_id=(\d+) msg_id=54 ',l)
        if start:
            gateway_start[tuple(map(int,start.groups()))]=wire_time(l)
        if match:=re.search(r'event=request_end connection_id=(\d+) request_id=(\d+) msg_id=54 code=(\d+)',l):
            cid,rid,code=map(int,match.groups())
            assert (cid,rid) not in public
            public[cid,rid]=code
            gateway_end[cid,rid]=wire_time(l)
    rows=[]; aggregate=collections.defaultdict(list)
    for key, phases in jobs.items():
        if not phases['ServiceAdmitted']:
            continue
        admitted,cid,rid,deadline=phases['ServiceAdmitted'][0]
        row={'key':key,'public_connection':cid,'public_request':rid,'public_code':public.get((cid,rid)),
             'relative_deadline_ms':(deadline-admitted)/1e6,'trace':{}}
        latest={}
        for name, events in phases.items():
            if events:
                latest[name]=events[-1][0]
                row['trace'][name]=[(round((t-admitted)/1e6,3),a,b,d) for t,a,b,d in events]
        if phases['ServiceReceipt']:
            _,room,inc,seq=phases['ServiceReceipt'][0]
            attempts=seqs[room,inc,seq]
            for name,events in attempts.items():
                if events:
                    latest[name]=events[-1][0]
                    row['trace'][name]=[(round((t-admitted)/1e6,3),v) for t,v in events]
            if attempts['WorkerProposal']:
                cutoff=attempts['WorkerProposal'][-1][1]
                for name,entries in indexed[room,inc,cutoff].items():
                    if entries:
                        latest[name]=entries[-1][0]
                        row['trace'][name]=[(round((t-admitted)/1e6,3),v) for t,v in entries]
        if phases['ServiceIngressDone']:
            done,rev,status,_=phases['ServiceIngressDone'][-1]
            submits=phases['AuthoritySubmit']
            actual=[t for t,r,_,_ in submits if r==rev and t<=done]
            if rev and status==0 and actual:
                wo=wal[rev]
                for name,events in wo.items():
                    eligible=[(t,v) for t,v in events if t<=done and (name=='AuthorityBuild' or t>=actual[-1])]
                    if eligible:
                        latest['Ingress'+name]=eligible[-1][0]
                        row['trace']['Ingress'+name]=[(round((t-admitted)/1e6,3),v) for t,v in eligible]
        # ApplyBuild names the revision of the result image. Cross-check
        # that a matching publish followed that build, even for expired
        # service requests whose physical Apply later commits.
        if row['trace'].get('ApplyBuild'):
            build_time,rev=indexed[room,inc,cutoff]['ApplyBuild'][-1]
            for name in ('JournalSynced','AuthorityPublished'):
                events=[t for t,_ in wal[rev][name] if t>=build_time]
                if len(events)==1:
                    latest['Apply'+name]=events[0]
                    row['trace']['Apply'+name]=[[round((events[0]-admitted)/1e6,3),rev]]
        key_gateway=(cid,rid)
        if key_gateway in gateway_end and key_gateway in gateway_start:
            row['gateway_duration_ms']=round((gateway_end[key_gateway]-gateway_start[key_gateway])/1e6,3)
        pairs={
           'admitToOwner':('ServiceAdmitted','ServiceTurn'),
           'ingressQueue':('AuthorityEnqueue','AuthorityPicked'),
           'ingressBuild':('AuthorityPicked','AuthoritySubmit'),
           'ingressWalSync':('IngressJournalWrote','IngressJournalSynced'),
           'ingressPublishDelivery':('IngressJournalSynced','ServiceIngressDone'),
           'committedInboxToWorker':('ServiceReceipt','WorkerExecute'),
           'workerRoundTrip':('WorkerExecute','WorkerProposal'),
           'applyQueue':('ApplyQueued','ApplySubmitted'),
           'applyAuthorityQueue':('ApplySubmitted','ApplyBuild'),
           'applyAuthorityToObserved':('ApplyBuild','ServiceApplied'),
           'totalSuccess':('ServiceAdmitted','ServiceReply'),
           'applyBuildToWAL':('ApplyBuild','ApplyJournalSynced'),
           'walToPublished':('ApplyJournalSynced','ApplyAuthorityPublished'),
           'publishedToServiceObservation':('ApplyAuthorityPublished','ServiceApplied'),
           'serviceObservationToReply':('ServiceApplied','ServiceReply'),
        }
        row['durations_ms']={}
        for label,(a,b) in pairs.items():
            if a in latest and b in latest and latest[b]>=latest[a]:
                value=round((latest[b]-latest[a])/1e6,3)
                row['durations_ms'][label]=value
                if row['public_code']==0:aggregate[label].append(value)
        if row['public_code'] not in (0,None):
            spans={}
            for label,low,high in (
                    ('after_receipt_before_dispatch','ServiceReceipt','WorkerExecute'),
                    ('queued_apply_before_submit','ApplyQueued','ApplySubmitted'),
                    ('submitted_before_apply_build','ApplySubmitted','ApplyBuild')):
                if low in latest and high in latest and latest[high]>=latest[low]:
                    window={}
                    for kind,entries in cap.items():
                        sample=[x for x in entries if latest[low]<=x[0]<=latest[high]]
                        if sample:
                            window[kind]={'count':len(sample),'max_numeric_columns':[max(x[i] for x in sample) for i in (1,2,3,4)]}
                    spans[label]=window
            row['capacity_windows']=spans
        rows.append(row)
    match_keys={(row['public_connection'],row['public_request']) for row in rows}
    batch=cap['CoBatchSubmit']
    batches_by_lane={name:[x[2] for x in batch if x[1]==lane] for lane,name in ((0,'control'),(1,'data'))}
    cap_summary={'samples_by_phase':{k:len(cap[k]) for k in sorted(cap_names)},
        'batch_exact_size_by_lane':{k:{'n':len(v),'max':max(v,default=0),'at128':v.count(128)}
            for k,v in batches_by_lane.items()},
        'data_credit_refusal_bytes':sorted(set((x[2],x[3],x[4]) for x in cap['CoCreditBlocked']))[:50],
        'max_data_queue_remaining_after_submission':max((x[3] for x in batch if x[1]==1),default=0),
        'max_control_queue_in_authority_sample':max((x[2] for x in cap['AuthorityQueues']),default=0),
        'max_room_queue_in_authority_sample':max((x[3] for x in cap['AuthorityQueues']),default=0),
        'head_hold_exclusive_count':sum(bool(x[4]) for x in cap['CoHeadBlocked']),
        'head_hold_while_control_preferred_count':sum(not x[1] for x in cap['CoHeadBlocked']),
        'bounds':'queue and credit events sampled at most every 2ms per phase; empty sample alone does not prove no short-lived events'}
    out={'capacity':cap_summary,'status':'diagnostic_only','source_run':str(run),'evidence_sha256':sha(run/'evidence.json'),
         'runtime_audit_sha256':sha(runtime),'trace_captured':expected,'trace_dropped':max(total-capacity,0),
         'event_counts':counts,'gateway_codes':dict(collections.Counter(public.values())),
         'unmapped_gateway_replies':sum(key not in match_keys for key in public),
         'successful_distributions':{k:distribute(v) for k,v in aggregate.items()},
         'all_mapped_requests':rows,
         'post_wal_note':'Authority and Service clocks are the same steady clock. Gateway duration is within Gateway wall clock only.'}
    path=run/'ready-capacity-audit.json'
    path.write_text(json.dumps(out,indent=2)+'\n')
    summary={k:out[k] for k in ('trace_captured','trace_dropped','gateway_codes','unmapped_gateway_replies','successful_distributions','capacity')}
    failed=[row for row in rows if row['public_code'] not in (0,None)]
    print(json.dumps({'audit':str(path),'sha256':sha(path),**summary,'public_failures':[{k:v for k,v in x.items() if k!='trace'} for x in failed[:8]]},indent=2))
if __name__=='__main__':
    analyze(*map(Path,sys.argv[1:]))
