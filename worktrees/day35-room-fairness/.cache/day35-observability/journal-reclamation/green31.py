from pathlib import Path
import json,hashlib,subprocess,datetime,time,os,signal,re,traceback,shutil
import xml.etree.ElementTree as ET
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=Path(__file__).resolve().parent;b=r/'build';redpath=Path((c/'active-validation.txt').read_text().strip());red=json.loads((redpath/'evidence.json').read_text());assert red['state']=='CAUSAL_PRIVATE_RED_CONFIRMED_GREEN_NOT_RUN';m=red['manifest'];sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();o=c/('green-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));o.mkdir();raw=o/'raw-gtest';raw.mkdir()
e={'state':'GREEN31_PREFLIGHT','out':str(o),'source_manifest':m,'red_evidence':str(redpath/'evidence.json'),'red_evidence_sha':sha(redpath/'evidence.json'),'forced':False,'selected':red['registered'],'old25_bodies_exact':red['old25_bodies_exact'],'source_before':red['source_before'],'formal_before':red['formal_before'],'inputs_before':red['inputs_before']};save=lambda:(o/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
fd=lambda:len(list(Path('/proc/self/fd').iterdir()));th=lambda:len(list(Path('/proc/self/task').iterdir()))
def stable():
 assert all(sha(r/p)==v for p,v in e['source_before'].items())
 assert all(sha(r/p)==v for p,v in m['files'].items())
 assert all(sha(p)==v for p,v in e['formal_before'].items())
 assert all(sha(p)==v for p,v in e['inputs_before'].items())
try:
 stable();binary=b/'tests/shared/persistence/arena_atomic_journal_tests';inv=subprocess.check_output(['ctest','--test-dir',str(b),'--show-only=json-v1'],cwd=r,text=True);(o/'inventory.json').write_text(inv);selected=[x for x in json.loads(inv)['tests'] if x.get('command') and x['command'][0]==str(binary)];assert [x['name'] for x in selected]==e['selected'] and len(selected)==31
 assert not any(p['name']=='DISABLED' and p['value'] for t in selected for p in t.get('properties',[]));e['disabled']=0
 args=['ctest','--test-dir',str(b),'--parallel','1','--verbose','--output-on-failure','--no-tests=error','--output-junit',str(o/'junit.xml'),'-R','^('+'|'.join(re.escape(n) for n in e['selected'])+')$'];env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1';env['GTEST_OUTPUT']='xml:'+str(raw)+'/'
 e['argv']=args;e['UBSAN_OPTIONS']=env['UBSAN_OPTIONS'];e['GTEST_OUTPUT']=env['GTEST_OUTPUT'];e['fd_before']=fd();e['threads_before']=th();start=time.monotonic()
 with (o/'ctest.log').open('w') as f:
  p=subprocess.Popen(args,cwd=r,env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True);e['pid']=p.pid;e['state']='GREEN31_CTEST_RUNNING';save();print(json.dumps({'stage':'GREEN31_LIVE','pid':p.pid,'out':str(o)}),flush=True)
  try:rc=p.wait(timeout=300)
  except subprocess.TimeoutExpired:
   e['forced']=True;os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
 e['rc']=rc;e['seconds']=time.monotonic()-start;e['pid_gone']=not Path('/proc',str(p.pid)).exists()
 try:os.killpg(p.pid,0);e['group_gone']=False
 except ProcessLookupError:e['group_gone']=True
 last=b/'Testing/Temporary/LastTest.log'
 if last.exists():shutil.copyfile(last,o/'LastTest.log')
 cases=ET.parse(o/'junit.xml').getroot().findall('.//testcase');assert len(cases)==31 and {x.attrib['name'] for x in cases}==set(e['selected']);failed=[x.attrib['name'] for x in cases if x.find('failure') is not None or x.find('error') is not None];skip=[x.attrib['name'] for x in cases if x.find('skipped') is not None];e['junit']={'total':31,'passed':31-len(failed)-len(skip),'failed':failed,'skipped':skip}
 rawcases=[]
 for path in raw.glob('*.xml'):rawcases.extend((str(path),x) for x in ET.parse(path).getroot().findall('.//testcase'))
 assert len(rawcases)==31 and {x.attrib['classname']+'.'+x.attrib['name'] for _,x in rawcases}==set(e['selected']);e['raw_gtest_case_count']=31
 faultlines=[line for line in (o/'ctest.log').read_text().splitlines() if '[TEST-FAULT] journal queue allocation bytes=' in line];e['actual_queue_OOM_fault_lines']=faultlines
 assert len(faultlines)==1,faultlines;nums=[int(x) for x in re.findall(r'\d+',faultlines[0].split('[TEST-FAULT]',1)[1])];assert len(nums)>=2 and 256<=nums[0]<=8192 and nums[1]>0;e['actual_queue_OOM_bytes']=nums[0];e['actual_queue_OOM_TID']=nums[1]
 oom='AtomicJournalTest.QueueAllocationFailureReleasesItsLastReaderOutsideTheGate';entry=next(x for _,x in rawcases if x.attrib['classname']+'.'+x.attrib['name']==oom);assert entry.find('failure') is None and entry.find('error') is None and entry.attrib['result']=='completed';e['queue_OOM_child_exit0_assertion_passed']=True
 stable();e['source_formal_and_inputs_stable']=True;e['red_evidence_stable']=sha(redpath/'evidence.json')==e['red_evidence_sha'];e['owned_live_elfs']=[]
 for q in Path('/proc').iterdir():
  if not q.name.isdigit():continue
  try:
   if str((q/'exe').resolve()) in [str(binary),str(redpath/'journal-red')]:e['owned_live_elfs'].append(int(q.name))
  except OSError:pass
 e['fd_after']=fd();e['threads_after']=th()
 assert rc==0 and not failed and not skip and not e['forced'] and e['pid_gone'] and e['group_gone'] and not e['owned_live_elfs'] and e['red_evidence_stable'];assert e['fd_before']==e['fd_after'] and e['threads_before']==e['threads_after'];e['state']='JOURNAL31_GREEN'
except Exception as ex:e.update(state='GREEN_FAILURE_NO_RETRY',error=repr(ex));(o/'error.log').write_text(traceback.format_exc())
finally:
 save();print(json.dumps({'state':e['state'],'out':str(o),'junit':e.get('junit'),'fault':e.get('actual_queue_OOM_fault_lines'),'error':e.get('error')}),flush=True)
 if e['state']!='JOURNAL31_GREEN':raise SystemExit(1)
