import concurrent.futures
import os
from pathlib import Path
import socket
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path.cwd() / "tests/gateway/net"))
from MessageDispatchIntegrationTest import envelope, fields, response
from TcpServerIntegrationTest import fd_count, reserve_port, wait_until
from WebSocketIntegrationTest import packet

out = Path(__file__).resolve().parent
host = out / "service-probe/tests/gateway/net/arena_asio_tcp_server_test_host"
capture = out / "normal-transport.tsv"
assert not capture.exists()
def exchange(port, index):
    with socket.create_connection(("127.0.0.1", port), 5) as peer:
        peer.settimeout(5)
        for seq in range(1, 65):
            rid = 700000 + index * 100 + seq
            peer.sendall(packet(envelope(12, rid, 12, bytes((8, seq)))))
            reply = response(peer, False)
            assert reply[1] == rid and reply[4] == 13 and fields(reply[13])[1] == seq
    return 64

port = reserve_port()
with (out / "normal-transport-process.log").open("w+") as log:
    process = subprocess.Popen([host, str(port), "60000", "4", "rpc"], stdout=log, stderr=log,
        stdin=subprocess.DEVNULL, env={**os.environ, "ARENA_MUTEX_PROFILE_PATH": str(capture)})
    log_path = Path(log.name)
    try:
        wait_until(process, lambda: "TEST_HOST_READY" in log_path.read_text(errors="replace"), "profiled host")
        baseline = fd_count(process)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            counts = list(pool.map(lambda index: exchange(port, index), range(4)))
        wait_until(process, lambda: fd_count(process) == baseline, "profiled FD recovery")
        assert counts == [64] * 4
    finally:
        if process.poll() is None:
            process.terminate()
        assert process.wait(timeout=8) == 0
assert capture.is_file()
print("256 normal Ping round trips, FD recovery, graceful exit and sampling output passed")
