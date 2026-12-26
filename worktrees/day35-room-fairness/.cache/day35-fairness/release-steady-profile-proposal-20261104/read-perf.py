from pathlib import Path
import os,subprocess,signal,time,json,struct,hashlib,collections
root=Path.cwd();out=root/'.cache/day35-fairness/release4dea-unscored-steady-profile-20261104-223944';path=out/'perf.data'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
a=dict(scope='Independent read-only audit of original record; controlled SIGINT rc=-2 remains unchanged in original evidence and runner exit1/artifactfalse retained. No header fix/salvage/native retry.',record_sha256_before=sha(path),commands=[])
b=path.read_bytes();assert b[:8]==b'PERFILE2';offset,size=struct.unpack_from('<QQ',b,40);assert size>0 and offset+size<=len(b)
cursor=offset;end=offset+size;counts=collections.Counter();lost=[]
while cursor<end:
 typ,misc,length=struct.unpack_from('<IHH',b,cursor);assert length>=8 and cursor+length<=end,(cursor,typ,length,end)
 counts[typ]+=1
 if typ==2:
  assert length>=24;lost.append(dict(kind='PERF_RECORD_LOST',count=struct.unpack_from('<Q',b,cursor+16)[0],offset=cursor))
 if typ==13:
  assert length>=16;lost.append(dict(kind='PERF_RECORD_LOST_SAMPLES',count=struct.unpack_from('<Q',b,cursor+8)[0],offset=cursor))
 cursor+=length
assert cursor==end and counts[9]>0

a['data_section']=dict(file_bytes=len(b),offset=offset,size=size,ends_exactly_on_record_boundary=cursor==end,record_type_counts=dict(counts),sample_records=counts[9],lost_records=lost,total_lost=sum(r['count'] for r in lost))
(out/'derived-profile-audit.json').write_text(json.dumps(a,indent=2)+'\n')
for label,args in [('perf-report-leaf',['/usr/local/bin/perf','report','--stdio','--no-children','--sort','comm,pid,tid,symbol','--percent-limit','0.5','-i',str(path)]),('perf-script',['/usr/local/bin/perf','script','--ns','--show-lost-events','-F','+period','-i',str(path)])]:
 begin=time.monotonic()
 with (out/(label+'.derived.log')).open('w') as log:
  p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  print(json.dumps(dict(stage=label,pid=p.pid,directory=str(out))),flush=True)
  try:code=p.wait(timeout=60)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=3)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   code=124
 row=dict(label=label,command=args,exit_code=code,elapsed_seconds=time.monotonic()-begin,pid_gone=not Path('/proc/'+str(p.pid)).exists());a['commands'].append(row)
 a['record_sha256_after']=sha(path);assert a['record_sha256_after']==a['record_sha256_before']
 (out/'derived-profile-audit.json').write_text(json.dumps(a,indent=2)+'\n');print(json.dumps(row),flush=True)
 if code:raise SystemExit(code)
a['read_tools_succeeded']=True;a['classification']='controlled SIGINT terminated, finalized readable UNscored profile; original rc=-2/runner exit1/strict artifactfalse are preserved'
(out/'derived-profile-audit.json').write_text(json.dumps(a,indent=2)+'\n');print(json.dumps(a['data_section']))