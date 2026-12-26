from pathlib import Path
import subprocess,json,time,hashlib,os,xml.etree.ElementTree as ET
root=Path.cwd();out=root/'.cache/day34-real'/('cleanup-focused-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir(parents=True)
items=[('journal','shared/persistence/arena_atomic_journal_tests',22),('migration','lobby/arena_room_migration_tests',33),('authority','lobby/arena_lobby_authority_tests',19),('codec','lobby/arena_lobby_codec_tests',11),('replay','lobby/arena_lobby_replay_tests',14),('coordinator','lobby/arena_lobby_room_coordinator_tests',15),('service','lobby/arena_lobby_service_tests',25),('worker','room/arena_room_worker_tests',17),('runtime','room/arena_room_runtime_tests',15),('query','room/arena_room_query_tests',6),('client','lobby/arena_lobby_room_client_tests',4),('legacy','lobby/arena_legacy_room_import_tests',8),('wire','room/arena_room_wire_tests',9)]
def manifest():
 names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','services','shared','tests','tools','domain','CMakeLists.txt','.clang-format'],text=True).splitlines()
 return {n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in sorted(set(names)) if (root/n).is_file() and (Path(n).suffix in ('.cpp','.h','.c','.proto','.cmake') or Path(n).name in ('CMakeLists.txt','.clang-format'))}
before=manifest();rows=[];started=time.monotonic();env=os.environ.copy();env['UBSAN_OPTIONS']='halt_on_error=1:print_stacktrace=1'
for name,rel,count in items:
 binary=root/'build/tests'/rel;xml=out/(name+'.xml');cmd=[str(binary),'--gtest_color=no','--gtest_output=xml:'+str(xml)]
 print(json.dumps(dict(starting=name,expected=count,outdir=str(out))),flush=True);t=time.monotonic()
 with (out/(name+'.log')).open('w') as f:
  try:rc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,env=env,timeout=300).returncode
  except subprocess.TimeoutExpired:rc=124
 data=ET.parse(xml).getroot().attrib if xml.exists() else {};row=dict(name=name,exit=rc,expected=count,tests=data,seconds=time.monotonic()-t,binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest());rows.append(row)
 print(json.dumps(row),flush=True)
 if rc or int(data.get('tests',0))!=count:
  print((out/(name+'.log')).read_text()[-12000:],flush=True);break
after=manifest();ok=len(rows)==len(items) and all(r['exit']==0 and int(r['tests'].get('tests',0))==r['expected'] for r in rows) and before==after
report=dict(source_hash_scope="native sources and build configuration; Python readiness lane not executed by these binaries",passed=ok,rows=rows,total_expected=sum(i[2] for i in items),seconds=time.monotonic()-started,sources_unchanged=before==after,source_hashes=before)
(out/'evidence.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(dict(passed=ok,evidence=str(out/'evidence.json'))),flush=True)
raise SystemExit(0 if ok else 1)