from pathlib import Path
from collections import Counter
import argparse,hashlib,json,struct,zlib
from google.protobuf import descriptor_pb2,descriptor_pool,message_factory
ds=descriptor_pb2.FileDescriptorSet.FromString(Path(__file__).with_name('lobby-state.desc').read_bytes())
pool=descriptor_pool.DescriptorPool()
for proto in ds.file:
    pool.Add(proto)
DirectoryRoom=message_factory.GetMessageClass(pool.FindMessageTypeByName('arena.lobby_state.DirectoryRoom'))
CoreCheckpoint=message_factory.GetMessageClass(pool.FindMessageTypeByName('arena.lobby_state.CoreCheckpoint'))

def file_sha(path):
    with path.open('rb') as stream:
        digest=hashlib.sha256()
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
        return digest.hexdigest()

def summarize(run):
    evidence=run/'evidence.json'
    runtime=run/'runtime-audit-splice.json'
    a=json.loads(runtime.read_text())
    assert a['all_known_owned_births_gone'] and a['fixture_closed']
    assert a['evidence_sha256']==file_sha(evidence)
    path=Path(json.loads(evidence.read_text())['root'])/'state/lobby/authority.wal'
    room_prefix=b'room-directory/room/'
    counts, bytes_by_class, route_bytes_by_transition=Counter(),Counter(),Counter()
    latest_routes={}
    oldest=None
    core=None
    totals=Counter()
    with path.open('rb') as stream:
        header=stream.read(28)
        if header.startswith(b'ARLOBBY1'):
            stream.seek(16)
            assert zlib.crc32(header[:12])==struct.unpack_from('>I',header,12)[0]
            remaining=0
            revision=0
        else:
            assert header.startswith(b'ARLOBBY2')
            assert zlib.crc32(header[:24])==struct.unpack_from('>I',header,24)[0]
            revision,remaining=struct.unpack_from('>QI',header,12)
            oldest=revision
        while frame:=stream.read(24):
            kind,length,rev,checksum,head_checksum=struct.unpack('>4sIQII',frame)
            assert kind in (b'KVTX',b'KVSP') and zlib.crc32(frame[:20])==head_checksum
            payload=memoryview(stream.read(length))
            assert len(payload)==length and zlib.crc32(payload)==checksum
            checkpoint=bool(remaining)
            if checkpoint:
                assert kind==b'KVTX' and rev==revision
                remaining-=1
            else:
                assert rev==revision+1
                revision=rev
            (field_count,)=struct.unpack_from('>I',payload,0)
            index=4
            keys=set()
            tags=Counter()
            splices=0
            room_bytes=0
            for _ in range(field_count):
                tag,k,v=struct.unpack_from('>BII',payload,index)
                index+=9
                key=bytes(payload[index:index+k])
                val=payload[index+k:index+k+v]
                index+=k+v
                assert len(key)==k and len(val)==v and k and (tag or not v) and key not in keys
                keys.add(key)
                if tag==2:
                    assert key==b'authority/meta' and v>=12
                    splices+=1
                else:
                    assert tag in (0,1)
                if key.startswith(room_prefix):
                    room_bytes+=v
                    if not tag:
                        del latest_routes[key]
                        tags['removed']+=1
                        continue
                    assert tag==1
                    room=DirectoryRoom.FromString(bytes(val))
                    assert room.version==2 and key==room_prefix+f'{room.room_id}/{room.incarnation}'.encode()
                    after=(room.admitted_tick,room.image.logical_tick,room.next_sequence,room.image.cursor,room.image.tick,len(room.receipts))
                    before=latest_routes.get(key)
                    latest_routes[key]=after
                    if checkpoint:
                        continue
                    if before is None:
                        tags['created']+=1
                        route_bytes_by_transition['created']+=v
                    else:
                        assert after[0]>=before[0] and after[1]>=before[1]
                        cutoff=after[0]>before[0]
                        apply=after[1]>before[1]
                        if cutoff and apply: transition='cutoff_and_apply_same_route'
                        elif cutoff: transition='cutoff'
                        elif apply: transition='apply'
                        else: transition='other'
                        tags[transition]+=1
                        route_bytes_by_transition[transition]+=v
                elif key==b'authority/core':
                    assert tag==1
                    new_core=CoreCheckpoint.FromString(bytes(val))
                    if not checkpoint and core is not None:
                        if new_core==core:
                            tags['core_identical']+=1
                        else:
                            last_now_only=(new_core.queue.last_now!=core.queue.last_now and new_core.queue.HasField('last_now'))
                            if last_now_only:
                                canonical=CoreCheckpoint()
                                canonical.CopyFrom(new_core)
                                if core.queue.HasField('last_now'):
                                    canonical.queue.last_now.CopyFrom(core.queue.last_now)
                                else:
                                    canonical.queue.ClearField('last_now')
                                last_now_only=canonical==core
                            tags['core_last_now_only' if last_now_only else 'core_other']+=1
                    core=new_core
            assert index==length and splices==(kind==b'KVSP')
            if not checkpoint:
                totals.update(tags)
                has_cutoff=tags['cutoff'] or tags['cutoff_and_apply_same_route']
                has_apply=tags['apply'] or tags['cutoff_and_apply_same_route']
                if has_cutoff and has_apply: category='cutoff_and_apply'
                elif has_cutoff: category='cutoff'
                elif has_apply: category='apply'
                elif b'authority/core' in keys and len(keys)==1:
                    category='last_now_only' if tags['core_last_now_only'] else 'core_identical' if tags['core_identical'] else 'core_other'
                elif room_bytes: category='other_room'
                elif b'authority/meta' in keys: category='other_meta'
                else: category='other_keys'
                counts[category]+=1
                bytes_by_class[category]+=length+24
    assert not remaining and len(counts)
    return {'scope':'Retained post-checkpoint frames from closed setup WAL; excludes compacted transactions and cannot attribute wall-time stalls. Cutoff and Apply categories are based on committed route transitions. Only aggregate counts are exported.',
            'run':str(run),'source_commit':json.loads(evidence.read_text())['source_commit'],'wal_sha256':file_sha(path),'checkpoint_revision':oldest,
            'last_revision':revision,'frames':sum(counts.values()),'frame_classes':dict(counts),'bytes_by_frame_class':dict(bytes_by_class),
            'room_value_bytes_by_transition':dict(route_bytes_by_transition),'transitions':dict(totals)}
p=argparse.ArgumentParser()
p.add_argument('runs',nargs='+',type=Path)
p.add_argument('--write',type=Path,required=True)
a=p.parse_args()
data=[summarize(r) for r in a.runs]
out=json.dumps(data,indent=2)+'\n'
a.write.write_text(out)
print(out)
