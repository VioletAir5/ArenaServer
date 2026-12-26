from pathlib import Path
import collections,json,re,struct

def record_structure(path):
 data=Path(path).read_bytes();assert data[:8]==b'PERFILE2','No finalized normal perf header';assert len(data)>=56
 offset,size=struct.unpack_from('<QQ',data,40);assert size>0 and offset+size<=len(data);cursor=offset;end=offset+size;counts=collections.Counter();lost=[]
 while cursor<end:
  assert cursor+8<=end;kind,misc,length=struct.unpack_from('<IHH',data,cursor);assert length>=8 and cursor+length<=end;counts[kind]+=1
  if kind==2:assert length>=24;lost.append(struct.unpack_from('<Q',data,cursor+16)[0])
  if kind==13:assert length>=16;lost.append(struct.unpack_from('<Q',data,cursor+8)[0])
  cursor+=length
 assert cursor==end and counts[9]>0
 return {'bytes':len(data),'data_offset':offset,'data_size':size,'record_counts':dict(counts),'sample_records':counts[9],'lost_counts':lost,'lost_total':sum(lost),'ends_on_record_boundary':True}

def normalized(symbol):return re.sub(r'\+0x[0-9a-fA-F]+$','',symbol.strip())

def decode(path,owner,start,end):
 header=re.compile(r'^(.*?)\s+(?:(\d+)/)?(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$');frame=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$');samples=[];current=None;lost=[];unparsed=[]
 for line in Path(path).read_text().splitlines():
  m=header.match(line)
  if m:
   if current:samples.append(current)
   current={'tid':int(m[3]),'ns':int(m[4])*1_000_000_000+int(m[5].ljust(9,'0')[:9]),'period':int(m[6]),'event':m[7],'frames':[]};continue
  if line.startswith('\t') and current:
   m=frame.fullmatch(line)
   if m:current['frames'].append({'ip':int(m[1],16),'symbol':m[2],'normalized':normalized(m[2]),'dso':m[3]})
   else:unparsed.append(line)
  elif line.strip():
   if 'LOST' in line:lost.append(line)
   else:unparsed.append(line)
 if current:samples.append(current)
 assert samples and not unparsed,{'samples':len(samples),'unparsed':unparsed[:10]};assert all(x['period']>0 for x in samples)
 families={'native_rpc':['arena::internal_rpc::','service::lobby::RoomClient::'],'authority_transaction':['LobbyAuthority::State::transact','LobbyAuthority::State::working','LobbyAuthority::State::freeze','LobbyAuthority::State::encode','RoomMigration::plan','RoomMigration::publish','LobbyAuthority::State::admit'],'authority_any':['service::lobby::LobbyAuthority::'],'coordinator':['service::lobby::RoomCoordinator::'],'worker':['service::room::RoomWorker::'],'metadata_registry':['validMetadata','reconcileTransports','OnlineRegistry::','OnlineRegistrySession::'],'wal':['arena::persistence::AtomicJournal::'],'archive':['service::lobby::ReplayArchiver::','service::lobby::ReplayArchiveStore::']}
 allocator=re.compile(r'(^|::)(?:_int_malloc|_int_free|malloc|free|calloc|realloc|__libc_malloc|__libc_free|__GI___libc_malloc|__GI___libc_free|operator new(?:\[\])?|operator delete(?:\[\])?)(?:\(|$)')
 def rank(counter,total,n):
  return [{'symbol':symbol,'samples':v[0],'sample_percent':100*v[0]/n if n else None,'period_weight':v[1],'period_percent_user_cycles':100*v[1]/total if total else None} for symbol,v in sorted(counter.items(),key=lambda x:(-x[1][1],-x[1][0],x[0]))[:40]]
 def summary(rows):
  n=len(rows);total=sum(x['period'] for x in rows);leaf={};inclusive={};family={};allocator_parents={};allocator_examples=[];source=roots=unknown=missing=0
  def add(table,key,w):v=table.setdefault(key,[0,0]);v[0]+=1;v[1]+=w
  for sample in rows:
   frames=sample['frames'];w=sample['period'];symbols=[f['normalized'] for f in frames];first=symbols[0] if symbols else '[missing frame]';add(leaf,first,w)
   for name in set(symbols):add(inclusive,name,w)
   source+=any(any(tag in name for tag in ['arena::','service::','validMetadata','reconcileTransports']) for name in symbols);roots+=any(name in ['main','_start'] for name in symbols);unknown+=any(f['ip']<65536 or f['symbol'].startswith(('0x','[unknown]')) for f in frames);missing+=not frames
   for name,needles in families.items():
    if any(any(tag in symbol for tag in needles) for symbol in symbols):add(family,name,w)
   if any(allocator.search(name) for name in symbols):add(family,'allocator_any_frame',w)
   if allocator.search(first):
    parent=next((name for name in symbols[1:] if any(tag in name for tag in ['arena::','service::','validMetadata','reconcileTransports'])),'[no captured project parent]');add(allocator_parents,parent,w)
    if len(allocator_examples)<5:allocator_examples.append({'mono_ns':sample['ns'],'period':w,'leaf':first,'captured_frames':frames[:24]})
  assert sum(v[0] for v in leaf.values())==n and sum(v[1] for v in leaf.values())==total
  return {'samples':n,'user_cycle_period_weight':total,'first_sample_ns':min((x['ns'] for x in rows),default=None),'last_sample_ns':max((x['ns'] for x in rows),default=None),'source_or_typed_project_frame_samples':source,'main_or_start_rooted_samples':roots,'unknown_or_low_frame_samples':unknown,'missing_frame_samples':missing,'sample_count_small':n<200,'leaf_disjoint_normalized':rank(leaf,total,n),'inclusive_symbols_overlap_never_add':rank(inclusive,total,n),'inclusive_project_or_typed_symbols_overlap':rank({k:v for k,v in inclusive.items() if any(x in k for x in ['arena::','service::','validMetadata','reconcileTransports'])},total,n),'source_families_overlap_per_sample_deduplicated':rank(family,total,n),'allocator_leaf_nearest_captured_project_parent_not_body_attribution':rank(allocator_parents,total,n),'allocator_leaf_stack_examples':allocator_examples}
 own=[x for x in samples if x['tid']==owner];other=collections.Counter(x['tid'] for x in samples if x['tid']!=owner)
 return {'decoded_samples':len(samples),'sample_TID_counts':dict(collections.Counter(x['tid'] for x in samples)),'owner_TID':owner,'other_TID_samples':dict(other),'lost_text':lost,'all_owner':summary(own),'owner_setup_warm':summary([x for x in own if x['ns']<start]),'owner_derived_measurement':summary([x for x in own if start<=x['ns']<=end]),'owner_after_capture_close':summary([x for x in own if x['ns']>end]),'limits':['cycles:u samples exclude kernel time and are not an owner CPU total; do not multiply by previous1778ms or current clock ticks.','Symbol+offset normalized before per-sample inclusive deduplication; inclusive/family rows overlap and cannot be added.','Project names inside typed std handlers count as captured source frames; no nearest-prefix Harness bucket is used. Captured wrappers are not proof of body CPU.','DWARF8192 user-stack capture can truncate/unwind incorrectly; source/unknown/main-root coverage and smallN are reported.','Derived helper anchor/capture-request window is not original phase S0/S1; setup/warm and close are separate.']}