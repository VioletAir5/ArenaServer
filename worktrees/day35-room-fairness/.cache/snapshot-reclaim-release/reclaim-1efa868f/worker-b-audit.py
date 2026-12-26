from pathlib import Path
import struct,zlib,hashlib,json,collections
root=Path.cwd();import sys;run=Path(sys.argv[1]).resolve();assert run.is_relative_to(root/'.cache/snapshot-reclaim-release');path=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/snapshot-reclaim-release/reclaim-1efa868f/measurement/state/room-b/room-cache-room-b/authority.wal')
before=path.stat();blob=path.read_bytes();digest=hashlib.sha256(blob).hexdigest()
u32=lambda b,o:struct.unpack_from('>I',b,o)[0];u64=lambda b,o:struct.unpack_from('>Q',b,o)[0]
crc=lambda b:zlib.crc32(b)&0xffffffff
if blob[:8]==b'ARLOBBY1':
 assert u32(blob,8)==1 and u32(blob,12)==crc(blob[:12]);offset=16;revision=0;checkpoint=0
elif blob[:8]==b'ARLOBBY2':
 assert u32(blob,8)==2 and u32(blob,24)==crc(blob[:24]);offset=28;revision=u64(blob,12);checkpoint=u32(blob,20);assert revision>0
else:raise AssertionError('unknown WAL header')
start_revision=revision;checkpointkeys=set();records={};events=[];frames=0;mutations=0;starts=0;changes=0;logical_advances=0;seenkeys=set();phase_transitions=collections.Counter();owner_name_changes=0;receipt_shrinks=0;receipt_items_removed=0
def varint(b,p):
 start=p;v=0
 for n in range(10):
  assert p<len(b);x=b[p];p+=1
  assert n!=9 or x<=1
  v|=(x&127)<<(7*n)
  if x<128:
   assert n==0 or x!=0
   return v,p
 raise AssertionError('unterminated varint')
def fields(b):
 d={};p=0
 while p<len(b):
  tag,p=varint(b,p);n,w=tag>>3,tag&7;assert n>0
  if w==0:v,p=varint(b,p)
  elif w in (1,5):
   length=8 if w==1 else 4;assert p+length<=len(b);v=b[p:p+length];p+=length
  elif w==2:
   length,p=varint(b,p);assert length<=len(b)-p;v=b[p:p+length];p+=length
  else:raise AssertionError('unsupported protobuf wire type')
  d.setdefault(n,[]).append((w,v))
 return d
def single(d,k,wire,default=0):
 vals=d.get(k)
 if not vals:return default
 assert len(vals)==1 and vals[0][0]==wire
 return vals[0][1]
def room_value(b):
 d=fields(b);assert set(d)<=set(range(1,15)) and single(d,1,0)==2
 image=fields(single(d,6,2,b''))
 out=dict(room=single(d,2,0),incarnation=single(d,3,0),owner=single(d,4,2,b'').decode(),epoch=single(d,5,0),admitted=single(d,8,0),logical=single(image,5,0),physical=single(image,1,0),cursor=single(image,3,0),lifecycle=single(d,14,0),inbox=len(d.get(10,[])),receipts=len(d.get(11,[])),migration_watermark=single(d,12,0),handoff=None)
 if 13 in d:
  h=fields(single(d,13,2,b''));assert set(h)<=set(range(1,11))
  out['handoff']=dict(id=single(h,1,0),source=single(h,2,2,b'').decode(),target=single(h,3,2,b'').decode(),source_epoch=single(h,4,0),target_epoch=single(h,5,0),abort_epoch=single(h,6,0),cutoff=single(h,7,0),phase=single(h,9,0))
 assert out['room'] and out['incarnation'] and out['epoch'] and out['owner']
 return out
