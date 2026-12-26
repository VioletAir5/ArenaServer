"""Aggregate closed Authority WAL mutations without exposing business values."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import struct
import sys
import zlib

profile = Path(__file__).resolve().parent
baseline = profile.parent / 'normal-check'
ref = json.loads((baseline/'public-candidate.json').read_text())
helper = Path(ref['run'])/'ReadyCutoffChain.py'
helpers = {'__name__':'local_functions','__file__':str(helper)}
exec(compile(helper.read_bytes(), str(helper), 'exec'), helpers)
fields = helpers['fields']
identity = helpers['identity']

def digest(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(f.read()).hexdigest()

def stable(data):
    return tuple((field, value if isinstance(value,int) else bytes(value)) for field,value in fields(data))

def unpack_meta(data):
    other, data_by_transport = [], []
    for field,value in fields(data):
        if field != 8:
            other.append((field,value if isinstance(value,int) else bytes(value)))
            continue
        ids, expiry = [], None
        for f,v in fields(value):
            if f == 7:
                expiry = v
            else:
                ids.append((f,v if isinstance(v,int) else bytes(v)))
        data_by_transport.append((tuple(ids),expiry))
    return tuple(other), tuple(data_by_transport)

def frame_class(keys, meta_changed, core_changed, old_meta, new_meta):
    if keys - {'authority/core','authority/meta'}:
        if any(key.startswith('room-directory/replay/') for key in keys): return 'room-replay-apply', 0
        if any(key.startswith('room-directory/room/') for key in keys): return 'room-directory-only-no-apply', 0
        return 'other-key-only', 0
    if meta_changed and old_meta is not None:
        m0,t0=old_meta
        m1,t1=new_meta
        if m0 == m1 and len(t0) == len(t1) and all(a[0]==b[0] for a,b in zip(t0,t1)):
            renew=sum(a[1]!=b[1] for a,b in zip(t0,t1))
            if renew and not core_changed:
                return 'lease-only',renew
            if renew:
                return 'lease-and-core',renew
    if meta_changed and core_changed:return 'other-core-and-metadata',0
    if meta_changed:return 'other-metadata',0
    if core_changed:return 'core-only',0
    return 'identical-values',0

def analyze(profile):
    v=json.loads((profile/'public-candidate.json').read_text())
    run=Path(v['run']); root=Path(v['root'])
    audit_path=run/'runtime-audit-formation.json'
    a=json.loads(audit_path.read_text())
    e=json.loads((run/'evidence.json').read_text())
    assert a['fixture_closed'] and a['all_known_owned_births_gone'] and e['controller_reaped']
    assert a['evidence_sha256']==digest(run/'evidence.json')
    p=root/'state/lobby/authority.wal'; old_identity=identity(p.stat()); assert old_identity[2] < 256*1024*1024
    sha=hashlib.sha256(); stored={}; previous_meta=None; counts=Counter(); bytes_by_kind=Counter(); lease_hist=Counter(); by_operation_changes=Counter()
    u32=lambda b:struct.unpack('>I',b)[0]
    u64=lambda b:struct.unpack('>Q',b)[0]
    with p.open('rb') as f:
        file_header=f.read(28);sha.update(file_header)
        assert file_header[:8]==b'ARLOBBY2' and u32(file_header[8:12])==2 and zlib.crc32(file_header[:24])==u32(file_header[24:])
        revision=checkpoint=u64(file_header[12:20]); cp=u32(file_header[20:24]); seen_cp=set()
        suffix_frames=0
        while h:=f.read(24):
            sha.update(h)
            assert len(h)==24 and zlib.crc32(h[:20])==u32(h[20:]) and h[:4] in (b'KVTX',b'KVSP',b'KVDS')
            n=u32(h[4:8]); v=u64(h[8:16]); assert v==(revision if cp else revision+1) and 0<n<=16*1024*1024
            payload=f.read(n);sha.update(payload)
            assert len(payload)==n and zlib.crc32(payload)==u32(h[16:20])
            count=u32(payload[:4]); assert 0<count<=65536
            keys=set(); dirty=set(); pos=4; splices=0
            for _ in range(count):
                assert pos+9<=n
                tag,k,w=payload[pos],u32(payload[pos+1:pos+5]),u32(payload[pos+5:pos+9]);pos+=9
                assert tag in (0,1,2) and 0<k<=256 and pos+k+w<=n
                key=payload[pos:pos+k].decode();pos+=k; value=payload[pos:pos+w];pos+=w
                assert key not in keys
                keys.add(key)
                if cp:
                    assert key not in seen_cp and tag==1
                    seen_cp.add(key)
                if tag==2:
                    bn,pre,suf=struct.unpack('>III',value[:12]); before=stored[key]
                    assert len(before)==bn and pre+suf<=bn
                    value=before[:pre]+value[12:]+(before[-suf:] if suf else b'')
                    splices+=1
                if key in ('authority/core','authority/meta'):
                    assert tag
                    if value!=stored.get(key): dirty.add(key)
                    stored[key]=value
            assert pos==n and splices=={b'KVTX':0,b'KVSP':1,b'KVDS':2}[h[:4]]
            if cp:
                cp-=1
                if not cp: previous_meta=unpack_meta(stored['authority/meta'])
            else:
                meta_changed='authority/meta' in dirty
                new_meta=unpack_meta(stored['authority/meta']) if meta_changed else previous_meta
                kind, count=frame_class(keys,meta_changed,'authority/core' in dirty,previous_meta,new_meta)
                previous_meta=new_meta
                counts[kind]+=1
                bytes_by_kind[kind]+=n+24
                if count:
                    lease_hist[str(count)]+=1
                    by_operation_changes[kind]+=count
                suffix_frames+=1
            revision=v
    assert cp==0 and revision==a['wal_headers_only_no_business_values']['last_revision'] and identity(p.stat())==old_identity
    return {'run':str(run),'audit_sha256':digest(audit_path),'wal_sha256':sha.hexdigest(),'checkpoint_revision':checkpoint,
        'last_revision':revision,'post_checkpoint_grid':{'frames':suffix_frames,'counts':counts,'bytes':bytes_by_kind,
          'lease_changed_count_histogram':lease_hist,'lease_changed_scalars_by_category':by_operation_changes},
        'limits':'Aggregate exact key/value category for the retained suffix. A lease-only frame has identical Core and all non-lease Metadata fields and no directory mutations. The payload identifies writes; it does not prove the originating RPC class, CPU cost, or the compacted prefix.'}

out=profile/'sanitized-closed-wal-comparison.json'
data={'source_commit':'47465bd4fb59682affb5e3812da403e3d5316e29',
      'baseline':analyze(baseline),'candidate':analyze(profile)}
out.write_text(json.dumps(data,indent=2)+'\n')
print(json.dumps({'file':str(out),'sha256':digest(out),'baseline':data['baseline']['post_checkpoint_grid'],
                  'candidate':data['candidate']['post_checkpoint_grid']},indent=2))
