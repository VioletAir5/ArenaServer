from pathlib import Path
import collections,datetime,hashlib,json,re,statistics
C=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
D=C/'.cache/day35-create-stage'
P=C/'.cache/day35-first-real-public-profile'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
active=json.loads((P/'active-create-stage-diagnostic.json').read_text());run=Path(active['run']);root=Path(active['root'])
ep=run/'evidence.json'
ev=json.loads(ep.read_text());assert ev['status']=='controller_exited_requires_evidence_audit' and ev['controller_reaped'] and not ev.get('controller_birth_remaining')
binding=max(root.glob('binding-*.json'),key=lambda p:int(p.stem.split('-')[1]))
b=json.loads(binding.read_text());assert b['closed'] and not b['cleanup_errors'] and not b['attestation_failed']
def birth(pid):
    try:return int(Path('/proc',str(pid),'stat').read_text().rsplit(') ',1)[1].split()[19])
    except FileNotFoundError:return None
assert all(birth(row['pid'])!=row['birth'] for row in [*b['processes'],*b['roles'].values()])
l=next((root/'logs').glob('lobby-*.log'))
g=next((root/'logs').glob('gateway-*.log'))
phases=json.loads((D/'source-pins.json').read_text())['trace_revision_enum']
rows=[]
totals=[]
for line in l.read_text().splitlines():
    match=re.fullmatch(r'day35_match_stage (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)',line)
    if match:
        sequence,phase,ns,jid,f,s=map(int,match.groups())
        rows.append((sequence,phases[phase],ns,jid,f,s))
    elif match:=re.fullmatch(r'day35_match_stage_end (\d+) (\d+)',line):
        totals.append(tuple(map(int,match.groups())))
assert len(totals)==1 and rows
total,cap=totals[0]
assert [r[0] for r in rows]==list(range(min(total,cap)))
by_req=collections.defaultdict(list)
by_rev=collections.defaultdict(list)
by_match=collections.defaultdict(list)
for seq,tag,ns,jid,a,b in rows:
    if tag == 'reservation_published' or tag.startswith('create_'):
        if jid:
            by_match[jid].append((tag,ns,a,b))
    elif jid:
        by_req[jid].append((tag,ns,a,b))
    else:
        by_rev[a].append((tag,ns,b))
req={}
for line in g.read_text().splitlines():
    m=re.match(r'^\[([^]]+)\].*event=request_end connection_id=(\d+) request_id=(\d+) msg_id=44 code=(\d+)',line)
    if m:
        clock,conn,rid,code=m.groups()
        key=(int(conn),int(rid));assert key not in req
        req[key]={'code':int(code),'clock':clock}

def ms(a,b):return round((b-a)/1e6,4) if a and b and b>=a else None
def stage(events,key):
    return next((ns for tag,ns,*_ in events if tag==key),None)
def attempt(sub):
    pick=next((r for r in sub if r[0]=='picked'),None)
    recv=next((r for r in sub if r[0]=='authority_result'),None)
    commit=next((r for r in sub if r[0]=='journal_submit'),None)
    queued=next((r for r in sub if r[0]=='queued'),None)
    if not queued:return {'unsubmitted':True}
    result={'queue_depth_after_enqueue':queued[2],'prepared_revision':None if not commit else commit[2],'authority_dequeue_ms':ms(queued[1],pick[1] if pick else None)}
    if commit:
        d={}
        for tag,ns,_ in by_rev[commit[2]]:
            if ns<commit[1]:
                continue
            if tag=='journal_submit':
                break # a second attempt to create the same revision
            assert tag not in d
            d[tag]=ns
        result.update(prepare_ms=ms(pick[1] if pick else None,commit[1]),
                      writer_handoff_ms=ms(commit[1],d.get('journal_begin')),
                      writer_encode_ms=ms(d.get('journal_begin'),d.get('encoded')),
                      writer_write_ms=ms(d.get('encoded'),d.get('written')),
                      writer_sync_ms=ms(d.get('written'),d.get('synced')),
                      owner_scheduling_ms=ms(d.get('synced'),d.get('owner_callback')),
                      owner_publish_and_service_ms=ms(d.get('owner_callback'),recv[1] if recv else None),
                      result_received=recv is not None)
    result['expired_before_prepare']=stage(sub,'expired') is not None
    return result

