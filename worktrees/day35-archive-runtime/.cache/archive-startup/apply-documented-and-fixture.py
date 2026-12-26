from pathlib import Path
import hashlib,json,re
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
original=(c/'ReplayArchiver.fixed-231c.cpp').read_text()
doc=r/'.cache/archive-runtime/ReplayArchiver.documented.cpp'
assert hashlib.sha256(doc.read_bytes()).hexdigest()=='dbcd9e4d1b948e5e084cc556676b9ef1301a40e0dee03b4b3750328be78cd4f0'
def tokens(s):
 out=[];i=0
 while i<len(s):
  if s[i].isspace():i+=1;continue
  if s.startswith('//',i):
   end=s.find('\n',i+2);i=len(s) if end<0 else end+1;continue
  if s.startswith('/*',i):
   end=s.find('*/',i+2);assert end>=0;i=end+2;continue
  if s[i] in ['"',"'"]:
   quote=s[i];j=i+1
   while j<len(s):
    if s[j]=='\\':j+=2;continue
    if s[j]==quote:j+=1;break
    j+=1
   out.append(s[i:j]);i=j;continue
  m=re.match(r'[A-Za-z_0-9]+|<=>|>>=|<<=|->\*|\.\.\.|::|->|\+\+|--|&&|\|\||==|!=|<=|>=|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|.',s[i:])
  assert m;out.append(m[0]);i+=len(m[0])
 return out
old=tokens(original);new=tokens(doc.read_text());assert old==new
report={'fixed_sha256':hashlib.sha256((c/'ReplayArchiver.fixed-231c.cpp').read_bytes()).hexdigest(),'documented_sha256':hashlib.sha256(doc.read_bytes()).hexdigest(),'token_count':len(old),'tokens_sha256':hashlib.sha256(json.dumps(old).encode()).hexdigest(),'identical_noncomment_tokens':True}
(c/'documented-tokens.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
p=r/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text();start=s.index('    AutomaticArchiverPublishesRealStoreWalAndPreservesExportBytes');end=s.index('\nTEST_F(',start);scope=s[start:end]
needle='return authority->snapshot()->directory->archive(id) !=\n                   nullptr;'
assert needle in scope
scope=scope.replace(needle,'return authority->snapshot()->directory->archive(id) !=\n                   nullptr && archiver->stats().publishedGroups>0 && archiver->stats().pending==0;',1)
s=s[:start]+scope+s[end:];p.write_text(s)
(r/'services/lobby/src/ReplayArchiver.cpp').write_bytes(doc.read_bytes())