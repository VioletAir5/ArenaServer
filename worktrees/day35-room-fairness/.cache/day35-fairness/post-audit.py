from pathlib import Path
import subprocess,shlex,hashlib,json,time,re
root=Path.cwd();cache=root/'.cache/day35-fairness';built=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/build/tests/lobby');out=cache/('post-audit-'+time.strftime('%Y%m%d-%H%M%S'));out.mkdir()
opts={}
for line in (built/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/flags.make').read_text().splitlines():
 if ' = ' in line:
  k,v=line.split(' = ',1);opts[k]=shlex.split(v)
cmd=['/usr/bin/g++-15']+opts['CXX_DEFINES']+opts['CXX_INCLUDES']+opts['CXX_FLAGS']+['-c',str(cache/'inspect-preserved.cpp'),'-o',str(out/'inspect.o')]
link=shlex.split((built/'CMakeFiles/arena_lobby_room_coordinator_tests.dir/link.txt').read_text());link[link.index('CMakeFiles/arena_lobby_room_coordinator_tests.dir/RoomCoordinatorTest.cpp.o')]=str(out/'inspect.o');link[link.index('-o')+1]=str(out/'inspect');link=[s for s in link if 'libgtest_main.a' not in s]
for label,args in [('compile',cmd),('link',link)]:
 with (out/(label+'.log')).open('w') as log:r=subprocess.run(args,cwd=built if label=='link' else root,stdout=log,stderr=subprocess.STDOUT,timeout=90)
 if r.returncode:print((out/(label+'.log')).read_text()[-6000:]);raise SystemExit(r.returncode)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
reports=[]
for run in ['native-baseline-20261104-152418','native-baseline-20261104-152706','native-profile-20261104-153443','native-status-20261104-153923']:
 path=cache/run/'state/lobby';target=out/run;before=sha(path/'authority.wal');args=[str(out/'inspect'),str(path),str(target)]
 with (out/(run+'.log')).open('w') as log:r=subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,timeout=15)
 result=dict(run=run,exit_code=r.returncode,original_wal_sha256=before,original_unchanged=before==sha(path/'authority.wal'),summary=(out/(run+'.log')).read_text());reports.append(result);print(json.dumps(result),flush=True)
profile=cache/'native-profile-20261104-153443';args=['/usr/local/bin/perf','script','-i',str(profile/'perf.data')]
with (out/'perf-script.log').open('w') as log:r=subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,timeout=30)
blocks=[p for p in re.split(r'\n\s*\n',(out/'perf-script.log').read_text()) if re.search(r'^baseline\s',p,re.M)]
patterns=['LobbyAuthority::State::transact','LobbyAuthority::State::working','validMetadata','LobbyAuthority::State::freeze','OnlineRegistry::restore','AtomicJournal::State::process','RoomCoordinator::State::pass','RoomWorker::State::execute','RoomRuntime::step']
hits={p:sum(p in b for b in blocks) for p in patterns};perf=dict(exit_code=r.returncode,samples_parsed=len(blocks),inclusive_sample_hits=hits,overlapping_categories=True,method='unweighted sampled callchain membership, not additive/self CPU percentages');print(json.dumps(perf),flush=True)
(out/'audit.json').write_text(json.dumps(dict(reports=reports,perf=perf),indent=2)+'\n');print(str(out/'audit.json'))