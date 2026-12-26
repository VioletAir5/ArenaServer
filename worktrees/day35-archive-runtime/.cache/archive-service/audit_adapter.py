"""Strict read-only adapter for actual cross-component compiler audit chains."""
from pathlib import Path
import hashlib,json,shlex

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def command_identity(command,source,obj):
 args=shlex.split(command);ci=next((i for i,a in enumerate(args) if Path(a).name in ['g++-15','g++','c++','gcc-15','gcc','cc']),None)
 if ci is None or '-c' not in args[ci:] or '-o' not in args[ci:]:raise ValueError('not an actual compiler -c/-o command')
 cwd=Path(args[1]) if len(args)>2 and args[0]=='cd' and '&&' in args[:ci] else None;cmd=args[ci:];out=Path(cmd[cmd.index('-o')+1])
 if cwd is None:
  if out.is_absolute():cwd=Path('/')
  elif tuple(obj.parts[-len(out.parts):])==out.parts:cwd=Path(*obj.parts[:-len(out.parts)])
  else:raise ValueError('compiler cwd cannot be proved')
 actual_source=(cwd/cmd[cmd.index('-c')+1]).resolve();actual_object=(cwd/out).resolve()
 if actual_source!=source.resolve() or actual_object!=obj.resolve():raise ValueError('compiler command source/object identity mismatch')
 dep=(cwd/cmd[cmd.index('-MF')+1]).resolve() if '-MF' in cmd else Path(str(obj)+'.d')
 return dep,cwd

def dependency_paths(dep,cwd):
 text=dep.read_text().replace(chr(92)+chr(10),' ')
 values=shlex.split(text.split(':',1)[1]);return sorted({str((cwd/Path(p)).resolve()) for p in values})

def load_actual_audits(paths):
 audits=[];seen=set();active=set();rejected=[];index={};mappings={};hashes={}
 def current(path):
  path=str(Path(path).resolve())
  if path not in hashes:hashes[path]=digest(path)
  return hashes[path]
 def visit(path):
  path=Path(path).resolve()
  if str(path) in active:raise ValueError('inherited_audit cycle: '+str(path))
  if str(path) in seen:return
  active.add(str(path));data=json.loads(path.read_text());parent=data.get('inherited_audit')
  if parent:
   parents=parent if isinstance(parent,list) else [parent]
   for value in parents:
    if not isinstance(value,str):raise ValueError('unsupported inherited_audit reference')
    q=Path(value);visit(q if q.is_absolute() else path.parent/q)
  active.remove(str(path));seen.add(str(path));audits.append((path,data))
 for p in paths:visit(p)
 for path,data in audits:
  # compiled_tus.command is only an index, never actual compiler proof.
  for row in data.get('compiled_tus',[]):
   if row.get('source') and row.get('object'):index[str(Path(row['object']).resolve())]=row['source']
  for row in data.get('actual_compile_mapping',[]):
   try:
    source=Path(row['source']).resolve();obj=Path(row['object']).resolve();source_sha=row['source_sha'];object_sha=row['object_sha'];commands=row['actual_commands']
    if not commands or not all(isinstance(c,str) for c in commands):raise ValueError('no actual compiler command')
    if current(source)!=source_sha or current(obj)!=object_sha:raise ValueError('current source/object differs from actual compilation')
    dep=cwd=None
    for command in commands:
     dep,cwd=command_identity(command,source,obj)
    if dep is None or cwd is None:raise ValueError('no command identity')
    deps=dependency_paths(dep,cwd)
    if str(source) not in deps:raise ValueError('TU dependency file omits source')
    before=data.get('dependencies_before',{});after=data.get('dependencies_after',{});headers={}
    for item in deps:
     recorded=[table[item] for table in [before,after] if item in table]
     if not recorded:raise ValueError('TU dependency absent from actual-run snapshot: '+item)
     if len(set(recorded))!=1 or current(item)!=recorded[0]:raise ValueError('TU dependency differs from actual-run snapshot: '+item)
     if item!=str(source):headers[item]=recorded[0]
    if data.get('objects_after',{}).get(str(obj),object_sha)!=object_sha:raise ValueError('object after compilation snapshot mismatch')
    mappings[str(obj)]={'source':str(source),'source_sha256':source_sha,'object':str(obj),'object_sha256':object_sha,'dependency':str(dep),'dependency_sha256':current(dep),'headers':headers,'actual_verbose_command':commands[-1],'actual_commands':commands,'origin':str(path),'origin_audit_sha256':current(path),'per_tu_dependencies':len(deps),'dependency_proof':'current own .d paths, each matched to this actual compile run before/after snapshots; no unrelated project dependency applied'}
   except (KeyError,ValueError,FileNotFoundError,OSError) as ex:rejected.append({'audit':str(path),'object':row.get('object'),'reason':str(ex)})
 report={'audit_chain':[{'path':str(p),'sha256':current(p),'actual_commands_records':len(d.get('actual_compile_mapping',[]))} for p,d in audits],'mapped_current_objects':len(mappings),'indexed_objects':len(index),'rejected_records':rejected,'compiled_tus_not_used_as_proof':True,'only_own_dependency_paths_checked':True}
 return mappings,index,report

