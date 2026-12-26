from pathlib import Path
import hashlib,json,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta')
cache=root/'.cache/room-delta'
green=cache/'green'
p=green/'tests/lobby/RoomCoordinatorTest.cpp'
s=p.read_text()
s=s.replace('''                RoomApply apply{
                    large,''','''                service::room::RuntimeCommand priorCommand;
                priorCommand.kind = service::room::RuntimeCommandKind::Snapshot;
                priorCommand.incarnation = large.incarnation;
                const auto encoded = rw::encodeCommand(priorCommand);
                if (!encoded)
                    throw std::runtime_error("retained fixture command encoding failed");
                RoomApply apply{
                    large,''')
s=s.replace('''                         "already-applied-fixture-input"}});''','''                         *encoded}});''')
p.write_text(s)
files=json.loads((cache/'green-manifest.json').read_text())
patch=[]
for relative,item in files['files'].items():
    source=root/relative
    candidate=green/relative
    assert hashlib.sha256(source.read_bytes()).hexdigest()==item['red_sha256'],relative
    formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(source)],input=candidate.read_bytes(),capture_output=True,check=True)
    candidate.write_bytes(formatted.stdout)
    item['green_sha256']=hashlib.sha256(candidate.read_bytes()).hexdigest()
    patch.extend(difflib.unified_diff(source.read_text().splitlines(keepends=True),candidate.read_text().splitlines(keepends=True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'green.patch').write_text(''.join(patch))
(cache/'green-manifest.json').write_text(json.dumps(files,indent=2)+'\n')
summary={'status':'CACHE PREPARED, NOT APPLIED/COMPILED/TESTED','source_red_unchanged':True,'actual_source_git_status':subprocess.run(['git','status','--short'],cwd=root,capture_output=True,text=True,check=True).stdout,'fallback':{},'test':{}}
for name,relative,terms in [('fallback','services/lobby/src/RoomCoordinator.cpp',['reservedBytes =','reservedBytes <=','if (batch->empty())']),('test','tests/lobby/RoomCoordinatorTest.cpp',['RetainedReceiptReservationFallsBack','responseBytes = 32640','ASSERT_GT(retainedLowerBound','s.openCoordinator();'])]:
    lines=(green/relative).read_text().splitlines()
    summary[name]={'sha256':files['files'][relative]['green_sha256'],'anchors':{term:[i+1 for i,line in enumerate(lines) if term in line] for term in terms}}
(cache/'overreservation-review.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))