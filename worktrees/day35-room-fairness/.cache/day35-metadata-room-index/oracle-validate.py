#!/usr/bin/env python3
"""Prepared oracle/microbenchmark; never executes without explicit --run grant."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,subprocess,time,traceback,re
ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true',required=True);ap.parse_args()
C=Path(__file__).resolve().parent;P=json.loads((C/'oracle-plan.json').read_text());sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert sha(__file__)==P['runner_sha'];assert sha(C/'metadata-oracle.cpp')==P['probe_sha']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=P['primary'],text=True).strip()==P['base_commit']
assert not subprocess.check_output(['git','status','--porcelain'],cwd=P['primary'],text=True).strip()
for n,h in (P['source_sha']|P['dependency_sha']).items():assert sha(n)==h,n
assert not any(os.environ.get(k)for k in ['LD_PRELOAD','LD_AUDIT'])
O=C/('oracle-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));O.mkdir()
resource=lambda:{'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
E={'state':'PREPARING','parent_before':resource(),'commands':[]}
def save():(O/'evidence.json').write_text(json.dumps(E,indent=2)+'\n')
def call(label,args,cwd,budget):
 argv=[x.replace('OUTPUT',str(O))for x in args];t=time.monotonic()
 with(O/(label+'.log')).open('w')as log:
  p=subprocess.Popen(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT);rec={'label':label,'argv':argv,'cwd':str(cwd),'pid':p.pid};E['commands'].append(rec);save()
  rc=p.wait()
 rec.update(rc=rc,seconds=time.monotonic()-t,pid_gone=not Path('/proc',str(p.pid)).exists());save();print(label,rc,round(rec['seconds'],3),flush=True);assert rc==0,label
print('OUTPUT',O,flush=True)
try:
 call('compile',P['compile_argv'],P['compile_cwd'],180)
 call('link',P['link_argv'],P['link_cwd'],60)
 call('run',[str(O/'metadata-oracle')],O,45)
 log=(O/'run.log').read_text();rows=re.findall(r'^ORACLE name=(\S+) old=(\d) new=(\d) expected=(\d)$',log,re.M)
 assert len(rows)==P['oracle_expected_cases']and all(a==b==c for _,a,b,c in rows)
 footer=re.findall(r'^ORACLE_FOOTER checks=(\d+) mismatches=0 cpu_sink=(\d+) cpu_calls=(\d+) physical_closed=1 system_slo=0$',log,re.M);assert len(footer)==1 and tuple(map(int,footer[0]))==(32,320,320)
 cpu=re.findall(r'^CPU_ROW round=(\d+) implementation=(old|index) rooms=1000 calls=(\d+) thread_cpu_ns=(\d+)$',log,re.M);assert len(cpu)==10
 assert sorted((int(a),b,int(c))for a,b,c,_ in cpu)==[(a,b,32)for a in range(5)for b in ['index','old']]
 E.update(state='ORACLE32_AND_PREDICATE_CPU_PASS',cpu_rows=cpu,oracle_cases=rows,footer=footer[0],system_slo=False)
except Exception as ex:E.update(state='FAILURE_PRESERVED',error=repr(ex));(O/'error.log').write_text(traceback.format_exc())
finally:
 E['sources_stable']=all(sha(n)==h for n,h in P['source_sha'].items());E['dependencies_stable']=all(sha(n)==h for n,h in P['dependency_sha'].items());E['probe_stable']=sha(C/'metadata-oracle.cpp')==P['probe_sha'];E['parent_after']=resource();E['all_children_gone']=all(x.get('pid_gone',False)for x in E['commands'])
 if E['state']=='ORACLE32_AND_PREDICATE_CPU_PASS'and not(E['sources_stable']and E['dependencies_stable']and E['probe_stable']and E['parent_before']==E['parent_after']and E['all_children_gone']):E.update(state='FAILURE_PRESERVED',error='physical/source stability failure')
 save()
print(json.dumps({'state':E['state'],'out':str(O),'error':E.get('error')}),flush=True)
raise SystemExit(0 if E['state']=='ORACLE32_AND_PREDICATE_CPU_PASS'else 1)
