from pathlib import Path
import json,difflib,hashlib
p=Path(__file__).parent
m=json.loads((p/'manifest.json').read_text())
def one(s,a,b):
 assert s.count(a)==1,(a[:100],s.count(a))
 return s.replace(a,b,1)
def region(s,a,b,fn):
 i=s.index(a);j=s.index(b,i+len(a));return s[:i]+fn(s[i:j])+s[j:]
def save(i,s):
 before=(p/f'{i}.before.cpp').read_text();f=m['files'][i]
 (p/f'{i}.observed.cpp').write_text(s)
 (p/f'{i}.patch').write_text(''.join(difflib.unified_diff(before.splitlines(True),s.splitlines(True),fromfile='a/'+f,tofile='b/'+f)))
