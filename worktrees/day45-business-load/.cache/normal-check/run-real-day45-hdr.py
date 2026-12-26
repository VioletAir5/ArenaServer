
from argparse import Namespace
from contextlib import contextmanager
from pathlib import Path
import hashlib,inspect,json,os,socket,signal,subprocess,sys,tempfile,time
o=Path(__file__).resolve().parent;w=o.parents[1];main=w.parents[2];trees=w.parent
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
sys.path.insert(0,str(w/'tests/lobby'))
from ServiceStackFixture import ServiceStack,Bot

# The private normal acceptance run permits only graceful termination.
def graceful_only(process):
    process.send_signal(signal.SIGTERM)
subprocess.Popen.kill = graceful_only
rel=trees/'day35-mux-read-batching/.cache/normal-check/reader-role-release.json'
native=read(rel);b=Path(native['view'])
assert native['source_commit']=='fdf1f6cdb55a6923ec800ecb5d8ada96c4e75b39'
assert sha(rel)=='6c100fafa9051ebe2ea144a2092d8cb9b333f8f665050c7753a475c712fa16a8'
assert all(sha(b/f)==h for f,h in native['ELFs'].items())
pins=read(o/'day45-hdr-source-pins.json')
assert all(sha(w/f)==h for f,h in pins.items())
assert read(o/'day45-pure-normal.json')['passed']
pg=main/'.cache/postgresql14/root/usr'
out=o/('real-hdr-private-'+str(time.time_ns()));out.mkdir(mode=0o700)
(o/'hdr-0.10.8'/'active-live').write_text(str(out)+'\n')
args=Namespace(repository_root=w,descriptor=b/'shared/generated/rpc.desc',
    auth=b/'services/auth/ArenaAuth',lobby=b/'services/lobby/ArenaLobby',
    gateway=b/'services/gateway/app/ArenaServer',room=b/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',
    report=out/'fixture.json')
class Fixture(ServiceStack):
    def __init__(self,args):
        super().__init__(args,battle_ticks=120)
        with socket.socket() as s:
            s.bind(('127.0.0.1',0));self.mux_port=s.getsockname()[1]
        assert self.mux_port not in self.ports.values()
    def command(self,role):
        cmd,env=super().command(role)
        if role in ('gateway','lobby'):
            env.update(ARENA_LOBBY_INPUT_MUX_PORT=str(self.mux_port),
                       ARENA_LOBBY_INPUT_MUX_WINDOW='16')
        return cmd,env
def trial(seq):
    assert not subprocess.run(['pgrep','-af','[A]renaLobby|[P]ublicFairnessController.py|[p]ostgres.*(arena-|d35-public-)'],
                              stdout=subprocess.PIPE,text=True).stdout
    stack=Fixture(args);real=out/('trial-'+str(seq));result=None
    try:
        stack.setup()
        with tempfile.TemporaryDirectory(dir=out,prefix='credentials-') as temp:
            private=Path(temp)/'accounts.json'
            fd=os.open(private,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            stack.query("UPDATE arena.account SET password_digest = (SELECT password_digest FROM arena.account WHERE account_name=%s) WHERE account_name=%s", ('alice','bob'))
            with os.fdopen(fd,'w') as handle:
                json.dump({'accounts':[{'account':name,'password':stack.password} for name in ('alice','bob')]},handle)
            cmd=[sys.executable,'-B',str(w/'tools/load/BusinessLoad.py'),'--port',str(stack.ports['gateway']),
                 '--accounts-file',str(private),'--seed','91','--input-events','20','--rate','10',
                 '--max-run-seconds','60','--report-dir',str(real),'--hdr']
            p=subprocess.run(cmd,cwd=w,capture_output=True,text=True)
        assert (real/'summary.json').exists(),(p.returncode,p.stdout[:140])
        result=read(real/'summary.json')
        clean=json.loads(p.stdout.strip())
        assert clean==result and not p.stderr
        assert result['hdr']['series']['due-reply']['count']==result['samples']['intended_due_to_reply_ns']['count']
        print('trial',seq,p.returncode,result.get('reason'),result['samples']['rows'],
              result.get('normal_reconnections'),result.get('plan_sha256'),flush=True)
        return {'summary':result,'summary_sha256':sha(real/'summary.json'),
                'samples_sha256':sha(real/'requests.jsonl'),'path':str(real),'client_exit':p.returncode}
    finally:
        stack.close()
        print('trial fixture closed',seq,flush=True)
rows=[trial(i) for i in (1,2)]
assert not subprocess.run(['pgrep','-af','[A]renaLobby|[P]ublicFairnessController.py|[p]ostgres.*(arena-|d35-public-)'],stdout=subprocess.PIPE,text=True).stdout
q=out/'comparison.json'
data={'scope':'Two ordinary TCP bot journeys on fresh private Auth/Storage/Lobby/Gateway/two Rooms + PostgreSQL. Same seed and target rate.', 'plan_seed':91,
      'reader_release':{'source':native['source_commit'],'pin':sha(rel)},'source_pins':pins,
      'both_passed':all(row['summary']['passed'] and row['client_exit']==0 for row in rows),
      'trials':rows,'private_processes_reaped':True}
a,bb=(i['summary'] for i in rows)
data['same_plan']=(a['plan_sha256']==bb['plan_sha256'])
data['same_normalized_window_outcomes']=[x.get('normalized_outcomes_sha256') for x in a['windows']]==[y.get('normalized_outcomes_sha256') for y in bb['windows']] and len(a['windows'])==len(bb['windows'])==2
q.write_text(json.dumps(data,indent=2)+'\n')
print(str(q),sha(q),'passed',data['both_passed'],flush=True)
