from pathlib import Path
import collections,json,re
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/perf-owner-f0ba-direct/sample-20261105-232149');e=json.loads((p/'evidence.json').read_text());start=e['derived_window']['start_ns'];end=e['derived_window']['end_ns'];h=re.compile(r'^(.*?)\s+(?:(\d+)/)?(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$');f=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$');rows=[];cur=None
for line in (p/'perf-script.log').read_text().splitlines():
 m=h.match(line)
 if m:
  if cur:rows.append(cur)
  cur={'ns':int(m[4])*10**9+int(m[5]),'period':int(m[6]),'frames':[]}
 elif line.startswith('\t') and cur:
  m=f.fullmatch(line)
  if m:cur['frames'].append(re.sub(r'\+0x[0-9a-fA-F]+$','',m[2]))
if cur:rows.append(cur)
rows=[x for x in rows if start<=x['ns']<=end]
filters={'route_map_find':lambda s:bool(s and s[0].startswith('std::_Rb_tree<service::lobby::RoomIdentity,') and 'RoomRouteRecord' in s[0] and '::find(' in s[0]),'image_map_find':lambda s:bool(s and s[0].startswith('std::_Rb_tree<service::lobby::RoomIdentity,') and 'RuntimeImage' in s[0] and '::find(' in s[0]),'receipt_copy_allocator':lambda s:bool(s and s[0] in ['_int_malloc','__GI___libc_malloc','malloc_consolidate'] and any('RoomReceipt' in x and '_M_copy' in x for x in s))}
result={}
for name,select in filters.items():
 selected=[x for x in rows if select(x['frames'])];counts=collections.Counter();weights=collections.Counter();examples=[]
 for row in selected:
  direct=[x for x in row['frames'][1:] if x.startswith(('service::','arena::'))]
  parent=direct[0] if direct else '[no direct project frame]';counts[parent]+=1;weights[parent]+=row['period'];examples.append({'mono_ns':row['ns'],'period':row['period'],'stack':row['frames'][:18]})
 result[name]={'samples':len(selected),'period':sum(x['period'] for x in selected),'direct_project_parent':[{'symbol':k,'samples':v,'period':weights[k]} for k,v in counts.most_common()],'examples':examples[:4]}
print(json.dumps(result,indent=2));(p/'specific-parent-stacks.json').write_text(json.dumps(result,indent=2)+'\n')