from argparse import Namespace
from pathlib import Path
import hashlib
import json
import re
import socket
import subprocess
import sys
import tempfile
import time

source=Path(__file__).resolve().parents[2]
pg=source.parents[2]/".cache/postgresql14/root/usr"
build=source/".cache/release"
for folder in ("tests/lobby","tests/shared/logging"):
    sys.path.insert(0,str(source/folder))
from ServiceStackFixture import ServiceStack
from StructuredLogSchemaTest import validate_record
from JourneyProtocol import unsigned_field
from OnlinePresenceIntegrationTest import parse, scalar

out=Path(__file__).parent/("public-result-epoll-"+str(time.time_ns())+".json")
args=Namespace(repository_root=source, report=out, descriptor=build/"shared/generated/rpc.desc",
               auth=build/"services/auth/ArenaAuth", lobby=build/"services/lobby/ArenaLobby",
               gateway=build/"services/gateway/app/ArenaServer", room=build/"services/room/worker/ArenaRoom",
               pg_bin=pg/"lib/postgresql/14/bin", pg_share=pg/"share/postgresql/14", pg_lib=pg/"lib/x86_64-linux-gnu")
digest=hashlib.sha256(args.gateway.read_bytes()).hexdigest()
with tempfile.TemporaryDirectory(prefix="arena37-epoll-") as d, socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as collector:
    log=str(Path(d)/"events.sock")
    collector.bind(log)
    collector.settimeout(.2)
    class Stack(ServiceStack):
        def command(self, role):
            command, env=super().command(role)
            if role=="gateway":
                return [command[0],"epoll","handshake"],dict(env,ARENA_STRUCTURED_LOG_SOCKET=log)
            return command,env
    stack=Stack(args)
    try:
        stack.setup()
        peer=stack.connect()
        peer.request_id=450
        assert scalar(parse(peer.rpc(12,unsigned_field(1,173),13)),1)==173
    finally:
        stack.close()
    row=validate_record(collector.recv(4096))
    try:
        extra=collector.recv(4096)
    except TimeoutError:
        extra=b""
    assert not extra
assert row["event"]=="public_result" and row["public_request_id"]==451 and row["public_message_id"]==12
assert row["public_error_code"]==0 and row["player_hash"] is None
assert not stack.report.get("service_cleanup_errors") and stack.report["cluster_cleaned"]
assert stack.report["forced_kills"]==0 and stack.report["parent_fd_baseline"]==stack.report["parent_fd_final"]
gateway_log=Path(stack.report["logs"])/stack.children["gateway"].log_paths[-1].name
closes=re.findall(r"structured_log_close service=gateway written=(\d+) pending=(\d+) dropped=(\d+) critical_pending=(\d+) sink_failures=(\d+)",gateway_log.read_text())
assert closes==[("1","0","0","0","0")]
assert hashlib.sha256(args.gateway.read_bytes()).hexdigest()==digest
out.write_text(json.dumps({"commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip(),
                           "backend":"epoll","record":row,"binary_sha256":digest,"close_counts":closes,
                           "parent_fds_preserved":True,"cluster_cleaned":True},indent=2)+"\n")
print(out)
