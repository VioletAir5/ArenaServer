from pathlib import Path
import argparse,datetime,hashlib,json,subprocess,os,xml.etree.ElementTree as ET
ap=argparse.ArgumentParser();ap.add_argument('--archive',required=True);a=ap.parse_args()
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-operation-fingerprint-cache')
old=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-plan-record-reuse/.cache/callers/callers-20261106-141455/evidence.json')
e=json.loads(old.read_text());archive=Path(a.archive).resolve();assert archive.is_file()
o=Path(__file__).parent/('callers-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));o.mkdir()
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
sources={str(r/p):sha(r/p) for p in ['services/lobby/src/RoomMigration.cpp','tests/lobby/RoomMigrationTest.cpp']}
x={'status':'PREFLIGHT','archive':str(archive),'archive_sha':sha(archive),'sources_before':sources,'commands':[],'suites':[],'parent_fd_before':len(list(Path('/proc/self/fd').iterdir())),'parent_threads_before':len(list(Path('/proc/self/task').iterdir()))}
def save():(o/'evidence.json').write_text(json.dumps(x,indent=2)+'\n')
def call(label,argv,cwd):
 with (o/(label+'.log')).open('w') as log:
  p=subprocess.Popen(argv,cwd=cwd,stdout=log,stderr=subprocess.STDOUT);rec={'label':label,'pid':p.pid,'argv':argv,'cwd':cwd};x['commands'].append(rec);save();print(label,p.pid,flush=True);rec['rc']=p.wait(timeout=120);rec['pid_gone']=not Path('/proc',str(p.pid)).exists()
 save();assert rec['rc']==0,(label,rec['rc']);assert rec['pid_gone']
try:
 x['inherited_inputs_before']={p:sha(p) for p in e['inputs_before']}
 assert x['inherited_inputs_before']==e['inputs_before'],'prior caller resources drifted'
 for label,n in [('AH63',63),('Co33',33)]:
  c=next(t for t in e['commands'] if t['label']=='link-'+label);cmd=c['argv'][:];matches=[v for v in cmd if v.endswith('/libarena_lobby_migration.a')];assert len(matches)==1,matches
  cmd=[str(archive) if v==matches[0] else v for v in cmd];cmd[cmd.index('-o')+1]=str(o/label);cmd=[v for v in cmd if not v.startswith('-Wl,-Map=')]+['-Wl,-Map='+str(o/(label+'.map'))]
  assert cmd.count(str(archive))==1
  call('link-'+label,cmd,c['cwd']);mt=(o/(label+'.map')).read_text();assert str(archive)+'(RoomMigration.cpp.o)' in mt;assert str(archive)+'(RoomDirectory.cpp.o)' in mt;assert matches[0]+'(' not in mt
  xml=o/(label+'.xml');call('run-'+label,[str(o/label),'--gtest_output=xml:'+str(xml)],c['cwd'])
  rt=ET.parse(xml).getroot();cases=list(rt.iter('testcase'));assert len(cases)==n;assert len({(v.get('classname'),v.get('name')) for v in cases})==n
  assert not any(v.findall('failure') or v.findall('skipped') for v in cases)
  assert 'runtime error:' not in (o/('run-'+label+'.log')).read_text()
  x['suites'].append({'label':label,'cases':len(cases),'failed':0,'skipped':0,'xml':str(xml)})
 x['inherited_inputs_after']={p:sha(p) for p in e['inputs_before']};assert x['inherited_inputs_after']==x['inherited_inputs_before'];assert sha(archive)==x['archive_sha'];assert all(sha(p)==v for p,v in sources.items())
 x['parent_fd_after']=len(list(Path('/proc/self/fd').iterdir()));x['parent_threads_after']=len(list(Path('/proc/self/task').iterdir()));assert x['parent_fd_before']==x['parent_fd_after'];assert x['parent_threads_before']==x['parent_threads_after'];x['status']='NORMAL_CALLERS_96_PASS'
except Exception as ex:
 x['status']='CALLER_GAP_PRESERVED';x['error']=repr(ex)
finally:save();print(json.dumps({'status':x['status'],'out':str(o),'error':x.get('error')}),flush=True)
raise SystemExit(0 if x['status']=='NORMAL_CALLERS_96_PASS' else 1)
