from argparse import Namespace
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
from http.client import HTTPConnection
import hashlib,json,re,socket,subprocess,sys,tempfile,time

source=Path(__file__).resolve().parents[2]
main=source.parents[2]
sys.path.insert(0,str(source/'tests/lobby'))
from LobbyProcessIntegrationTest import Acceptance

build_path=Path(sys.argv[1])
build=json.loads(build_path.read_text())
view=Path(build['view'])
out=build_path.parent/('ordinary-metrics'+(sys.argv[2] if len(sys.argv)>2 else '')+'.json')
prom_root=source/'.cache/day38-promtool/extracted/usr/bin'
pg=main/'.cache/postgresql14/root/usr'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert build['status']=='passed'
assert all(sha(source/name)==h for name,h in build['source_pins'].items())
assert all(sha(view/name)==h for name,h in build['artifacts'].items())
args=Namespace(repository_root=source,descriptor=view/'shared/generated/rpc.desc',
    auth=view/'services/auth/ArenaAuth',lobby=view/'services/lobby/ArenaLobby',
    gateway=view/'services/gateway/app/ArenaServer',room=view/'services/room/worker/ArenaRoom',
    pg_bin=pg/'lib/postgresql/14/bin',pg_share=pg/'share/postgresql/14',pg_lib=pg/'lib/x86_64-linux-gnu',report=out)
roles={'auth':'auth','gateway':'gateway','lobby':'lobby','room-a':'room','room-b':'room','storage':'storage'}
histograms={'arena_rpc_server_duration_seconds','arena_rpc_client_duration_seconds','arena_tick_durable_ack_lag_seconds'}
bounds=['0.001','0.005','0.01','0.025','0.05','0.1','0.2','0.5','1','2','5','10','+Inf']

class Measured(Acceptance):
    def command(self,role):
        command,env=super().command(role)
        env.update(ARENA_METRICS='1')
        env.pop('ARENA_STRUCTURED_LOG_SOCKET',None)
        return command,env

def http(port,target):
    connection=HTTPConnection('127.0.0.1',port,timeout=2)
    try:
        connection.request('GET',target)
        response=connection.getresponse()
        data=response.read(65537)
        return response.status,response.getheader('Content-Type'),data
    finally:
        connection.close()

def parse(raw,service):
    samples={}
    types={}
    for line in raw.decode().splitlines():
        if line.startswith('# TYPE '):
            _,_,name,kind=line.split()
            assert name not in types
            types[name]=kind
            continue
        if not line or line.startswith('#'):
            continue
        match=re.fullmatch(r'([a-z_][a-z0-9_]*)[{]([^}]*)[}] ([0-9]+(?:[.][0-9]+)?)',line)
        assert match,line
        name,labels,value=match.groups()
        fields=dict(re.findall(r'([a-z_]+)="([^"]+)"',labels))
        assert len(fields)==len(labels.split(',')) and fields.get('service')==service
        valid={'service'}
        if name.endswith('_bucket'):
            valid.add('le')
        if name.endswith('_results_total'):
            valid.add('status')
        assert set(fields)==valid
        key=(name,fields.get('le',fields.get('status','')))
        assert key not in samples
        samples[key]=Decimal(value)
    for family in histograms:
        assert types[family]=='histogram'
        counts=[samples[family+'_bucket',edge] for edge in bounds]
        assert counts==sorted(counts)
        assert samples[family+'_count','']==counts[-1]
        assert samples[family+'_sum','']>=0
    for direction in ('server','client'):
        name='arena_rpc_'+direction
        outcomes=[samples[name+'_results_total',str(code)] for code in range(13)]
        assert sum(outcomes)==samples[name+'_duration_seconds_count','']
    assert samples['arena_metrics_saturated','']==samples['arena_metrics_invalid_samples_total','']==0
    for current,limit in [('arena_queue_depth','arena_queue_capacity'),('arena_workers_busy','arena_workers_capacity')]:
        if (current,'') in samples or (limit,'') in samples:
            assert 0<=samples[current,'']<=samples[limit,'']
    return samples

