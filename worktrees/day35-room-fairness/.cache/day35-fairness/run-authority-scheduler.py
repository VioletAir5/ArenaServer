from pathlib import Path
import hashlib,json,subprocess,sys,time,xml.etree.ElementTree as ET
root=Path.cwd()
cache=root/'.cache/day35-fairness/authority-scheduler-proposal'
phase=sys.argv[1]
assert phase in ('red','green')
out=root/'.cache/day35-fairness'/('authority-scheduler-'+phase+'-'+time.strftime('%Y%m%d-%H%M%S'))
out.mkdir()
sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
manifest=json.loads((cache/'manifest.json').read_text())
names=list(manifest['files'])
before={n:sha(root/n) for n in names}
if phase=='red':
 for n in names[:2]:
  assert before[n]==manifest['files'][n]['sha256'], 'baseline production source changed: '+n
 mapping={'tests/lobby/LobbyAuthorityTest.cpp':'LobbyAuthorityTest-red.cpp'}
else:
 for n in names[:2]:
  assert before[n]==manifest['files'][n]['sha256'], 'baseline production source changed: '+n
 assert before[names[2]]==sha(cache/'LobbyAuthorityTest-red.cpp'), 'RED source not preserved'
 mapping={
  names[0]:'LobbyAuthority-green.cpp',
  names[1]:'LobbyAuthority-green.h',
  names[2]:'LobbyAuthorityTest-green.cpp'
 }
for n,v in mapping.items():
 (root/n).write_bytes((cache/v).read_bytes())
format_cmd=['clang-format','-style=file:/home/wzt/ArenaServer/.clang-format','-i']+[str(root/n) for n in mapping]
subprocess.run(format_cmd,check=True)
applied={n:sha(root/n) for n in names}
evidence=dict(phase=phase,head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),source_hashes_before=before,source_hashes_applied=applied,commands=[],scope='Normal day35 CMake target -j2; no inherited 377 Authority override')
(out/'start.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps({'phase':phase,'directory':str(out),'stage':'normal CMake -j2 started'}),flush=True)
def run(label,cmd,timeout):
 start=time.monotonic()
 with (out/(label+'.log')).open('w') as log:
  p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
 evidence['commands'].append(dict(label=label,command=cmd,exit_code=p.returncode,elapsed=time.monotonic()-start))
 print(json.dumps(evidence['commands'][-1]),flush=True)
 (out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
 if p.returncode:print((out/(label+'.log')).read_text()[-14000:],flush=True)
 return p.returncode
status=run('build',['cmake','--build','build','--target','arena_lobby_authority_tests','-j2'],240)
if status:sys.exit(status)
binary=root/'build/tests/lobby/arena_lobby_authority_tests'
evidence['binary_sha256']=sha(binary)
evidence['authority_library_sha256']=sha(root/'build/services/lobby/libarena_lobby_authority.a')
cmd=[str(binary),'--gtest_output=xml:'+str(out/'tests.xml')]
if phase=='red':
 cmd.append('--gtest_filter=LobbyAuthorityTest.OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl')
status=run('tests',cmd,120)
rows=[]
if (out/'tests.xml').exists():
 for t in ET.parse(out/'tests.xml').getroot().findall('.//testcase'):
  rows.append(dict(name=t.attrib['classname']+'.'+t.attrib['name'],failed=t.find('failure') is not None,skipped=t.find('skipped') is not None))
evidence['tests']=rows
evidence['source_hashes_after']={n:sha(root/n) for n in names}
evidence['sources_stable']=evidence['source_hashes_after']==applied
evidence['actual_expected_red']=phase=='red' and status!=0 and len(rows)==1 and rows[0]['failed']
evidence['green']=phase=='green' and status==0 and rows and all(not r['failed'] and not r['skipped'] for r in rows)
(out/'evidence.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps({'phase':phase,'directory':str(out),'tests':len(rows),'failed':[r['name'] for r in rows if r['failed']],'sources_stable':evidence['sources_stable'],'actual_expected_red':evidence['actual_expected_red'],'green':evidence['green']}),flush=True)
sys.exit(0 if evidence['actual_expected_red'] or evidence['green'] else 1)
