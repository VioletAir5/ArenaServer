import socket
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path.cwd() / "tests/gateway/net"))
from MessageDispatchIntegrationTest import envelope, fields, response
from TcpServerIntegrationTest import fd_count, reserve_port, wait_until
from WebSocketIntegrationTest import packet, run_host, send_frame, stop_host, upgrade

out = Path(sys.argv[1])

def check(process, log, ports):
    baseline = fd_count(process)
    try:
        for index, (port, websocket) in enumerate(ports):
            if websocket:
                peer, handshake = upgrade(port)
                assert handshake.startswith(b"HTTP/1.1 101")
            else:
                peer = socket.create_connection(("127.0.0.1", port), 5)
                peer.settimeout(5)
            with peer:
                for msg_id, tag, body, reply_id, reply_tag, expected in (
                    (10, 10, b"\x0a\x04auth", 11, 11, 1),
                    (100, 14, b"", 13, 13, 42),
                    (12, 12, b"\x08\x63", 13, 13, 99),
                    (12, 12, b"\x08\x64", 13, 13, 100),
                ):
                    rid = 700000 + index * 100 + msg_id + expected
                    data = packet(envelope(msg_id, rid, tag, body))
                    if websocket:
                        send_frame(peer, 2, data)
                    else:
                        peer.sendall(data)
                    result = response(peer, websocket)
                    assert result[1] == rid and result[4] == reply_id, result
                    assert fields(result[reply_tag])[1] == expected, result
        wait_until(process, lambda: fd_count(process) == baseline, "FD recovery")
    finally:
        stop_host(process, log)

for name, binary in (("epoll", "arena_tcp_server_test_host"), ("asio", "arena_asio_tcp_server_test_host")):
    for workers in (0, 4):
        port = reserve_port()
        log = tempfile.NamedTemporaryFile(prefix=f"{name}-{workers}-", suffix=".log", dir=out, delete=False)
        process = subprocess.Popen([out / binary, str(port), "60000", str(workers), "rpc"],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            wait_until(process, lambda: "TEST_HOST_READY" in Path(log.name).read_text(errors="replace"), "TCP startup")
            check(process, log, [(port, False)])
        finally:
            stop_host(process, log)
        print(f"{name}/{workers} normal login, route, ping and FD recovery passed", flush=True)
process, log, _, tcp_port, ws_port = run_host(out / "arena_websocket_test_host", "rpc")
check(process, log, [(tcp_port, False), (ws_port, True)])
print("websocket host TCP and WebSocket normal login, route, ping and FD recovery passed")