while offset<len(blob):
 assert offset+24<=len(blob),'partial tail rejected'
 head=blob[offset:offset+24];assert head[:4]==b'KVTX' and u32(head,20)==crc(head[:20])
 size=u32(head,4);rev=u64(head,8);assert 0<size<=4*1024*1024 and offset+24+size<=len(blob)
 assert rev==revision if checkpoint else rev==revision+1
 body=blob[offset+24:offset+24+size];assert u32(head,16)==crc(body)
 count=u32(body,0);assert 0<count<=65536 and count<=(len(body)-4)//10
 p=4;framekeys=set()
 for _ in range(count):
  assert p+9<=len(body)
  tag=body[p];ks=u32(body,p+1);vs=u32(body,p+5);p+=9
  assert tag<=1 and 0<ks<=256 and (tag or vs==0) and p+ks+vs<=len(body)
  key=body[p:p+ks];p+=ks;value=body[p:p+vs] if tag else None;p+=vs
  assert key not in framekeys;framekeys.add(key)
  if checkpoint:assert tag and key not in checkpointkeys;checkpointkeys.add(key)
  mutations+=1
  if tag:seenkeys.add(key)
  else:seenkeys.discard(key)
  if not key.startswith(b'room-directory/room/'):continue
  if value is None:records.pop(key,None);continue
  current=room_value(value);assert key.decode()==f"room-directory/room/{current['room']}/{current['incarnation']}"
  old=records.get(key);h=current['handoff'];prior=old and old['handoff']
  if old:
   if old['owner']!=current['owner']:owner_name_changes+=1
   if current['receipts']<old['receipts']:
    receipt_shrinks+=1;receipt_items_removed+=old['receipts']-current['receipts']
   if h and prior and h['id']==prior['id'] and h['phase']!=prior['phase']:
    phase_transitions[str(prior['phase'])+'->'+str(h['phase'])]+=1
  if h and (not prior or prior['id']!=h['id']):
   starts+=1;events.append(dict(revision=rev,type='new_handoff',room=current['room'],inc=current['incarnation'],owner=current['owner'],epoch=current['epoch'],handoff=h))
  if old and (old['owner']!=current['owner'] or old['epoch']!=current['epoch']):
   changes+=1;events.append(dict(revision=rev,type='owner_epoch_change',room=current['room'],from_owner=old['owner'],from_epoch=old['epoch'],to_owner=current['owner'],to_epoch=current['epoch'],handoff=h))
  if old and old['logical']<current['logical']:logical_advances+=current['logical']-old['logical']
  records[key]=current
 assert p==len(body)
 revision=rev
 if checkpoint:checkpoint-=1
 offset+=24+size;frames+=1
assert not checkpoint and offset==len(blob)
after=path.stat();assert before.st_size==after.st_size and before.st_mtime_ns==after.st_mtime_ns and before.st_ctime_ns==after.st_ctime_ns and hashlib.sha256(path.read_bytes()).hexdigest()==digest
hist=lambda attr:dict(collections.Counter(str(r[attr]) for r in records.values()))
summary=dict(scope='Offline bytes only; no AtomicJournal constructor/flock/recovery/truncate/sync; strict WAL CRC/revision/duplicate/tag/length checks. Extracted known DirectoryRoom fields; not replacement for full production semantic decoder.',wal=str(path),wal_bytes=len(blob),wal_sha256_before=digest,wal_sha256_after=digest,unchanged=True,frames=frames,mutations=mutations,start_revision=start_revision,final_revision=revision,final_key_count=len(seenkeys),rooms=len(records),room_epoch_histogram=hist('epoch'),room_owner_histogram=hist('owner'),room_lifecycle_histogram=hist('lifecycle'),logical_histogram=hist('logical'),physical_histogram=hist('physical'),handoff_phase_histogram=dict(collections.Counter(str(r['handoff']['phase']) for r in records.values() if r['handoff'])),rooms_with_handoff=sum(r['handoff'] is not None for r in records.values()),historical_handoff_starts=starts,owner_epoch_changes=changes,actual_owner_name_changes=owner_name_changes,handoff_phase_transitions=dict(phase_transitions),receipt_shrink_writes=receipt_shrinks,receipt_items_removed=receipt_items_removed,logical_advances_in_retained_history=logical_advances,first_events=events[:12],last_events=events[-12:])
(run/'offline-wal-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
(run/'offline-wal-events.json').write_text(json.dumps(events,indent=2)+'\n')
(run/'offline-wal-rooms.json').write_text(json.dumps(list(records.values()),indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k not in ('first_events','last_events')},indent=2))
