from pathlib import Path
from types import SimpleNamespace
import asyncio,json,os,signal,sys,time
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config'
sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests/storage'))
from StorageMigrationTest import Cluster,run,require
from shared.runtime.protocol import Protocol
from shared.runtime.rpc import Client,RpcError,UNAVAILABLE
args=SimpleNamespace(pg_bin=main/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',pg_share=main/'.cache/postgresql14/root/usr/share/postgresql/14',pg_lib=None)
cluster=Cluster(args);process=None;database='arena_day_config';report={'passed':False}
def config(version=1,ready=True):
    return dict(version=str(version),desiredReady=ready,drainGraceMs=1000,nodes=[dict(service='storage',nodeId='node-a',host='127.0.0.1',port=7105,ready=True)])
async def http(port,path):
    reader,writer=await asyncio.open_connection('127.0.0.1',port)
    writer.write(('GET '+path+' HTTP/1.1\r\nHost: localhost\r\n\r\n').encode());await writer.drain()
    data=await reader.read();writer.close();await writer.wait_closed()
    header,body=data.split(b'\r\n\r\n',1)
    return int(header.split(b' ')[1]),json.loads(body)
async def until(fn,timeout=5):
    end=time.monotonic()+timeout
    while True:
        value=await fn()
        if value:return value
        require(time.monotonic()<end,'condition timeout');await asyncio.sleep(.02)
async def execute():
    global process
    path=cluster.root/'runtime.json';path.write_text(json.dumps(config()))
    token='private-config-fixture-'+'z'*40
    env=cluster.environment(database);env.update(ARENA_RUNTIME_CONFIG=str(path),ARENA_HEALTH_PORT='0',ARENA_NODE_ID='node-a',ARENA_INTERNAL_TOKEN=token,PYTHONDONTWRITEBYTECODE='1')
    process=await asyncio.create_subprocess_exec(str(main/'.cache/storage-venv/bin/python'),'-m','services.storage.server','--descriptor',str(root/'build/shared/generated/rpc.desc'),'--port','0','--workers','2',cwd=root,env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    line=await asyncio.wait_for(process.stdout.readline(),8)
    if not line: raise RuntimeError((await process.stderr.read()).decode())
    startup=json.loads(line);report['startup']=startup;port=startup['health_port']
    async def ready():
        code,state=await http(port,'/health/ready');return state if code==200 else None
    report['ready']=await until(ready)
    protocol=Protocol(root/'build/shared/generated/rpc.desc');client=Client(protocol,'127.0.0.1',startup['port'],service_token=token)
    request=protocol.message('arena.storage.FindAccountRequest')(account_name='alice').SerializeToString()
    await client.call('account.find',request,timeout=1)
    path.write_text('{');process.send_signal(signal.SIGHUP)
    async def rejected():
        _,state=await http(port,'/health/config');return state if state['reload']['rejected'] else None
    bad=await until(rejected);require(bad['config_version']==1 and bad['ready'],'bad config changed readiness')
    path.write_text(json.dumps(config(2,False)));process.send_signal(signal.SIGHUP)
    async def offline():
        code,state=await http(port,'/health/ready');return state if code==503 and state['config_version']==2 else None
    report['notready']=await until(offline)
    require((await http(port,'/health/alive'))[0]==200,'manualoffline killed alive')
    try:await client.call('account.find',request,timeout=1)
    except RpcError as error:require(error.status==UNAVAILABLE,'wrong gate error')
    else:raise AssertionError('offline admitted business')
    path.write_text(json.dumps(config(3,True)));process.send_signal(signal.SIGHUP)
    await until(ready);await client.call('account.find',request,timeout=1)
    stopped=run([cluster.tool('pg_ctl'),'-D',cluster.data,'-m','fast','-w','-t','15','stop'],cluster.base,timeout=20);require(stopped.returncode==0,'stop PG')
    async def dependencydown():
        code,state=await http(port,'/health/ready');return state if code==503 and not state['dependency_ready'] else None
    report['pg_down']=await until(dependencydown)
    require((await http(port,'/health/alive'))[0]==200,'DBdown killed alive')
    options=f"-c listen_addresses='' -c unix_socket_directories='{cluster.socket}' -c unix_socket_permissions=0700 -c port=5432 -c max_connections=16 -c log_min_messages=warning -c timezone=UTC"
    started=run([cluster.tool('pg_ctl'),'-D',cluster.data,'-l',cluster.log,'-w','-t','15','-o',options,'start'],cluster.base,timeout=20);require(started.returncode==0,'restart PG')
    report['recovered']=await until(ready,8);await client.call('account.find',request,timeout=1)
    process.terminate();out,error=await asyncio.wait_for(process.communicate(),8)
    require(process.returncode==0,'stop failed '+error.decode())
    lines=[json.loads(line) for line in out.splitlines()]
    report['shutdown']=lines;require(lines[-1]['pool']['checked_out']==0 and lines[-1]['pool']['closed'],'pool leak')
    require(any(line.get('state')=='draining' and not line['ready'] for line in lines),'missing notready-before-drain')
    report['passed']=True
try:
    cluster.start();cluster.create(database)
    result=run([str(main/'.cache/storage-venv/bin/python'),str(root/'services/storage/migrate.py'),'up'],cluster.environment(database),timeout=90);require(result.returncode==0,'migration failed')
    cluster.sql((root/'services/storage/fixtures/seed.sql').read_text(),database,single=True)
    asyncio.run(execute())
finally:
    if process is not None and process.returncode is None:
        process.kill()
    cluster.close();report['cluster_cleaned']=not cluster.root.exists()
    (main/'.cache/day32-storage-smoke-report.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))