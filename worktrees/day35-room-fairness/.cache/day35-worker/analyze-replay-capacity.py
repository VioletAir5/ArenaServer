from pathlib import Path
import struct,zlib,hashlib,json,time,collections,statistics
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');base=root/'.cache/day35-fairness/native-profile-20261104-153443/state';out=root/'.cache/day35-worker'/('replay-capacity-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
def fields(b):
 def var(p):
  v=0;s=0
  while True:
   x=b[p];p+=1;v|=(x&127)<<s
   if x<128:return v,p
   s+=7
 result=collections.defaultdict(list);p=0
 while p<len(b):
  tag,p=var(p);w=tag&7;n=tag>>3
  if w==0:v,p=var(p)
  elif w==1:v=b[p:p+8];p+=8
  elif w==2:k,p=var(p);v=b[p:p+k];p+=k
  elif w==5:v=b[p:p+4];p+=4
  else:raise ValueError(w)
  result[n].append(v)
 return result
models=[]
report={'scope':'offline immutable WAL byte analysis only; no process/library loading, no build or load test','samples':[],'target':{'normal_rooms':1000,'hz':20,'measurement_seconds':60,'ticks':1200000,'with10secondwarmup_ticks':1400000}}
for path in sorted(base.rglob('authority.wal')):
 data=path.read_bytes();before=hashlib.sha256(data).hexdigest();values={};frames=0
 if data[:8]==b'ARLOBBY1':assert zlib.crc32(data[:12])==struct.unpack('>I',data[12:16])[0];pos=16
 elif data[:8]==b'ARLOBBY2':assert zlib.crc32(data[:24])==struct.unpack('>I',data[24:28])[0];pos=28
 else:raise ValueError(data[:8])
 while pos<len(data):
  h=data[pos:pos+24];assert h[:4]==b'KVTX';length,revision,crc,hcrc=struct.unpack('>IQII',h[4:]);assert zlib.crc32(h[:20])==hcrc;body=data[pos+24:pos+24+length];assert len(body)==length and zlib.crc32(body)==crc;q=4;count=struct.unpack('>I',body[:4])[0]
  for _ in range(count):
   tag=body[q];kl,vl=struct.unpack('>II',body[q+1:q+9]);q+=9;k=body[q:q+kl].decode();q+=kl;v=body[q:q+vl];q+=vl
   if tag:values[k]=v
   else:values.pop(k,None)
  assert q==len(body);pos+=24+length;frames+=1
 stats=[]
 for k,v in values.items():
  if not k.startswith('room-directory/replay/'):continue
  f=fields(v);log=fields(f[6][0]);ticks=log.get(4,[]);tick=fields(ticks[0]) if ticks else {};checkpoint=fields(log[3][0]);stats.append({'key_bytes':len(k),'value_bytes':len(v),'state_charge_lower_bound':len(k)+len(v)+128,'payload_bytes':len(f[6][0]),'ticks':len(ticks),'members':len(tick.get(3,[])),'inputs':len(tick.get(4,[])),'tick_proto_bytes':len(ticks[0]) if ticks else None,'checkpoint_proto_bytes':len(log[3][0]),'checkpoint_players':len(checkpoint.get(5,[]))})
 row={'file':str(path),'wal_bytes':len(data),'sha256':before,'sha256_unchanged':hashlib.sha256(path.read_bytes()).hexdigest()==before,'frames':frames,'live_keys':len(values),'live_kv_bytes':sum(len(k)+len(v) for k,v in values.items()),'journal_state_charge_lower_bound':sum(len(k)+len(v)+128 for k,v in values.items()),'replay_records':len(stats)}
 if stats:
  row['replay_scenarios']=dict(collections.Counter((str(x['members'])+'members/'+str(x['inputs'])+'inputs') for x in stats))
  row['replay_size_min_median_max']={key:[min(x[key] for x in stats),statistics.median(x[key] for x in stats),max(x[key] for x in stats)] for key in ['key_bytes','value_bytes','payload_bytes','tick_proto_bytes','checkpoint_proto_bytes','state_charge_lower_bound']};row['sample']=stats[:3]
 report['samples'].append(row)
report['size_only_chunk_models']=models
(out/'wal-byte-audit.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2));print(str(out))