import shlex,re

def parsed_compile_entries():
 rows=json.loads((build/'compile_commands.json').read_text());mapped={}
 for row in rows:
  argv=shlex.split(row['command']);obj=(Path(row['directory'])/argv[argv.index('-o')+1]).resolve()
  mapped[str(obj)]={**row,'object':str(obj)}
 return mapped

def dependency_paths(obj):
 dep=Path(str(obj)+'.d')
 if not dep.exists():raise RuntimeError('missing real compiler dependency file: '+str(dep))
 text=dep.read_text().replace(chr(92)+chr(10),' ');body=text.split(':',1)[1]
 return [str(Path(x).resolve()) for x in shlex.split(body) if Path(x).is_file()]

def validation_artifacts():
 binaries={str(build/base/name) for base,name in binary_specs}
 libraries={};objects=set();links={};ar_scripts={}
 for f in build.rglob('link.txt'):
  lines=f.read_text().splitlines()
  if not lines:continue
  argv=shlex.split(lines[0]);cwd=f.parent.parent.parent
  if argv and Path(argv[0]).name.endswith('ar') and len(argv)>2:
   archive=(cwd/argv[2]).resolve();ar_scripts[str(archive)]={(cwd/x).resolve() for x in argv[3:] if x.endswith('.o')}
 for base,target in target_specs:
  cwd=build/base;f=cwd/'CMakeFiles'/(target+'.dir')/'link.txt';argv=shlex.split(f.read_text());links[target]=argv
  objects.update((cwd/x).resolve() for x in argv if x.endswith('.o'))
  for item in argv:
   if item.endswith('.a') or '.so' in item:
    path=(cwd/item).resolve() if not Path(item).is_absolute() else Path(item)
    if path.is_file():libraries[str(path)]=sha(path)
    if item.endswith('.a'):
     assert str(path) in ar_scripts, 'archive objects not mapped: '+str(path)
     objects.update(ar_scripts[str(path)])
 dynamic={}
 for binary in sorted(binaries):
  result=subprocess.run(['ldd',binary],capture_output=True,text=True,check=True)
  for line in result.stdout.splitlines():
   for word in line.split():
    if word.startswith('/') and Path(word).is_file():dynamic[word]=sha(word)
 entries=parsed_compile_entries();tus=[];deps=set();impacted=[]
 log=(out/'build.log').read_text(errors='replace')
 changed_inputs={str(root/f) for f in evidence['changed_inputs']}
 generated_cpp=build/'services/lobby/generated/lobby_state.pb.cc';generated_h=build/'services/lobby/generated/lobby_state.pb.h'
 if evidence.get('generated_proto_changed',True):
  changed_inputs.update([str(generated_cpp),str(generated_h)])
 for obj in sorted(objects):
  row=entries.get(str(obj));assert row, 'object lacks compile command: '+str(obj)
  actual_deps=dependency_paths(obj);deps.update(actual_deps)
  item={'source':row['file'],'source_sha256':sha(row['file']),'object':str(obj),'object_sha256':sha(obj),'command':row['command'],'dependencies':actual_deps}
  tus.append(item)
  if row['file'] in changed_inputs or changed_inputs.intersection(actual_deps):
   commands=[line for line in log.splitlines() if '/g++-15 ' in line and ' -c ' in line and line.rstrip().endswith(' '+row['file'])]
   assert commands,'changed input TU not actually freshly compiled: '+row['file']
   impacted.append({'source':row['file'],'source_sha256':item['source_sha256'],'actual_verbose_compile_commands':commands,'object':str(obj),'prior_object_sha256':evidence['prior_objects'].get(str(obj)),'new_object_sha256':item['object_sha256'],'changed_dependencies':sorted(changed_inputs.intersection(actual_deps))})
 required_cpp={str(root/f) for f in evidence['changed_inputs'] if f.endswith('.cpp')};assert required_cpp.issubset({x['source'] for x in impacted})
 protoc=[line for line in log.splitlines() if 'protoc' in line and 'lobby_state.proto' in line]
 if evidence.get('generated_proto_changed',True):
  assert protoc,'changed proto has no actual protoc command in verbose build log'
 else:
  assert {str(generated_cpp):sha(generated_cpp),str(generated_h):sha(generated_h)}==evidence['inherited_generated_proto']['generated_proto'], 'reused generated source/header bytes changed'
 return {'definition':'all actual direct executable objects plus members of exact linked static archives, not execution coverage','binaries':{f:sha(f) for f in sorted(binaries)},'libraries':libraries,'external_dynamic_libraries':dynamic,'link_argv':links,'translation_units':tus,'dependency_sha256':{p:sha(p) for p in sorted(deps)},'fresh_changed_tu_mapping':impacted,'proto_generation_commands':protoc,'reused_generated_provenance':evidence.get('inherited_generated_proto'),'generated_proto':{str(generated_cpp):sha(generated_cpp),str(generated_h):sha(generated_h)},'compile_commands_sha256':sha(build/'compile_commands.json')}

def observed_processes():
 rows={}
 for p in Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   fields=(p/'stat').read_text().rsplit(') ',1)[1].split();rows[int(p.name)]=(int(fields[1]),int(fields[2]),fields[19])
  except (FileNotFoundError,ProcessLookupError,PermissionError,ValueError,IndexError):continue
 return rows

def owned_snapshot(pid,owned):
 rows=observed_processes();parents={pid}|set(owned)
 while True:
  added={q for q,(pp,pg,start) in rows.items() if pp in parents or pg==pid}
  if added.issubset(parents):break
  parents.update(added)
 for q in parents:
  if q in rows:owned.setdefault(q,rows[q][2])
 return {q:row for q,row in rows.items() if row[1]==pid or (q in owned and owned[q]==row[2])}
