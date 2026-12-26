from pathlib import Path
import json,subprocess,time
root=Path.cwd();out=root/'.cache/day34-real';cache={}
for line in Path('/home/wzt/ArenaServer/build/CMakeCache.txt').read_text().splitlines():
 if '=' in line and ':' in line and not line.startswith('//'):
  name,value=line.split('=',1);cache[name.split(':',1)[0]]=value
keys=['ARENA_ENABLE_POSTGRES_TESTS','ARENA_POSTGRES_BIN','ARENA_POSTGRES_SHARE','ARENA_POSTGRES_TEST_PYTHON']
command=['cmake','-S','.','-B','build',*[f'-D{key}={cache[key]}' for key in keys]]
started=time.time_ns()
with (out/'enable-process-tests.log').open('wb') as log:code=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT).returncode
(out/'enable-process-tests.json').write_text(json.dumps({'command':command,'exit_code':code,'started_unix_ns':started,'finished_unix_ns':time.time_ns()},indent=2)+'\n')
p=out/'process-smoke-1/evidence.json';report=json.loads(p.read_text());report.update(accepted=False,test_count=0,classification='not-run: PostgreSQL integration option was disabled; CTest empty suite exit0 is not acceptance');p.write_text(json.dumps(report,indent=2)+'\n')
p=out/'run-process-smoke.py';s=p.read_text().replace("process-smoke-1'","process-smoke-2'")
s=s.replace('import hashlib,json,os,subprocess,time','import hashlib,json,os,subprocess,time\nimport xml.etree.ElementTree as ET')
s=s.replace("report.update(exit_code=code,source_after=manifest(),finished_unix_ns=time.time_ns())",'''tree=ET.parse(out/'junit.xml').getroot()
test_count=int(tree.attrib.get('tests','0'))
report.update(exit_code=code,test_count=test_count,accepted=code==0 and test_count==1,source_after=manifest(),finished_unix_ns=time.time_ns())
if test_count!=1:code=1''')
s=s.replace("{'exit_code':code,'source_unchanged'", "{'exit_code':code,'test_count':test_count,'source_unchanged'")
p.write_text(s)
print(json.dumps({'configure_exit':code,'options':{key:cache[key] for key in keys},'prior_empty_suite_accepted':False}))
raise SystemExit(code)