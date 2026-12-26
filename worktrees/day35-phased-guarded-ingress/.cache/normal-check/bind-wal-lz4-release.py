from pathlib import Path
import subprocess as s, xml.etree.ElementTree as ET, hashlib,json
n=Path(__file__).resolve().parent
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
read=lambda p:json.loads(Path(p).read_bytes())
def put(p,x): Path(p).write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n')
head=s.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert not s.check_output(['git','status','--porcelain'],text=True)
pointer=read(n/'latest-release.json')
assert sha(pointer['evidence'])==pointer['sha256']
prior=read(pointer['evidence'])
s.run(['git','diff','--exit-code','--quiet',prior['source_commit'],'HEAD^'],check=True)
e={**prior,'source_commit':head,'unchanged_release_evidence':pointer}
e['ELFs']={rel:sha(Path(e['view'])/rel) for rel in prior['ELFs']}
changed={r for r in e['ELFs'] if e['ELFs'][r]!=prior['ELFs'][r]}
assert {'services/lobby/ArenaLobby','tests/lobby/arena_lobby_room_coordinator_tests','tests/lobby/arena_lobby_service_tests'} <= changed, changed
assert all(r.startswith(('services/lobby/','services/room/','tests/lobby/','tests/room/','tests/shared/')) for r in changed), changed
print('changed ELFs', sorted(changed))
client_tests=Path(e['view'])/'tests/lobby/arena_lobby_room_client_tests'
e['ELFs']['tests/lobby/arena_lobby_room_client_tests']=sha(client_tests)
e['wal_lz4_library_sha256']=sha('/usr/lib/x86_64-linux-gnu/liblz4.so.1')
reports=sorted(n.glob('arena_*-wal-lz4.xml'))
assert len(reports)==11
totals=[ET.parse(p).getroot().attrib for p in reports]
assert all(not int(row['failures']) and not int(row['disabled']) for row in totals)
e['positive_report_sha256']={str(p):sha(p) for p in reports}
e['normal_test_total']=sum(int(row['tests']) for row in totals)
assert e['normal_test_total']==99 + sum(int(ET.parse(n / (name+'-wal-lz4.xml')).getroot().get('tests')) for name in ('arena_room_wire_tests','arena_hot_offer_service_tests'))
gateway=n/'gateway-deadline-batch-positive.xml'
integration=n/'gateway-deadline-batch-integration.xml'
for path,count in ((gateway,55),(integration,9)):
    checked=ET.parse(path).getroot().attrib
    assert int(checked['tests'])==count and not int(checked['failures'])
    e['positive_report_sha256'][str(path)]=sha(path)
    e['normal_test_total']+=count
e['focused_gateway_test_sha256']=sha(gateway)
rp=n/f'release-evidence-{head[:12]}.json'
put(rp,e)
put(n/'latest-release.json',{'evidence':str(rp),'sha256':sha(rp)})
g=read(n/'graph-preflight-dispatch-publication-revert-input.json')
def changes(*args):
 output=s.check_output(['git','diff','--name-status','--no-renames',*args],text=True)
 return [dict(zip(('status','path'),line.split('\t',1))) for line in output.splitlines()]
fresh=[f['path'] for f in changes(prior['source_commit'],head)]
g.update(targetCommit=head,priorCommit=prior['source_commit'],priorReportSha256=sha(n/'graph-preflight-dispatch-publication-revert.json'),freshFiles=fresh,sourcePins={p:sha(p) for p in fresh},ordinaryValidation=e['positive_report_sha256'],changedFiles=changes(g['baselineCommit'],head),operationDescription='Strict incremental preflight of AtomicJournal WAL append encoding and Lobby runtime configuration')
put(n/'graph-preflight-wal-lz4-input.json',g)
print(head,e['normal_test_total'],sha(rp))