def scrape(stack,label):
    result={}
    for role,service in roles.items():
        status,content,raw=http(stack.ports[role+'-health'],'/metrics')
        assert status==200 and content=='text/plain; version=0.0.4; charset=utf-8'
        assert 0<len(raw)<=16384
        stack.assert_no_secrets(raw.decode())
        subprocess.run([str(prom_root/'promtool'),'check','metrics'],input=raw,check=True,timeout=12,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        body=out.parent/f'{out.stem}-{label}-{role}.prom'
        body.write_bytes(raw)
        result[role]=(parse(raw,service),len(raw),sha(body))
    return result

def get_api(port,path):
    status,_,body=http(port,path)
    if status!=200:
        raise ValueError('Prometheus API HTTP '+str(status))
    value=json.loads(body)
    assert value['status']=='success'
    return value['data']

def scrape_targets(port):
    query='/api/v1/query?'+urlencode({'query':'up{job="arena"}'})
    data=get_api(port,query)
    return [float(row['value'][1]) for row in data['result']]

started=time.monotonic()
measured=Measured(args,battle_ticks=120)
prom_forced=False
try:
    measured.setup()
    before=scrape(measured,'before')
    with tempfile.TemporaryDirectory(prefix='arena-prom-') as tmp:
        directory=Path(tmp)
        with socket.socket() as available:
            available.bind(('127.0.0.1',0))
            port=available.getsockname()[1]
        conf=directory/'prometheus.json'
        conf.write_text(json.dumps({'global':{'scrape_interval':'5s','evaluation_interval':'5s'},
          'rule_files':[str(source/'deploy/prometheus/arena.rules.yml')],
          'scrape_configs':[{'job_name':'arena','static_configs':[{'targets':
           [f'127.0.0.1:{measured.ports[role+"-health"]}' for role in roles]}]}]}))
        with (out.parent/(out.stem+'-prometheus.log')).open('wb') as stream:
            prom=subprocess.Popen([str(prom_root/'prometheus'),'--config.file='+str(conf),
                                   '--storage.tsdb.path='+str(directory/'data'),
                                   '--web.listen-address=127.0.0.1:'+str(port)],
                                  stdout=stream,stderr=subprocess.STDOUT)
            try:
                measured.until(lambda:prom.poll() is None and scrape_targets(port)==[1.0]*6,
                               'Prometheus success on six real targets',15)
                journey=measured.unchanged_journey()
                settlement=measured.actual_settlement()
                after=scrape(measured,'after')
                api_rules=get_api(port,'/api/v1/rules')['groups']
                alerts=get_api(port,'/api/v1/alerts')['alerts']
                assert len(api_rules)==1 and len(api_rules[0]['rules'])==5
                assert scrape_targets(port)==[1.0]*6
            finally:
                if prom.poll() is None:
                    prom.terminate()
                    try:
                        prom.wait(8)
                    except subprocess.TimeoutExpired:
                        prom_forced=True
                        prom.kill()
                        prom.wait(4)
                assert not prom_forced and prom.returncode==0
finally:
    measured.close()
assert not measured.report.get('service_cleanup_errors')
assert not measured.report.get('cleanup_errors')
assert measured.report['cluster_cleaned']
assert measured.report['parent_fd_baseline']==measured.report['parent_fd_final']
assert {row['role'] for row in measured.report['shutdowns']}==set(roles)
assert measured.report['forced_kills']==0
summary={}
for role,(initial,_,prior_sha) in before.items():
    current,length,current_sha=after[role]
    assert initial.keys()==current.keys()
    counts={metric:int(current[metric+'_count','']-initial[metric+'_count','']) for metric in sorted(histograms)}
    assert all(v>=0 for v in counts.values())
    summary[role]={'series':len(current),'payload_bytes':length,'before_sha256':prior_sha,'after_sha256':current_sha,'sample_deltas':counts,
                   'gauges':{name:int(value) for (name,extra),value in current.items()
                     if not extra and name in {'arena_queue_depth','arena_queue_capacity','arena_workers_busy','arena_workers_capacity'}}}
assert all(summary[role]['sample_deltas']['arena_rpc_server_duration_seconds']>0 for role in ('auth','lobby','room-a','room-b','storage'))
assert all(summary[role]['sample_deltas']['arena_rpc_client_duration_seconds']>0 for role in ('gateway','auth','lobby'))
assert summary['lobby']['sample_deltas']['arena_tick_durable_ack_lag_seconds']>=120
tick_family='arena_tick_durable_ack_lag_seconds'
tick_total=summary['lobby']['sample_deltas'][tick_family]
tick_qualified=int(after['lobby'][0][tick_family+'_bucket','0.01']-before['lobby'][0][tick_family+'_bucket','0.01'])
assert 0<=tick_qualified<=tick_total
result={'scope':'One normal private six-process match and local Prometheus scrape, with structured logs disabled.',
        'healthy_shutdowns':len(measured.report['shutdowns']),'forced_kills':0,
        'postgres_cleaned':True,'prometheus_shutdown':0,'prometheus_successful_targets':6,
        'prometheus_loaded_rules':5,'observed_alert_states':[dict(name=a['labels']['alertname'],state=a['state']) for a in alerts],
        'sampled_tick_ack_count':tick_total,'tick_ack_at_most_10ms':tick_qualified,
        'total_series':sum(role['series'] for role in summary.values()),
        'all_endpoint_metrics_passed_promtool':True,'fixed_cardinality':True,'standalone_schema_allowlist':True,
        'two_real_bots':journey['tcp_and_websocket'],'real_postgres_ack':settlement['real_postgres_ack'],
        'final_tick':settlement['final_tick'],'services':summary,'elapsed_s':time.monotonic()-started,
        'standard_evidence_sha256':sha(build_path),'one_hour_runtime':False}
out.write_text(json.dumps(result,indent=2)+chr(10))
print(json.dumps(result,ensure_ascii=False))
