from pathlib import Path
import json,hashlib,re,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-observability/publication-wake'
manifest=json.loads((cache/'source-manifest.json').read_text()); sha=lambda b:hashlib.sha256(b).hexdigest()
def body(s,start):
 depth=0;quote=None;comment=None;i=start
 while i<len(s):
  c=s[i];n=s[i:i+2]
  if comment=='line':
   if c=='\n':comment=None
  elif comment=='block':
   if n=='*/':comment=None;i+=1
  elif quote:
   if c=='\\':i+=1
   elif c==quote:quote=None
  elif n=='//':comment='line';i+=1
  elif n=='/*':comment='block';i+=1
  elif c==chr(39) and i>0 and i+1<len(s) and s[i-1].isalnum() and s[i+1].isalnum():pass
  elif c in ['"',"'"]:quote=c
  elif c=='{':depth+=1
  elif c=='}':
   depth-=1
   if depth==0:return s[start:i+1]
  i+=1
 raise AssertionError('unclosed body')
def tests(s):
 result={}
 for m in re.finditer(r'\bTEST(?:_F)?\s*\(([^)]*)\)\s*\{',s,re.S):
  name=re.sub(r'\s+','',m.group(1));assert name not in result
  result[name]=body(s,m.end()-1)
 return result
manifest['after']={};manifest['old_test_bodies']={}
for p in manifest['before']:
 current=(root/p).read_bytes();manifest['after'][p]=sha(current)
 f=cache/'green'/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(current)
 if p.startswith('tests/'):
  old=tests((cache/'before'/p).read_text());new=tests(current.decode());assert all(new.get(k)==v for k,v in old.items()),p
  manifest['old_test_bodies'][p]={'old_preserved':len(old),'new_tests':[k for k in new if k not in old]}
co='services/lobby/src/RoomCoordinator.cpp';base=(cache/'before'/co).read_text();green=(root/co).read_text()
for text in [base,green]:assert text.count('void requestPass() noexcept')==1
b=body(base,base.index('{',base.index('void requestPass() noexcept')))
g=body(green,green.index('{',green.index('void requestPass() noexcept')))
assert b==g
manifest['original_requestPass_body_byte_identical']=True
assert green.count('            watchPublications();\n')==1
red=green.replace('            watchPublications();\n','',1)
(cache/'RoomCoordinator.notification-disabled-red.cpp').write_text(red)
(cache/'causal-red-only.diff').write_text(''.join(difflib.unified_diff(green.splitlines(True),red.splitlines(True),fromfile='GREEN/RoomCoordinator.cpp',tofile='RED/notification-disabled.cpp')))
manifest['causal_red']={'path':str(cache/'RoomCoordinator.notification-disabled-red.cpp'),'sha':sha(red.encode()),'only_difference':'Co pass does not register its publication subscriber; Authority API/tests remain real and compile. Original polling and all callback fences stay present.','test':'RoomCoordinator.PublicationRunsTickBeforeTheFirstPollCanBeDue','not_run':True}
manifest['status']='FIVE_SOURCE_FILES_FORMAT14_STATIC_REVIEW_READY_NOT_COMPILED_NOT_RUN'
manifest['registered_expectation']='Actual CTest inventory pending; source TEST/TEST_F counts old+new recorded, not claimed runtime.'
(cache/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
(cache/'task.diff').write_text(subprocess.check_output(['git','diff','--']+list(manifest['before']),cwd=root,text=True))
print(json.dumps(manifest,indent=2));print('MANIFEST_SHA',sha((cache/'source-manifest.json').read_bytes()))
