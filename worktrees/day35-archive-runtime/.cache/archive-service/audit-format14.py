from pathlib import Path
import json,hashlib,subprocess,difflib,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';style=Path('/home/wzt/ArenaServer/.clang-format');tool='/usr/bin/clang-format-14';sha=lambda b:hashlib.sha256(b).hexdigest();m=json.loads((cache/'manifest.json').read_text());records=[]
# Preserve string/character/raw literals as tokens; only comments and
# token-separating whitespace are discarded. This is a formatting audit.
token=re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|(?:u8|u|U|L)?R"(?P<delim>[^()\\\s]{0,16})\([\s\S]*?\)(?P=delim)"|(?:u8|u|U|L)?"(?:\\[\s\S]|[^"\\])*"|(?:u8|u|U|L)?\'(?:\\[\s\S]|[^\'\\])*\'|[A-Za-z_][A-Za-z0-9_]*|[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?[A-Za-z_]*|::|->\*|->|\.\*|<<=|>>=|<=>|==|!=|<=|>=|&&|\|\||\+\+|--|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|\.\.\.|[^\s]')
def tokens(text):return [x.group(0) for x in token.finditer(text) if not x.group(0).startswith(('//','/*'))]
for relative,item in m['files'].items():
 assert sha((root/relative).read_bytes())==item['source_sha256'],relative
 if not relative.endswith(('.cpp','.h')):continue
 p=green/relative;before=p.read_bytes();command=[tool,'--style=file:'+str(style),'--assume-filename='+str(root/relative)];after=subprocess.run(command,input=before,capture_output=True,check=True).stdout;a=tokens(before.decode());b=tokens(after.decode());assert a==b,relative
 p.write_bytes(after);item['green_sha256']=sha(after);records.append({'path':relative,'command':command,'before_sha256':sha(before),'after_sha256':sha(after),'byte_idempotent':before==after,'noncomment_tokens_identical':True,'token_count':len(a),'token_sha256':sha(json.dumps(a,separators=(',',':')).encode())})
assert len(records)==4
patch=[]
for relative,item in m['files'].items():
 assert item['green_sha256']==sha((green/relative).read_bytes()),relative
 patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch));audit={'status':'CACHE ONLY; no product source/build/native tests changed','tool':tool,'version':subprocess.check_output([tool,'--version'],text=True).strip(),'tool_sha256':sha(Path(tool).read_bytes()),'style':str(style),'style_sha256':sha(style.read_bytes()),'stdin_actual_source_assume_filename':True,'cpp_header_files':records,'cmake_python_untouched':True,'actual6_inputs_unchanged':True};(cache/'format14-audit.json').write_text(json.dumps(audit,indent=2)+'\n');r=json.loads((cache/'review.json').read_text());r['format_proof']=str(cache/'format14-audit.json');r['format_version']=audit['version'];r['candidate_sha256']={p:x['green_sha256'] for p,x in m['files'].items()};(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps({'version':audit['version'],'files':[{k:x[k] for k in ['path','byte_idempotent','noncomment_tokens_identical','after_sha256']} for x in records],'no_source_apply':True},indent=2))