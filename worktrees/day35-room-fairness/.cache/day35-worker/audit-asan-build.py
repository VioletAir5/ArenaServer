from pathlib import Path
import json,subprocess,shlex,hashlib,sys,os,time
out=Path(sys.argv[1]);pre=json.loads((out/'pre-run.json').read_text());root=Path(pre['source_root']);build=Path(pre['build_root']);sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
entries=json.loads((build/'compile_commands.json').read_text());actual=[];deps=set();missing=[]
for entry in entries:
 args=shlex.split(entry['command']);obj=Path(entry['directory'])/args[args.index('-o')+1]
 if not obj.is_file():continue
 source=Path(entry['file']);dep=Path(str(obj)+'.d');sources=[]
 if dep.is_file():
  text=dep.read_text().replace('\\\n',' ');sources=shlex.split(text.partition(':')[2])
 else:missing.append(str(dep))
 for name in [str(source)]+sources:
  p=Path(name)
  if not p.is_absolute():p=Path(entry['directory'])/p
  if p.is_file():deps.add(p.resolve())
 actual.append({'translation_unit':str(source),'source_sha256':sha(source),'object':str(obj),'object_sha256':sha(obj),'command':entry['command'],'directory':entry['directory'],'asan_and_ubsan_flags':('-fsanitize=address,undefined' in args or ('-fsanitize=address' in args and '-fsanitize=undefined' in args))})
tracked=[];generated=[];external=[];changed=[];untracked=[]
for p in sorted(deps):
 key=str(p)
 if key in pre['pre_hashes']:
  value=sha(p);row={'file':key,'sha256':value};tracked.append(row)
  if value!=pre['pre_hashes'][key]:changed.append(key)
 elif p.is_relative_to(build):generated.append({'file':key,'sha256':sha(p)})
 elif p.is_relative_to(root):untracked.append(key)
 else:external.append(key)
binary=build/'tests/room/arena_room_worker_tests';linkfile=build/'tests/room/CMakeFiles/arena_room_worker_tests.dir/link.txt';link=shlex.split(linkfile.read_text());libs=[]
for arg in link:
 p=Path(arg)
 if not p.is_absolute():p=build/'tests/room'/p
 if p.is_file() and (p.suffix in ['.a','.so'] or '.so.' in p.name):libs.append({'file':str(p.resolve()),'sha256':sha(p),'inside_sanitizer_build':p.resolve().is_relative_to(build)})
ldd=subprocess.run(['ldd',str(binary)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,check=True)
(out/'ldd.log').write_text(ldd.stdout)
for line in ldd.stdout.splitlines():
 for word in line.split():
  if word.startswith('/'):
   p=Path(word)
   if p.is_file() and not any(row['file']==str(p.resolve()) for row in libs):libs.append({'file':str(p.resolve()),'sha256':sha(p),'inside_sanitizer_build':False})
audit={'scope':'only actual built TUs and dependency files; parallel uncompiled Authority changes excluded','compiled_tu_count':len(actual),'translation_units':actual,'tracked_actual_dependencies':tracked,'generated_dependencies':generated,'external_header_dependencies':external,'untracked_project_dependencies':untracked,'missing_dependency_files':missing,'changed_actual_sources':changed,'project_and_gtest_actual_sources_stable':not changed and not untracked and not missing,'all_actual_tus_have_asan_ubsan':all(row['asan_and_ubsan_flags'] for row in actual),'libraries':libs,'linked_static_libraries_all_from_this_asan_build':any(row['file'].endswith('.a') for row in libs) and all(row['inside_sanitizer_build'] for row in libs if row['file'].endswith('.a')),'binary_sha256':sha(binary),'link_command':linkfile.read_text(),'sanitizer_runtime_present':'libasan' in ldd.stdout and 'libubsan' in ldd.stdout,'test_not_started':True}
(out/'compiled-scope-audit.json').write_text(json.dumps(audit,indent=2)+'\n');print(json.dumps({k:v for k,v in audit.items() if k not in ['translation_units','tracked_actual_dependencies','generated_dependencies','external_header_dependencies','libraries','link_command']},indent=2))