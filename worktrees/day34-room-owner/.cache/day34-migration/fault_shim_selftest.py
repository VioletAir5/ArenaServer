import os,sys,subprocess,tempfile,time,json,struct,zlib,hashlib
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'tests/lobby'))
from RoomMigrationFaultTest import SyncGate,wire_fields
root=Path.cwd(); out=root/'.cache/day34-migration/fault-shim-selftest';out.mkdir(exist_ok=True)
shim=root/'.cache/day34-migration/libroom_fsync_fault.so'
before=len(list(Path('/proc/self/fd').iterdir()))
with tempfile.TemporaryDirectory(prefix='arena-phase-shim-') as temp:
    folder=Path(temp);(folder/'lobby-state').mkdir()
    gate=SyncGate(folder)
    # One genuine checksummed version-one mutation frame with private phase=Frozen(2).
    room=b'\x08\x02\x10\x07\x6a\x02\x48\x02'
    key=b'room-directory/room/7/1'
    payload=struct.pack('!I',1)+struct.pack('!BII',1,len(key),len(room))+key+room
    header=b'KVTX'+struct.pack('!IQI',len(payload),1,zlib.crc32(payload))
    header+=struct.pack('!I',zlib.crc32(header))
    start=b'ARLOBBY1'+struct.pack('!I',1)
    data=start+struct.pack('!I',zlib.crc32(start))+header+payload
    gate.wal.write_bytes(data)
    other=folder/'other.wal';other.write_bytes(b'non-target')
    gate.arm(7,2)
    env=dict(os.environ,LD_PRELOAD=str(shim),ARENA_TEST_FSYNC_WAL=str(gate.wal),ARENA_TEST_FSYNC_SOCKET=str(gate.path))
    code='import os,sys; a=os.open(sys.argv[1],os.O_RDWR);os.fdatasync(a);os.close(a);b=os.open(sys.argv[2],os.O_RDWR);os.fdatasync(b);os.close(b);print("real-sync-returned")'
    with (out/'child.log').open('w+') as log:
        child=subprocess.Popen([sys.executable,'-c',code,str(other),str(gate.wal)],env=env,stdout=log,stderr=log)
        try:
            assert gate.hit.wait(3),'exact WAL not held'
            assert child.poll() is None,'sync returned before release'
            log.flush();assert not (out/'child.log').read_text(),'child ACK before fdatasync'
            samples=list(gate.samples)
            gate.disarm();assert child.wait(timeout=3)==0
            assert (out/'child.log').read_text()=='real-sync-returned\n'
            assert not gate.errors
        finally:
            gate.disarm()
            if child.poll() is None:child.kill();child.wait()
            gate.close()
    assert gate.wal.read_bytes()==data
assert len(list(Path('/proc/self/fd').iterdir()))==before
result=dict(passed=True,exact_wal_held=True,other_descriptor_not_held=True,no_ack_before_release=True,real_sync_returned=True,child_joined=True,parent_fd_before=before,parent_fd_after=before,samples=samples,shim_sha256=hashlib.sha256(shim.read_bytes()).hexdigest(),source_sha256=hashlib.sha256((root/'tests/lobby/support/RoomFsyncFaultShim.c').read_bytes()).hexdigest())
(out/'evidence.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))