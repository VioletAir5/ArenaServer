from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime/.cache/archive-service/audit_adapter.py')
s=p.read_text()+r'''

def fresh_build_map(log,build):
 result={}
 for line in Path(log).read_text().splitlines():
  try:args=shlex.split(line)
  except ValueError:continue
  ci=next((i for i,a in enumerate(args) if Path(a).name in ['g++-15','g++','c++']),None)
  if ci is None or '-c' not in args[ci:] or '-o' not in args[ci:]:continue
  cwd=Path(args[1]) if args[0]=='cd' else Path(build);cmd=args[ci:];source=(cwd/cmd[cmd.index('-c')+1]).resolve();obj=(cwd/cmd[cmd.index('-o')+1]).resolve();dep,_=command_identity(line,source,obj);deps=dependency_paths(dep,cwd)
  result[str(obj)]={'source':str(source),'source_sha256':digest(source),'object':str(obj),'object_sha256':digest(obj),'dependency':str(dep),'dependency_sha256':digest(dep),'headers':{q:digest(q) for q in deps if q!=str(source)},'actual_verbose_command':line,'actual_commands':[line],'origin':str(log)}
 return result

def link_inputs(build):
 build=Path(build);links={};libraries={};objects=set()
 paths=[build/'tests/lobby/CMakeFiles/arena_lobby_service_tests.dir/link.txt',build/'services/lobby/CMakeFiles/ArenaLobby.dir/link.txt']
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

def resolved_dsos(binaries,env):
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
  if not values or not any('libstdc++' in Path(q).name for q in values) or not any('libubsan' in Path(q).name for q in values):raise ValueError('expected normal UBSan/std C++ dynamic closure absent')
  output[str(binary)]={'stdout':proc.stdout,'stderr':proc.stderr,'exit_code':proc.returncode,'resolved_real_paths_sha256':values,'virtual_vdso':'reported by kernel, no on-disk hash claimed'}
 return output
'''
p.write_text(s)