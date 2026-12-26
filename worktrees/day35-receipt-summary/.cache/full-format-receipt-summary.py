from pathlib import Path
import ast, difflib, hashlib, json, re, subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-receipt-summary')
cache=root/'.cache/receipt-summary'
sha=lambda b:hashlib.sha256(b).hexdigest()
manifest_path=cache/'source-manifest.json'
manifest=json.loads(manifest_path.read_text())
files=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomDirectory.cpp','tests/lobby/RoomMigrationTest.cpp']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==manifest['base']
assert not (cache/'source-manifest.pre-full-format.json').exists(), 'format checkpoint already exists'
(cache/'source-manifest.pre-full-format.json').write_bytes(manifest_path.read_bytes())
(cache/'task.pre-full-format.diff').write_bytes((cache/'task.diff').read_bytes())
# Lex preprocessing tokens, keeping string/character/raw literal bytes and numeric separators.
ops=sorted(['%:%:','>>=','<<=','<=>','->*','...','##','::','.*','->','++','--','<<','>>','<=','>=','==','!=','&&','||','*=','/=','%=','+=','-=','&=','^=','|=','<:',':>','<%','%>','%:'],key=len,reverse=True)
def tokens(source):
 out=[];i=0
 while i<len(source):
  if source[i].isspace():i+=1;continue
  if source.startswith('//',i):
   end=source.find('\n',i+2);i=len(source) if end<0 else end;continue
  if source.startswith('/*',i):
   end=source.find('*/',i+2);assert end>=0;i=end+2;continue
  raw=re.match(r'(?:u8|u|U|L)?R"([^ ()\\\t\r\n]{0,16})\(',source[i:])
  if raw:
   end=source.find(')'+raw.group(1)+'"',i+raw.end());assert end>=0
   end+=len(raw.group(1))+2;out.append(('raw',source[i:end]));i=end;continue
  quoted=re.match(r'(?:u8|u|U|L)?(["\x27])',source[i:])
  if quoted:
   start=i;quote=quoted.group(1);i+=quoted.end()
   while i<len(source):
    if source[i]=='\\':i+=2;continue
    if source[i]==quote:i+=1;break
    i+=1
   else:raise AssertionError('unterminated literal')
   out.append(('literal',source[start:i]));continue
  identifier=re.match(r'[A-Za-z_][A-Za-z_0-9]*',source[i:])
  if identifier:
   token=identifier.group();out.append(('identifier',token));i+=len(token);continue
  number=re.match(r'(?:[0-9]|\.[0-9])(?:[A-Za-z_0-9.\x27]|(?<=[eEpP])[+-])*',source[i:])
  if number:
   token=number.group();out.append(('number',token));i+=len(token);continue
  op=next((op for op in ops if source.startswith(op,i)),source[i]);out.append(('punct',op));i+=len(op)
 return out
def digest_tokens(items):return sha(json.dumps(items,separators=(',',':'),ensure_ascii=False).encode())
scan=ast.parse(Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/freeze-publication-wake.py').read_text())
exec(compile(ast.Module(body=[n for n in scan.body if isinstance(n,ast.FunctionDef) and n.name in ['body','tests']],type_ignores=[]),'reviewed_body_scanner','exec'))
audit={'operation':'FULL_CLANG_FORMAT14_ONLY_NO_NATIVE','format_command':['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','-i'],'files':{},'legacy_tests':{}}
for name in files:
 p=root/name;before=p.read_bytes();assert sha(before)==manifest['after'][name]
 saved=cache/'before-full-format'/name;saved.parent.mkdir(parents=True,exist_ok=True);saved.write_bytes(before)
 subprocess.run(audit['format_command']+[str(p)],check=True,cwd=root)
 after=p.read_bytes();bt=tokens(before.decode());at=tokens(after.decode());assert bt==at, name+' token mismatch'
 audit['files'][name]={'before_sha':sha(before),'after_sha':sha(after),'token_count':len(at),'tokens_sha':digest_tokens(at),'literal_tokens':sum(k in ['raw','literal'] for k,v in at),'raw_string_tokens':sum(k=='raw' for k,v in at),'all_noncomment_tokens_identical':True}
for name in ['tests/lobby/RoomMigrationTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']:
 old=tests((cache/'before'/name).read_text());new=tests((root/name).read_text());rows={}
 for key,old_body in old.items():
  assert key in new;bt=tokens(old_body);at=tokens(new[key]);assert bt==at, key
  rows[key]={'body_byte_identical':new[key]==old_body,'token_count':len(at),'tokens_sha':digest_tokens(at),'literal_tokens':sum(k in ['raw','literal'] for k,v in at)}
 exact=sum(row['body_byte_identical'] for row in rows.values())
 audit['legacy_tests'][name]={'count':len(old),'byte_identical_count':exact,'token_equivalent_count':len(rows),'tests':rows}
 manifest['old_test_bodies'][name]={'byte_identical':exact,'token_equivalent':len(rows),'added':[key for key in new if key not in old]}
 assert name!='tests/lobby/RoomCoordinatorTest.cpp' or exact==30
for name in manifest['before']:
 current=(root/name).read_bytes();manifest['after'][name]=sha(current);(cache/'green'/name).write_bytes(current)
co='services/lobby/src/RoomCoordinator.cpp';old=(cache/'before'/co).read_text();new=(root/co).read_text();sig='void requestPass() noexcept';assert body(old,old.index('{',old.index(sig)))==body(new,new.index('{',new.index(sig)))
manifest['format']='All five files pass full clang-format14 dry-run with the main project .clang-format. Previous byte-exact legacy test evidence is preserved in source-manifest.pre-full-format.json. Migration legacy33 bodies are token-equivalent including literal bytes and assertions; Co legacy30 remain byte-identical.'
manifest['format_audit']=str(cache/'full-format-token-audit.json')
manifest['format_audit_sha']=sha((json.dumps(audit,indent=2)+'\n').encode())
(cache/'full-format-token-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--dry-run','--Werror']+[str(root/name) for name in manifest['before']],cwd=root,check=True)
subprocess.run(['git','diff','--check'],cwd=root,check=True)
assert set(subprocess.check_output(['git','diff','--name-only'],cwd=root,text=True).splitlines())==set(manifest['before'])
(cache/'task.diff').write_text(subprocess.check_output(['git','diff','--']+list(manifest['before']),cwd=root,text=True))
manifest['status']='ISOLATED_FIVE_FILE_FULL_FORMAT14_TOKEN_REVIEW_READY_NOT_COMPILED_NOT_RUN'
manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({'status':manifest['status'],'after':manifest['after'],'legacy_tests':{k:{f:v[f] for f in ['count','byte_identical_count','token_equivalent_count']} for k,v in audit['legacy_tests'].items()},'audit_sha':sha((cache/'full-format-token-audit.json').read_bytes()),'manifest_sha':sha(manifest_path.read_bytes())},indent=2))
print(subprocess.check_output(['git','diff','--stat'],cwd=root,text=True))