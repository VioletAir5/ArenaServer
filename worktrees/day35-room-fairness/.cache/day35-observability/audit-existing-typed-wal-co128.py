from pathlib import Path
import ast,struct,zlib,hashlib,json,collections
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
run=root/'.cache/release66-diagnostic/co128-20261106-011732'
out=root/'.cache/day35-observability/typed-path-readonly/co128'
out.mkdir(parents=True,exist_ok=True)
source=run/'audit-component-wal.py'
scope={}
tree=ast.parse(source.read_text())
exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('varint','fields','single','room_value')],type_ignores=[]),str(source),'exec'),scope)
fields,single,room_value=(scope[n] for n in ['fields','single','room_value'])
path=run/'measurement/state/lobby/authority.wal'
before=path.stat();blob=path.read_bytes();digest=hashlib.sha256(blob).hexdigest()
u32=lambda b,o:struct.unpack_from('>I',b,o)[0]
u64=lambda b,o:struct.unpack_from('>Q',b,o)[0]
crc=lambda b:zlib.crc32(b)&0xffffffff
assert blob[:8]==b'ARLOBBY1' and u32(blob,8)==1 and u32(blob,12)==crc(blob[:12])
offset,revision=16,0
frames=[];records={};coreStates=[]
while offset<len(blob):
    head=blob[offset:offset+24]
    assert len(head)==24 and head[:4]==b'KVTX' and u32(head,20)==crc(head[:20])
    size,rev=u32(head,4),u64(head,8)
    assert 0<size<=4*1024*1024 and offset+24+size<=len(blob) and rev==revision+1
    body=blob[offset+24:offset+24+size]
    assert u32(head,16)==crc(body)
    count,p=u32(body,0),4
    assert 0<count<=65536
    frame=dict(revision=rev,frame_bytes=24+size,core=False,meta=False,
        core_bytes=0,meta_bytes=0,route_writes=0,logical_advances=0,admitted_advances=0,replay_puts=0,replay_deletes=0)
    keys=set()
    for _ in range(count):
        tag=body[p];ks,vs=u32(body,p+1),u32(body,p+5);p+=9
        assert tag<=1 and 0<ks<=256 and (tag or vs==0) and p+ks+vs<=len(body)
        key=body[p:p+ks];p+=ks;value=body[p:p+vs] if tag else None;p+=vs
        assert key not in keys;keys.add(key)
        if key==b'authority/core':
            assert value is not None
            frame['core']=True;frame['core_bytes']=len(value)
            core=fields(value);rooms=fields(single(core,4,2,b''));registry=fields(single(core,2,2,b''));queue=fields(single(core,3,2,b''))
            metrics=fields(single(queue,9,2,b''))
            coreStates.append(dict(revision=rev,distributed=single(core,5,0),
                actors=len(rooms.get(2,[])),matches=len(rooms.get(3,[])),registry_entries=len(registry.get(4,[])),
                queued=single(metrics,8,0),queue_entries=len(queue.get(3,[])),last_now=single(queue,4,2,b'').hex()))
        elif key==b'authority/meta':
            frame['meta']=True;frame['meta_bytes']=len(value or b'')
        elif key.startswith(b'room-directory/room/'):
            frame['route_writes']+=1
            if value is not None:
                current=room_value(value);old=records.get(key)
                if old:
                    assert current['logical']>=old['logical'] and current['admitted']>=old['admitted']
                    frame['logical_advances']+=current['logical']-old['logical']
                    frame['admitted_advances']+=current['admitted']-old['admitted']
                records[key]=current
        elif b'/replay/' in key or key.startswith(b'replay/'):
            frame['replay_puts' if value is not None else 'replay_deletes']+=1
    assert p==len(body) and frame['core']==frame['meta'] or (p==len(body) and frame['core'] and len(keys)==1)
    frame['kind']='full_core_meta' if frame['meta'] else ('core_only_noop' if frame['core'] else 'room_namespace_only')
    frames.append(frame);offset+=size+24;revision=rev
assert offset==len(blob)
after=path.stat()
assert (before.st_size,before.st_mtime_ns,before.st_ctime_ns)==(after.st_size,after.st_mtime_ns,after.st_ctime_ns)
assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
def summary(fs):
    return {'frames':len(fs),'classes':dict(collections.Counter(f['kind'] for f in fs)),
        'frameBytes':sum(f['frame_bytes'] for f in fs),'coreMetaBytes':sum(f['core_bytes']+f['meta_bytes'] for f in fs),
        'logicalAdvances':sum(f['logical_advances'] for f in fs),'admittedAdvances':sum(f['admitted_advances'] for f in fs),
        'applyBatchSizeHistogram':{kind:dict(sorted(collections.Counter(f['logical_advances'] for f in fs if f['kind']==kind and f['logical_advances']).items())) for kind in sorted({f['kind'] for f in fs})},
        'acceptBatchSizeHistogram':{kind:dict(sorted(collections.Counter(f['admitted_advances'] for f in fs if f['kind']==kind and f['admitted_advances']).items())) for kind in sorted({f['kind'] for f in fs})}}
data={'scope':'OFFLINE existing WAL bytes only; strict CRC/revision/length/key checks; no native/Journal or workload; full_core_meta means full encode; room_namespace_only proves no new Core/meta encoding in frame under pinned source',
'source_commit':'66a26858dd4a14df23fe5bf37a4d9c17e14be28a','walSHA':digest,'walUnchanged':True,
'all':summary(frames),'bootstrap_rev_le130':summary([f for f in frames if f['revision']<=130]),
'warm_rev131_678':summary([f for f in frames if 130<f['revision']<=678]),
'measurement_rev679_822':summary([f for f in frames if 678<f['revision']<=822]),
'after_capture_rev823plus':summary([f for f in frames if f['revision']>822]),
'core_states':{'count':len(coreStates),'distributed_hist':dict(collections.Counter(str(c['distributed']) for c in coreStates)),
'actors_hist':dict(collections.Counter(str(c['actors']) for c in coreStates)),
'matches_hist':dict(collections.Counter(str(c['matches']) for c in coreStates)),
'queued_hist':dict(collections.Counter(str(c['queued']) for c in coreStates)),
'queue_entries_hist':dict(collections.Counter(str(c['queue_entries']) for c in coreStates)),
'measurement_core_frames':[{k:v for k,v in c.items() if k!='last_now'} for c in coreStates if 678<c['revision']<=822],
'lastNowDistinct':len({c['last_now'] for c in coreStates})}}
(out/'wal-path-audit.json').write_text(json.dumps(data,indent=2)+'\n')
(out/'wal-path-frames.json').write_text(json.dumps(frames,indent=2)+'\n')
small=dict(data);small['core_states']=dict(data['core_states']);small['core_states'].pop('measurement_core_frames')
print(json.dumps(small,indent=2))
