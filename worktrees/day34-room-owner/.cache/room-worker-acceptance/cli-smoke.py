import struct,socket,hashlib,http.client,json,os,re,secrets,signal,subprocess,sys,time,traceback
from pathlib import Path
sys.dont_write_bytecode=True
root=Path(__file__).resolve().parents[2];sys.path.insert(0,str(root))
from shared.runtime.protocol import Protocol

out=root/'.cache/room-worker-acceptance';artifact=out/'cli-smoke';artifact.mkdir(mode=0o700,exist_ok=True);artifact.chmod(0o700)
binary=root/'build/services/room/worker/ArenaRoom';protocol=Protocol(root/'build/shared/generated/rpc.desc')
report={'scope':'real ArenaRoom process, native RPC and physical shutdown only','head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'forced_kill':False,'groups':[]}
process=None;stream=None;token=secrets.token_hex(32);code=1;baseline=len(list(Path('/proc/self/fd').iterdir()))
def require(value,message):
    if not value:raise AssertionError(message)
def rows():
    data=(artifact/'room.log').read_bytes();require(len(data)<1024*1024,'bounded process log exceeded')
    result=[]
    for line in data.decode(errors='replace').splitlines():
        try:result.append(json.loads(line))
        except ValueError:pass
    return result
def until(predicate,budget=5):
    end=time.monotonic()+budget
    while time.monotonic()<end:
        if predicate():return
        require(process.poll() is None,'Room exited before readiness')
        time.sleep(.005)
    raise AssertionError('bounded Room readiness timeout')
def http_ready(port):
    connection=http.client.HTTPConnection('127.0.0.1',port,timeout=.2)
    try:
        connection.request('GET','/health/ready',headers={'Connection':'close'});response=connection.getresponse();body=response.read(16385)
        require(len(body)<=16384,'health body exceeded bound');return response.status==200
    except OSError:return False
    finally:connection.close()
def message(name):return protocol.message('arena.room.'+name)
def business(port,worker):
    serial=0
    def exact(peer,size):
        result=b''
        while len(result)<size:
            chunk=peer.recv(size-len(result));require(bool(chunk),'short native frame');result+=chunk
        return result
    def call(method,value,name):
        nonlocal serial
        serial+=1
        query=protocol.Request(request_id=serial,correlation_id='room-process-smoke',deadline_unix_ms=int(time.time()*1000)+800,method=method,service_token=token,protocol_version=1,caller_service='lobby',target_service='room',service_path=['lobby'],payload=b'' if value is None else value.SerializeToString())
        data=query.SerializeToString();require(len(data)<=256*1024,'request frame cap')
        with socket.create_connection(('127.0.0.1',port),timeout=.8) as peer:
            peer.sendall(struct.pack('!I',len(data))+data);length=struct.unpack('!I',exact(peer,4))[0];require(0<length<=256*1024,'response frame cap');outer=protocol.Response.FromString(exact(peer,length))
        require(outer.request_id==serial and outer.correlation_id=='room-process-smoke' and outer.protocol_version==1 and outer.status==0,'native response metadata/status mismatch')
        reply=message(name).FromString(outer.payload);require(reply.version==1 and reply.worker_id==worker,'typed worker identity mismatch');return reply
    health=call('health.ready',None,'HealthReply');require(health.ready and health.node_id=='room-smoke','native Room health not ready')
    request=message('CreateRequest')(version=1,worker_id=worker,room_id=7,incarnation=9)
    request.policy.max_commands=256;request.policy.battle_duration_ticks=100;request.policy.ready_timeout_ticks=600;request.policy.result_retention_nanos=60000000000
    actor=request.policy.actor;actor.max_members=64;actor.max_inputs_per_tick=256;actor.history_ticks=200;actor.position_limit=1000000
    created=call('room.create',request,'CreateReply');require(created.image.room_id==7 and created.image.incarnation==9,'create identity mismatch')
    activation=message('ActivateRequest')(version=1,worker_id=worker,owner_epoch=1,directory_revision=1);activation.image.CopyFrom(created.image)
    call('room.activate',activation,'CacheReceipt')
    cutoff=message('Cutoff')(version=1,now_nanos=50000000,wall_millis=1000)
    auth=cutoff.roster.add();auth.member.player_id=1;auth.member.session_id=11;auth.member.epoch=21;auth.session_epoch=31;auth.connection_handle=41;auth.online=True
    cutoff.current_authorizations.add().CopyFrom(auth)
    execution=message('ExecuteRequest')(version=1,worker_id=worker,owner_epoch=1);execution.base.CopyFrom(created.image)
    op=execution.operations.add();op.cursor=1;op.logical_tick=1;op.kind=2;op.payload=cutoff.SerializeToString()
    proposed=call('room.execute',execution,'ExecuteReply');require(proposed.image.physical_tick==1 and proposed.image.logical_tick==1 and proposed.image.cursor==1 and proposed.HasField('replay'),'actual kernel proposal missing')
    activation.directory_revision=2;activation.image.CopyFrom(proposed.image);call('room.activate',activation,'CacheReceipt')
    stage=message('StageRequest')(version=1,worker_id=worker,owner_epoch=2,transfer_id='process-stage');stage.image.CopyFrom(proposed.image)
    staged=call('room.stage',stage,'StageReceipt');require(staged.fingerprint==proposed.image.fingerprint,'durable Stage identity changed')
    health=call('health.ready',None,'HealthReply');require(health.stats.inactive_stages==1 and health.stats.active_routes==1 and health.stats.journal_pending==0 and health.stats.active_jobs==0,'actual cache ownership incorrect')

    return {'worker_id':worker,'tick':proposed.image.physical_tick,'checksum':proposed.image.checksum,'logical_tick':proposed.image.logical_tick,'stages':health.stats.inactive_stages,'cache_bytes':health.stats.cache_bytes,'process_fd_sample':health.stats.physical_descriptors}
try:
    environment={key:os.environ[key] for key in ('PATH','HOME','LANG','LD_LIBRARY_PATH') if key in os.environ}
    environment.update(ARENA_ROOM_TOKEN=token,ARENA_ROOM_STATE_DIR=str(artifact/'state'),ARENA_NODE_ID='room-smoke',ARENA_ROOM_PORT='0',ARENA_HEALTH_PORT='0')
    stream=(artifact/'room.log').open('wb');os.chmod(artifact/'room.log',0o600)
    process=subprocess.Popen([str(binary)],cwd=root,env=environment,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,start_new_session=True)
    report['pid']=process.pid
    until(lambda:any(row.get('state')=='listening' for row in rows()))
    listening=next(row for row in rows() if row.get('state')=='listening')
    require(re.fullmatch(r'room-smoke:[0-9a-f]{32}',listening['worker_id']) is not None,'process instance is not unique qualified identity')
    require(Path('/proc',str(process.pid),'exe').resolve()==binary.resolve(),'wrong process executable')
    until(lambda:http_ready(listening['health_port']))
    report['groups'].append({'name':'real_process_native_rpc_kernel_and_stage','pass':True,**business(listening['port'],listening['worker_id'])})
    process.send_signal(signal.SIGTERM);process.wait(timeout=6);require(process.returncode==0,'Room TERM exit code nonzero')
    stream.close();stream=None
    ended=rows()[-1];require(ended.get('state')=='stopped' and ended['journal_closed'],'journal owner did not close')
    require(all(ended[key]==0 for key in ('active','journal_pending','rpc_active','rpc_peers')),'Room physical work retained')
    require(not Path('/proc',str(process.pid)).exists(),'owned process not joined')
    require(token.encode() not in (artifact/'room.log').read_bytes(),'role credential in process log')
    report['groups'].append({'name':'operator_TERM_physical_cleanup','pass':True,'exit_code':process.returncode,'stopped':ended})
    code=0
except Exception as error:
    report['failure']={'type':type(error).__name__,'rpc_status':getattr(error,'status',None),'frames':[{'file':f.filename,'line':f.lineno} for f in traceback.extract_tb(error.__traceback__)]}
finally:
    if process is not None and process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:process.wait(timeout=6)
        except subprocess.TimeoutExpired:report['forced_kill']=True;process.kill();process.wait(timeout=3)
    if stream is not None:stream.close()
    report['parent_fd_before']=baseline;report['parent_fd_after']=len(list(Path('/proc/self/fd').iterdir()))
    if report['parent_fd_before']!=report['parent_fd_after']:code=1
    report['exit_code']=code;(out/'cli-smoke.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2));sys.exit(code)