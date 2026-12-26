from pathlib import Path
import struct,json,hashlib,collections,statistics
base=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-worker');ns={};script=(base/'analyze-replay-capacity.py').read_text();exec(script[:script.index('models=[]')],ns);fields=ns['fields']
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-fairness/native-profile-20261104-153443/state/lobby/authority.wal');data=p.read_bytes();before=hashlib.sha256(data).hexdigest();pos=16;values={}
while pos<len(data):
 length=struct.unpack('>I',data[pos+4:pos+8])[0];b=data[pos+24:pos+24+length];q=4
 for _ in range(struct.unpack('>I',b[:4])[0]):
  tag=b[q];kl,vl=struct.unpack('>II',b[q+1:q+9]);q+=9;k=b[q:q+kl].decode();q+=kl;v=b[q:q+vl];q+=vl
  if tag:values[k]=v
  else:values.pop(k,None)
 pos+=24+length
k,v=next((k,v) for k,v in values.items() if k.startswith('room-directory/replay/'));wrapper=fields(v);room=wrapper[2][0];inc=wrapper[3][0];log=fields(wrapper[6][0]);tick=fields(log[4][0]);route=fields(values['room-directory/room/'+str(room)+'/'+str(inc)]);image=fields(route[6][0]);actor=fields(fields(image[4][0])[3][0])
def vi(n):
 b=bytearray()
 while n>=128:b.append((n&127)|128);n>>=7
 b.append(n);return bytes(b)
def var(n,v):return vi(n<<3)+vi(v) if v else b''
def msg(n,b):return vi((n<<3)|2)+vi(len(b))+b
def fixed(n,b):return vi((n<<3)|1)+b
models=[]
for chunk in [1,16,32,64]:
 first=1001;last=first+chunk-1
 checkpoint=var(1,room)+var(2,inc)+var(3,first-1)+fixed(4,actor[4][0])+b''.join(msg(5,p) for p in actor.get(5,[]))
 ticks=[var(1,1)+var(2,t)+b''.join(msg(3,m) for m in tick.get(3,[]))+fixed(5,tick[5][0]) for t in range(first,last+1)]
 payload=var(1,1)+msg(2,log[2][0])+msg(3,checkpoint)+b''.join(msg(4,t) for t in ticks)
 encoded=var(1,2)+var(2,room)+var(3,inc)+var(4,first)+var(5,last)+msg(6,payload);key='room-directory/replay/'+str(room)+'/'+str(inc)+'/'+str(first)
 charge=len(key)+len(encoded)+128
 models.append({'chunk_ticks':chunk,'checkpoint_players':len(actor.get(5,[])),'checkpoint_proto_bytes':len(checkpoint),'tick_proto_bytes':len(ticks[0]),'payload_bytes':len(payload),'value_bytes':len(encoded),'key_bytes':len(key),'charge_lower_bound_per_chunk':charge,'keys60s':1000*((1200+chunk-1)//chunk),'keys70s':1000*((1400+chunk-1)//chunk),'charge60s':1000*((1200+chunk-1)//chunk)*charge,'charge70s':1000*((1400+chunk-1)//chunk)*charge})
result={'scope':'analytical protobuf encoded-size synthesis from actual1member0input checkpoint/member/config; not live ticks or a validated replay','source_wal':str(p),'source_sha256':before,'source_unchanged':hashlib.sha256(p.read_bytes()).hexdigest()==before,'models':models,'archive_file_bytes60s_for1member0input':1000*104+1200000*(32+24),'archive_file_bytes70s_for1member0input':1000*104+1400000*(32+24),'archive_file_bytes60s_for2members0input':1000*104+1200000*(32+48)}
(base/'replay-size-models.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))