failed=[]
successful=[]
stage_counts=collections.Counter()
matched=set()
for jid,events in by_req.items():
    binding_row=next((x for x in events if x[0]=='admit'),None);assert binding_row
    key=binding_row[2:];assert key not in matched
    matched.add(key)
    r=req.get(key,{})
    room=stage(events,'wait_room')
    clear=stage(events,'room_available')
    terminal=stage(events,'failed') or stage(events,'reply')
    starts=[i for i,row in enumerate(events) if row[0]=='submit_authority']
    txn=[attempt(events[i:j]) for i,j in zip(starts,starts[1:]+[len(events)])]
    status=[x[2:] for x in events if x[0]=='failed']
    delta={'gateway_code':r.get('code'),'admit_to_service_ms':ms(stage(events,'admit'),stage(events,'service_turn')),
           'admit_to_terminal_ms':ms(stage(events,'admit'),terminal),
           'service_terminal':next((x[0] for x in events if x[0] in ('reply','failed')),None),
           'service_failure_status_and_wait':status, 'room_wait_entered':bool(room),'room_clear_ms':ms(room,clear),
           'room_wait_until_failure_ms':ms(room,terminal) if room and not clear and status else None,'authority_attempts':txn}
    matches=[x[2] for x in events if x[0]=='match_identity']
    assert len(set(matches))<=1
    creation=by_match.get(matches[0],[]) if matches else []
    if creation:
        marks={}
        for tag in ('reservation_published','create_considered','create_rpc_start','create_rpc_reply','create_action_queued','create_action_submitted','create_action_mutating','create_action_complete'):
            marks[tag]=[(ns,a,b) for name,ns,a,b in creation if name==tag]
        origin=room or stage(events,'admit')
        delta['creation']={name:[{'relative_to_wait_ms':round((ns-origin)/1e6,4),
                                   'numeric_status_or_count':b,
                                   'before_service_failure':terminal is None or terminal>=ns}
                                  for ns,a,b in entries]
                           for name,entries in marks.items()}
        delta['observed_create_stage_at_terminal']=next((tag for tag,ns,*_ in reversed(creation) if terminal and ns<=terminal),None)
    if r.get('code')==1004 or status:
        failed.append(delta)
    elif r.get('code')==0:
        successful.append(delta)
    stage_counts[(str(r.get('code')),delta['service_terminal'],bool(room))]+=1
result={'scope':'one private no-fault diagnostic, never used as formal Day35 evidence','evidence_sha256':sha(ep),'lobby_log_sha256':sha(l),'gateway_log_sha256':sha(g),'events':len(rows),'dropped_rows':total-len(rows),'event_capacity':cap,'gateway_codes':dict(collections.Counter(r['code'] for r in req.values())),'gateway_match_without_trace':sum(key not in matched for key in req),'trace_by_outcome':[{'gateway_code':k[0],'service_terminal':k[1],'room_wait_entered':k[2],'count':v} for k,v in stage_counts.items()], 'failed_requests':failed,'success_queue_depths':[t['queue_depth_after_enqueue'] for r in successful for t in r['authority_attempts'] if 'queue_depth_after_enqueue' in t],'maximum_room_wait_success_ms':max((d['room_clear_ms'] or 0 for d in successful),default=0),'room_states':dict(collections.Counter(re.findall(r'event=room_phase [^\n]*?phase=(\w+)',l.read_text()))),'cleanup_closed':True}
out=run/'create-stage-audit.json';out.write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({'path':str(out),'sha256':sha(out),**{k:v for k,v in result.items() if k not in ('success_queue_depths','failed_requests')},'failed_examples':[{**{k:v for k,v in row.items() if k not in ('authority_attempts','creation')},'coordinator': {k:v[:2] for k,v in row.get('creation',{}).items()}} for row in failed[:7]]},indent=2))
