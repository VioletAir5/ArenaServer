from pathlib import Path
import re,json,hashlib,difflib,subprocess
c=Path(__file__).resolve().parent;r=c.parents[1]
def tokens(s):
 out=[];i=0
 while i<len(s):
  if s[i].isspace():i+=1;continue
  if s.startswith('//',i):
   end=s.find('\n',i+2);i=len(s) if end<0 else end+1;continue
  if s.startswith('/*',i):
   end=s.find('*/',i+2);assert end>=0;i=end+2;continue
  # C++ pp-numbers admit digit separators; their apostrophes are not
  # character literals and must never swallow intervening source/comments.
  if s[i].isdigit() or (s[i]=='.' and i+1<len(s) and s[i+1].isdigit()):
   j=i+1
   while j<len(s):
    if s[j].isalnum() or s[j] in "_.'":j+=1;continue
    if s[j] in '+-' and s[j-1] in 'eEpP':j+=1;continue
    break
   out.append(s[i:j]);i=j;continue
  if s[i] in ['"',"'"]:
   quote=s[i];j=i+1
   while j<len(s):
    if s[j]=='\\':j+=2;continue
    if s[j]==quote:j+=1;break
    j+=1
   out.append(s[i:j]);i=j;continue
  m=re.match(r'[A-Za-z_][A-Za-z_0-9]*|<=>|>>=|<<=|->\*|\.\.\.|::|->|\+\+|--|&&|\|\||==|!=|<=|>=|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|.',s[i:])
  assert m;out.append(m[0]);i+=len(m[0])
 return out
assert tokens("10'000'000'000LL") == ["10'000'000'000LL"]
assert tokens("x='a'; // comment\ny=1'000;") == ['x','=','\'a\'',';','y','=','1\'000',';']
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
report={'lexer_revision':2,'corrected_gap':'v1 interpreted C++ digit separators as character literals, swallowing whitespace/comments in source','formatter':subprocess.check_output(['/usr/bin/clang-format','--version'],text=True).strip(),'style_path':'/home/wzt/ArenaServer/.clang-format','style_sha':sha(Path('/home/wzt/ArenaServer/.clang-format')),'files':{},'comment_proofs':{}}
files=['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp']
for rel in files:
 before=c/'pre-format14'/Path(rel).name;after=r/rel;a=tokens(before.read_text());b=tokens(after.read_text())
 diff=[{'kind':kind,'before':a[i:j],'after':b[k:l]} for kind,i,j,k,l in difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if kind!='equal']
 report['files'][rel]={'before_sha':sha(before),'after_sha':sha(after),'token_count':len(a),'identical_tokens':a==b,'differences':diff[:10]}
for name,old,new in [('authority',c/'LobbyAuthority.candidate.cpp',c/'LobbyAuthority.documented.cpp'),('archiver',c/'ReplayArchiver.fixed-231c.cpp',r/'.cache/archive-runtime/ReplayArchiver.documented.cpp')]:
 a=tokens(old.read_text());b=tokens(new.read_text());report['comment_proofs'][name]={'before_sha':sha(old),'after_sha':sha(new),'token_count':len(a),'identical_tokens':a==b}
(c/'format14-token-proof.corrected.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
assert all(v['identical_tokens'] for v in report['files'].values())
assert all(v['identical_tokens'] for v in report['comment_proofs'].values())
subprocess.run(['/usr/bin/clang-format','--style=file','--dry-run','--Werror',*[str(r/f) for f in files]],cwd=r,check=True)