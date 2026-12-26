
from pathlib import Path
import collections, hashlib, json, struct, sys

def bytevar(data, pos):
    value = 0
    for shift in range(0, 70, 7):
        byte = data[pos]
        value |= (byte & 127) << shift
        pos += 1
        if byte < 128:
            return value, pos
    raise ValueError("invalid varint")

def fields(data):
    output = collections.defaultdict(list)
    pos = 0
    while pos < len(data):
        tag, pos = bytevar(data, pos)
        field, wire = tag >> 3, tag & 7
        assert field
        if wire == 0:
            value, pos = bytevar(data, pos)
        elif wire == 2:
            size, pos = bytevar(data, pos)
            value, pos = data[pos:pos+size], pos+size
        else:
            size = {1:8,5:4}[wire]
            value, pos = data[pos:pos+size], pos+size
        assert pos <= len(data)
        output[field].append(value)
    return output

def get(q, k, default=0):
    return q.get(k,[default])[0]


import runpy

def analyze(run, root):
    audit=run/'ready-capacity-audit.json'
    a=json.loads(audit.read_text())
    runtime=json.loads((run/'runtime-audit-splice.json').read_text())
    assert runtime['all_known_owned_births_gone'] and runtime['fixture_closed']
    schema=runpy.run_path(str(Path(__file__).with_name('audit.py')))['names']
    choices=[x for x in a['all_mapped_requests'] if x['public_code']==1004]
    comparable=[x for x in a['all_mapped_requests']
                if x['trace'].get('ServiceReceipt') and x.get('durations_ms',{}).get('committedInboxToWorker') is not None]
    slow=sorted((x for x in comparable if x not in choices),
                key=lambda x:x['durations_ms']['committedInboxToWorker'], reverse=True)[:12]
    choices=[x for x in choices if x['trace'].get('ServiceReceipt')]+slow
    targets={}
    for row in choices:
        _,room,inc,seq=row['trace']['ServiceReceipt'][0]
        targets[(room,inc)]=True
    keys={f'room-directory/room/{r}/{i}'.encode():(r,i) for r,i in targets}
    wal=root/'state/lobby/authority.wal'
    room_state=collections.defaultdict(list)
    with wal.open('rb') as f:
        first=f.read(28)
        assert first[:8] in (b'ARLOBBY1',b'ARLOBBY2')
        if first[:8]==b'ARLOBBY1':
            f.seek(16)
        while h:=f.read(24):
            assert len(h)==24 and h[:4] in (b'KVTX',b'KVSP')
            n,revision=struct.unpack_from('>IQ',h,4)
            end=f.tell()+n
            assert end<=wal.stat().st_size
            count,=struct.unpack('>I',f.read(4))
            for _ in range(count):
                tag,k,v=struct.unpack('>BII',f.read(9))
                key=f.read(k)
                if key not in keys:
                    f.seek(v,1)
                    continue
                assert tag==1
                q=fields(f.read(v))
                idx=get(q,2),get(q,3)
                assert idx==keys[key]
                pending=[]
                for command in q[10]:
                    entry=fields(command)
                    op=fields(get(entry,2))
                    if get(op,2)==2:
                        pending.append((get(entry,1),get(op,3)))
                image=fields(get(q,6))
                room_state[idx].append((revision,get(image,3),pending))
            assert f.tell()==end
        assert f.tell()==wal.stat().st_size
    stamps=collections.defaultdict(lambda:collections.defaultdict(list))
    revisions=collections.defaultdict(dict)
    log,=sorted((root/'logs').glob('lobby-*.log'))
    for line in log.open():
        if not line.startswith('day35_ready_capacity '):
            continue
        _,_,phase,ts,key,fst,snd,thd=line.split()
        phase,ts,key,fst,snd,thd=map(int,(phase,ts,key,fst,snd,thd))
        name=schema[phase]
        if name in ('JournalSynced','AuthorityCallback') and key==0:
            revisions[fst][name]=ts
        elif (key,fst) in targets and (name.startswith('EarlyWorker') or name.startswith('Apply')):
            stamps[(key,fst,snd)][name].append((ts,thd))
    output=[]
    def relative(value,start):
        return round((value-start)/1e6,3)
    for choice in choices:
        tr=choice['trace']
        start=tr['ServiceAdmitted'][0][3]-round(choice['relative_deadline_ms']*1e6)
        ready_ack,room,inc,seq=tr['ServiceReceipt'][0]
        receipt_rev=tr['ServiceIngressDone'][0][1]
        group={'room':room,'incarnation':inc,'sequence':seq,'code':choice['public_code'],'receipt_ms':ready_ack,
               'receipt_revision':receipt_rev,'new_worker_dispatch_ms':tr['WorkerExecute'][0][0] if tr.get('WorkerExecute') else None}
        state=next((x for x in room_state[room,inc] if x[0]==receipt_rev),None)
        if state is None:
            group['unmapped']='receipt revision not in retained WAL'
            output.append(group)
            continue
        prior=next((p for p in state[2] if p[0]<seq),None)
        if prior is None:
            group['unmapped']='no pending older tick at Ready receipt revision'
            output.append(group)
            continue
        cutoff,tick=prior
        ready_state=next((x for x in room_state[room,inc] if x[0]>receipt_rev and x[1]>=cutoff),None)
        before=next((x for x in room_state[room,inc] if x[0]<=receipt_rev and prior in x[2]),None)
        stage=stamps[room,inc,cutoff]
        result={'cursor':cutoff,'logical_tick':tick,
                'admitted_revision':before[0] if before else None,
                'apply_revision':ready_state[0] if ready_state else None,
                'trace':{k:[[relative(ts,start),v] for ts,v in events] for k,events in stage.items()}}
        if before and (ts:=revisions[before[0]].get('JournalSynced')):
            result['admitted_ms']=relative(ts,start)
        if ready_state:
            rev=ready_state[0]
            if ts:=revisions[rev].get('JournalSynced'):
                result['durable_apply_ms']=relative(ts,start)
                result['receipt_to_old_apply_durable_ms']=round(result['durable_apply_ms']-ready_ack,3)
            if ts:=revisions[rev].get('AuthorityCallback'):
                result['authority_result_ms']=relative(ts,start)
        order=('EarlyWorkerDispatch','EarlyWorkerReply','ApplyQueued','ApplySubmitted','ApplyBuild','ApplyComplete')
        ordered=[(f,stage[f][0][0]) for f in order if len(stage[f])==1]
        result['interval_ms']={f'{a}_to_{b}':round((tb-ta)/1e6,3)
                              for (a,ta),(b,tb) in zip(ordered,ordered[1:])}
        group['old_cutoff']=result
        output.append(group)
    result={'scope':'Independent diagnostic, first three cutoffs and Ready events. No missing stages are inferred; all timestamps are relative to original Ready admission.',
            'trace_events':a['trace_captured'],'lost_events':a['trace_dropped'],'selected':len(choices),'samples':output}
    artifact=run/'early-cutoff-stage-audit.json'
    artifact.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'path':str(artifact),'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),
                      'failed_samples':[x for x in output if x['code']==1004],
                      'mapped':sum('old_cutoff' in x for x in output),
                      'selected':len(output),'event_loss':result['lost_events']},indent=2))

if __name__=='__main__':
    analyze(*map(Path,sys.argv[1:]))
