from pathlib import Path
import collections,hashlib,json,os,re,struct,sys

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def birth(pid):
    try:
        return int(Path('/proc',str(pid),'stat').read_text().rsplit(') ',1)[1].split()[19])
    except FileNotFoundError:
        return None

def inspect_wal(path):
    size = path.stat().st_size
    result = collections.Counter()
    last = 0
    checkpoint_frames = 0
    with path.open('rb') as wal:
        first = wal.read(28)
        if first[:8]==b'ARLOBBY2':
            last = struct.unpack_from('>Q', first, 12)[0]
            checkpoint_frames = struct.unpack_from('>I', first, 20)[0]
            result['checkpoint_revision'] = last
        else:
            assert first[:8]==b'ARLOBBY1'
            wal.seek(16)
        while header:=wal.read(24):
            kind = header[:4]
            assert kind in (b'KVTX', b'KVSP', b'KVDS') and len(header)==24
            length,rev = struct.unpack_from('>IQ',header,4)
            end = wal.tell()+length
            assert end <= size
            if checkpoint_frames:
                assert kind==b'KVTX' and rev==last
                checkpoint_frames-=1
                frame = 'checkpoint'
            else:
                assert rev==last+1
                last = rev
                frame = kind.decode()
            result[frame+'_frames']+=1
            result[frame+'_bytes']+=24+length
            count, = struct.unpack('>I',wal.read(4))
            assert 0<count<=65536
            spliced=0
            for _ in range(count):
                tag,k,v = struct.unpack('>BII',wal.read(9))
                assert tag in (0,1,2) and 0<k<=256 and (tag or not v)
                assert wal.tell()+k+v<=end
                key = wal.read(k)
                if key in (b'authority/meta',b'authority/core'):
                    label = 'meta' if key==b'authority/meta' else 'core'
                    if tag==2:
                        assert v>=12
                        base, prefix, suffix = struct.unpack('>III',wal.read(12))
                        assert prefix+suffix<=base
                        result[label+'_splice_bytes']+=v
                        result[label+'_logical_put_bytes']+=prefix+suffix+v-12
                        result[label+'_splice_mutations']+=1
                        wal.seek(v-12,os.SEEK_CUR)
                        spliced+=1
                    else:
                        result[label+'_full_'+frame+'_bytes']+=v
                        if frame!='checkpoint':result[label+'_logical_put_bytes']+=v
                        wal.seek(v,os.SEEK_CUR)
                else:
                    assert tag!=2
                    wal.seek(v,os.SEEK_CUR)
            assert wal.tell()==end and spliced=={b'KVSP':1,b'KVDS':2}.get(kind,0)
        assert wal.tell()==size and not checkpoint_frames
    result['last_revision']=last
    return dict(result)

def audit(run, root):
    ev=run/'evidence.json'
    e=json.loads(ev.read_text())
    assert e['status']=='controller_exited_requires_evidence_audit'
    final=max(root.glob('binding-*.json'), key=lambda p:int(p.stem.split('-')[1]))
    b=json.loads(final.read_text())
    assert b['closed'] and not b['cleanup_errors'] and not b['attestation_failed']
    known=(*b['processes'],*b['roles'].values())
    assert all(birth(item['pid'])!=item['birth'] for item in known)
    assert not e.get('controller_birth_remaining')
    gateway=next((root/'logs').glob('gateway-*.log')).read_text()
    lobby=next((root/'logs').glob('lobby-*.log')).read_text()
    end=collections.Counter((int(msg),int(code)) for msg,code in re.findall(r'event=request_end [^\n]*?msg_id=(\d+) code=(\d+)', gateway))
    phase=collections.Counter(re.findall(r'event=room_phase [^\n]*?phase=(\w+)', lobby))
    tf=run/'lobby-thread-samples.json'
    assert sha(tf)==e['external_lobby_thread_samples']['sha256']
    profile=json.loads(tf.read_text());samples=profile['samples'];per_tid={}
    if samples:
        first,last=samples[0],samples[-1]
        for tid,row in last['threads'].items():
            start=first['threads'].get(tid)
            if start and start['birth']==row['birth']:
                per_tid[tid]={'main':int(tid)==first['pid'],'write_bytes_delta':row['write_bytes']-start['write_bytes'],'cpu_ns_delta':row['cpu_ns']-start['cpu_ns']}
    ref={'evidence_sha256':sha(ev),'all_known_owned_births_gone':True,'fixture_closed':True,'elapsed_seconds':e['elapsed_seconds'],'public_requests':[{'msg':msg,'code':code,'count':n} for (msg,code),n in sorted(end.items())],'phase_counts':dict(phase),'profile_sample_count':len(samples),'profile_errors':profile['errors'],'per_tid':per_tid,'gateway_admission':next(line for line in gateway.splitlines() if line.startswith('connection_admission ')),'wal_headers_only_no_business_values':inspect_wal(root/'state/lobby/authority.wal'),'public_result':e['public_result']}
    out=run/'runtime-audit-dual-splice.json';out.write_text(json.dumps(ref,indent=2)+'\n')
    print(json.dumps({'audit':str(out),'sha256':sha(out),**ref},indent=2))

if __name__=='__main__':
    audit(*map(Path,sys.argv[1:]))
