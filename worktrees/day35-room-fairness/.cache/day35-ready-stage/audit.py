
from pathlib import Path
import collections,hashlib,json,math,re,sys

names=('ServiceAdmitted ServiceTurn ServiceIngressBegin ServiceIngressResult '
       'ServiceIngressDone ServiceReceipt ServiceApplied ServiceReply ServiceFailure '
       'AuthorityEnqueue AuthorityPicked AuthorityExpired AuthorityBuild '
       'AuthoritySubmit AuthorityCallback JournalBegin JournalEncoded '
       'JournalWrote JournalSynced WorkerExecute WorkerProposal '
       'ApplyQueued ApplySubmitted ApplyComplete ApplyBuild').split()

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
    runtime=run/'runtime-audit-splice.json'
    runtime_data=json.loads(runtime.read_text())
    assert runtime_data['all_known_owned_births_gone'] and runtime_data['fixture_closed']
    lobby,=sorted((root/'logs').glob('lobby-*.log'))
    gateway,=sorted((root/'logs').glob('gateway-*.log'))
    jobs=collections.defaultdict(lambda:collections.defaultdict(list))
    seqs=collections.defaultdict(lambda:collections.defaultdict(list))
    wal=collections.defaultdict(lambda:collections.defaultdict(list))
    indexed=collections.defaultdict(lambda:collections.defaultdict(list))
    counts=collections.Counter()
    total=capacity=None
    expected=0
    for l in lobby.open():
        if l.startswith('day35_ready_stage_end '):
            _,n,cap=l.split()
            total,capacity=int(n),int(cap)
        elif l.startswith('day35_ready_stage '):
            _,i,p,t,key,a,b,d=l.split()
            i,p,t,key,a,b,d=map(int,(i,p,t,key,a,b,d))
            assert i==expected
            expected+=1
            phase=names[p]
            counts[phase]+=1
            if phase in ('WorkerExecute','WorkerProposal'):
                seqs[key,a,b][phase].append((t,d))
            elif phase.startswith('Apply'):
                indexed[key,a,b][phase].append((t,d))
            elif key:
                jobs[key][phase].append((t,a,b,d))
            else:
                wal[a][phase].append((t,b))
    assert capacity==49152 and total is not None and expected==min(capacity,total)
    public={}
    for l in gateway.open():
        if match:=re.search(r'event=request_end connection_id=(\d+) request_id=(\d+) msg_id=54 code=(\d+)',l):
            cid,rid,code=map(int,match.groups())
            assert (cid,rid) not in public
            public[cid,rid]=code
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
        }
        row['durations_ms']={}
        for label,(a,b) in pairs.items():
            if a in latest and b in latest and latest[b]>=latest[a]:
                value=round((latest[b]-latest[a])/1e6,3)
                row['durations_ms'][label]=value
                if row['public_code']==0:aggregate[label].append(value)
        rows.append(row)
    match_keys={(row['public_connection'],row['public_request']) for row in rows}
    out={'status':'diagnostic_only','source_run':str(run),'evidence_sha256':sha(run/'evidence.json'),
         'runtime_audit_sha256':sha(runtime),'trace_captured':expected,'trace_dropped':max(total-capacity,0),
         'event_counts':counts,'gateway_codes':dict(collections.Counter(public.values())),
         'unmapped_gateway_replies':sum(key not in match_keys for key in public),
         'successful_distributions':{k:distribute(v) for k,v in aggregate.items()},
         'all_mapped_requests':rows}
    path=run/'ready-stage-audit.json'
    path.write_text(json.dumps(out,indent=2)+'\n')
    summary={k:out[k] for k in ('trace_captured','trace_dropped','gateway_codes','unmapped_gateway_replies','successful_distributions')}
    failed=[row for row in rows if row['public_code'] not in (0,None)]
    print(json.dumps({'audit':str(path),'sha256':sha(path),**summary,'public_failures':failed[:8]},indent=2))
if __name__=='__main__':
    analyze(*map(Path,sys.argv[1:]))
