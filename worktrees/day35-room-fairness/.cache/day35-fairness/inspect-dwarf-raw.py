from pathlib import Path
import struct,json,re,collections
root=Path.cwd();f=root/'.cache/day35-fairness/current69-native-dwarf-20261104-204242/perf.data'
data=f.read_bytes();header=struct.unpack_from('<13Q',data)
print(json.dumps(dict(magic=data[:8].decode(errors='replace'),header_size=header[1],attr_size=header[2],attrs_offset=header[3],attrs_size=header[4],data_offset=header[5],declared_data_size=header[6],file_bytes=len(data),flags=list(header[9:])),indent=2))
offset=header[5];types=collections.Counter();records=0
if 0<offset<len(data):
 while offset+8<=len(data):
  typ,misc,size=struct.unpack_from('<IHH',data,offset)
  if size<8 or offset+size>len(data):break
  types[typ]+=1;records+=1;offset+=size
print(json.dumps(dict(valid_record_count=records,valid_bytes_end=offset,trailing_bytes=len(data)-offset,record_types=types)))
p=root/'.cache/day35-fairness/parse-current69-profile.py';s=p.read_text()
marker=" 'room_kernel':'service::room::RoomRuntime::step(',"
addition=""" 'coordinator_schedule':'service::lobby::RoomCoordinator::State::schedule(',
 'coordinator_worker':'service::lobby::RoomCoordinator::State::worker(',
 'coordinator_eligible':'service::lobby::RoomCoordinator::State::eligible(',
 'roomclient_nodes':'service::lobby::RoomClient::nodes(',
 'roomclient_nodeof':'service::lobby::RoomClient::nodeOf(',
 'coordinator_hint_reconcile':'service::lobby::RoomCoordinator::State::reconcileHints(',
 'coordinator_hint_cleanup':'service::lobby::RoomCoordinator::State::cleanup(',
"""
assert s.count(marker)==1;s=s.replace(marker,addition+marker);p.write_text(s)