def fresh_build_map(log,build):
 result={}
 for line in Path(log).read_text().splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  ci=next((i for i,a in enumerate(args) if Path(a).name in ['g++-15','g++','c++','gcc-15','gcc','cc']),None)
  if ci is None or '-c' not in args[ci:] or '-o' not in args[ci:]:continue
  cwd=Path(args[1]) if args[0]=='cd' else Path(build);cmd=args[ci:];source=(cwd/cmd[cmd.index('-c')+1]).resolve();obj=(cwd/cmd[cmd.index('-o')+1]).resolve();dep,_=command_identity(line,source,obj);deps=dependency_paths(dep,cwd)
  result[str(obj)]={'source':str(source),'source_sha256':digest(source),'object':str(obj),'object_sha256':digest(obj),'dependency':str(dep),'dependency_sha256':digest(dep),'headers':{q:digest(q) for q in deps if q!=str(source)},'actual_verbose_command':line,'actual_commands':[line],'origin':str(log)}
 return result

def link_inputs(build,locations=None):
 build=Path(build);links={};libraries={};objects=set()
 paths=[build/location/'CMakeFiles'/(target+'.dir')/'link.txt' for location,target in locations] if locations is not None else [build/'tests/lobby/CMakeFiles/arena_lobby_service_tests.dir/link.txt',build/'services/lobby/CMakeFiles/ArenaLobby.dir/link.txt']
 for path in paths:
  cmd=shlex.split(path.read_text());cwd=path.parents[2];links[str(path)]={'sha256':digest(path),'command':cmd}
  for arg in cmd:
   q=(cwd/arg).resolve()
   if q.is_file() and (q.suffix=='.a' or '.so' in q.name):libraries[str(q)]=digest(q)
   if q.is_file() and q.suffix=='.o':objects.add(str(q))
 for path in build.rglob('link.txt'):
  cmd=shlex.split(path.read_text());cwd=path.parents[2]
  if not cmd or Path(cmd[0]).name not in ['ar','gcc-ar','gcc-ar-15']:continue
  archives=[(cwd/a).resolve() for a in cmd if a.endswith('.a')]
  if not archives or str(archives[0]) not in libraries or archives[0].name in ['libgtest.a','libgtest_main.a']:continue
  objects.update(str((cwd/a).resolve()) for a in cmd if a.endswith('.o'))
 return links,libraries,objects

def source_rebuild_plan(missing,build,index,root):
 build=Path(build);root=Path(root);lookup={}
 for row in json.loads((build/'compile_commands.json').read_text()):
  cmd=shlex.split(row.get('command',''));cwd=Path(row['directory'])
  if '-o' in cmd:lookup[str((cwd/cmd[cmd.index('-o')+1]).resolve())]=str((cwd/row['file']).resolve())
 result=[]
 for obj in missing:
  source=Path(index.get(obj,lookup.get(obj,'')))
  if not source.is_absolute() or not source.is_file() or not source.is_relative_to(root) or source.suffix not in ['.cpp','.cc','.c']:raise ValueError('missing-object source cannot be safely planned: '+obj)
  result.append({'object':obj,'source':str(source),'source_sha256':digest(source),'planning_only':'compiled_tus/compile_commands identify what to rebuild; not used as actual compiler proof'})
 return result

def resolved_dsos(binaries,env,require_cpp_ubsan=True):
 import subprocess,re
 output={}
 for binary in binaries:
  proc=subprocess.run(['ldd',str(binary)],capture_output=True,text=True,env=env)
  if proc.returncode or 'not found' in proc.stdout or 'not found' in proc.stderr:raise ValueError('ldd unresolved dependency or command failure for '+str(binary))
  values={}
  for line in proc.stdout.splitlines():
   match=re.search(r'=>\s+(/\S+)',line) or re.match(r'\s*(/\S+)\s+\(',line)
   if match:
    path=Path(match.group(1)).resolve(strict=True);values[str(path)]=digest(path)
   elif 'linux-vdso' not in line and line.strip():raise ValueError('unparsed ldd dependency: '+line)
  if not values or (require_cpp_ubsan and (not any('libstdc++' in Path(q).name for q in values) or not any('libubsan' in Path(q).name for q in values))):raise ValueError('expected normal UBSan/std C++ dynamic closure absent')
  output[str(binary)]={'stdout':proc.stdout,'stderr':proc.stderr,'exit_code':proc.returncode,'resolved_real_paths_sha256':values,'virtual_vdso':'reported by kernel, no on-disk hash claimed'}
 return output
