from pathlib import Path
root=Path.cwd();p=root/'.cache/room-delta/run-red.py';s=p.read_text()
s=s.replace("('red-'+time.strftime('%Y%m%d-%H%M%S'))","('red-mapfix-'+time.strftime('%Y%m%d-%H%M%S'))",1)
a=s.index(' normal={}');b=s.index(" log=(out/'build-verbose.log').read_text();",a)
s=s[:a]+''' prior=root/'.cache/room-delta/red-20261105-001327'
 old=json.loads((prior/'evidence.json').read_text())
 assert old['commands'][-1]['label']=='build-verbose' and old['commands'][-1]['exit_code']==0
 assert e['source_before']==old['source_before'],'Source changed since actual cold build'
 e['original_mapping_failure_preserved']=str(prior/'evidence.json')
 e['reused_successful_configure_build_commands']=old['commands']
 e['reused_build_log_sha256']=sha(prior/'build-verbose.log')
 (out/'build-verbose.log').write_bytes((prior/'build-verbose.log').read_bytes())
 e['inherited_normal_config']=old['inherited_normal_config']
 save()
'''+s[b:]
a=s.index("  if args and Path(args[0]).name in ('g++-15','c++','g++')");b=s.index("   dep=Path(str(objects[0])+'.d');headers={}",a)
s=s[:a]+'''  compiler=next((i for i,arg in enumerate(args) if Path(arg).name in ('g++-15','c++','g++')),None)
  if compiler is not None and '-c' in args[compiler:] and '-o' in args[compiler:]:
   cwd=Path(args[1]) if args[0]=='cd' else root/'build'
   args=args[compiler:]
   src=str((cwd/args[args.index('-c')+1]).resolve())
   obj=(cwd/args[args.index('-o')+1]).resolve()
   assert obj.is_file() and obj.is_relative_to(root/'build'),(src,obj)
   objects=[obj]
'''+s[b:]
# Use exact registered names rather than an easy-to-double-escape regex.
s=s.replace("'-R','^AtomicJournalTest\\\\.'","'-R','^('+'|'.join(re.escape(n) for n in journal)+')$'")
p=root/'.cache/room-delta/run-red-resume.py';p.write_text(s)
import ast;ast.parse(s)
print(str(p))