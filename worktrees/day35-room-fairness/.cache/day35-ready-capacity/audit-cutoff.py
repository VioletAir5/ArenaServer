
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

def run(audit, root):
    a=json.loads(audit.read_text())
    failures=[x for x in a['all_mapped_requests'] if x['public_code']==1004]
    owners={}
    for row in failures:
        _,room,inc,seq=row['trace']['ServiceReceipt'][0]
        owners.setdefault((room,inc),[]).append(seq)
    assert owners
    keys={f'room-directory/room/{r}/{i}'.encode():(r,i) for r,i in owners}
    path=root/'state/lobby/authority.wal'
    journal=collections.defaultdict(list)
    with path.open('rb') as wal:
        first=wal.read(28)
        assert first[:8] in (b'ARLOBBY1',b'ARLOBBY2')
        if first[:8]==b'ARLOBBY1':
            wal.seek(16)
        while h:=wal.read(24):
            assert len(h)==24 and h[:4] in (b'KVTX',b'KVSP')
            n,revision=struct.unpack_from('>IQ',h,4)
            end=wal.tell()+n
            count,=struct.unpack('>I',wal.read(4))
            for _ in range(count):
                tag,k,v=struct.unpack('>BII',wal.read(9))
                key=wal.read(k)
                if key not in keys:
                    wal.seek(v,1)
                    continue
                assert tag==1
                q=fields(wal.read(v))
                idx=get(q,2),get(q,3)
                assert idx==keys[key]
                inbox=[]
                for x in q[10]:
                    entry=fields(x)
                    op=fields(get(entry,2))
                    inbox.append([get(entry,1),get(op,2),get(op,3)])
                img=fields(get(q,6))
                receipts=[]
                for x in q[11]:
                    receipt=fields(x)
                    seq=get(receipt,2)
                    if seq in owners[idx]:receipts.append((seq,get(receipt,5)))
                journal[idx].append({'rev':revision,'applied':get(img,3),'logical_tick':get(img,5),
                                     'admitted_tick':get(q,8),'pending':inbox,'ready_receipts':sorted(receipts)})
            assert wal.tell()==end
        assert wal.tell()==path.stat().st_size
    log,=sorted((root/'logs').glob('lobby-*.log'))
    clocks=collections.defaultdict(dict)
    for line in log.open():
        if line.startswith('day35_ready_capacity '):
            _,i,phase,t,key,rev,k,d=line.split()
            if int(key)==0 and int(phase) in (14,18):clocks[int(rev)][int(phase)]=int(t)
    output=[]
    for row in failures:
        _,room,inc,seq=row['trace']['ServiceReceipt'][0]
        start=row['trace']['ServiceAdmitted'][0][3]-round(row['relative_deadline_ms']*1e6)
        revision=row['trace']['ServiceIngressDone'][0][1]
        endrev=row['trace']['ApplyBuild'][0][1]
        relevant=[{**x,'until_durable_ms':round((clocks[x['rev']][18]-start)/1e6,3) if 18 in clocks[x['rev']] else None,
                     'until_authority_callback_ms':round((clocks[x['rev']][14]-start)/1e6,3) if 14 in clocks[x['rev']] else None}
                 for x in journal[room,inc] if revision-25<=x['rev']<=endrev]
        assert any(x['rev']==revision and any(k[0]==seq for k in x['pending']) for x in relevant)
        assert any(x['rev']==endrev and (seq,1) in x['ready_receipts'] for x in relevant)
        output.append({'job':row['key'],'sequence':seq,'ingress_revision':revision,'apply_revision':endrev,
                       'revisions':relevant})
    out=audit.with_name('ready-capacity-cutoff-wal-audit.json')
    out.write_text(json.dumps({'trace_sha256':hashlib.sha256(audit.read_bytes()).hexdigest(),
                               'scope':'scalar revisions and cursors from the closed diagnostic WAL',
                               'failed_ready':output},indent=2)+'\n')
    print(out)
    print(json.dumps(output[0],indent=2))
if __name__=='__main__': run(*map(Path,sys.argv[1:]))
