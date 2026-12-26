import sys
sys.dont_write_bytecode = True
sys.path.insert(0, "tests/gateway/net")
from WebSocketIntegrationTest import run_host, stop_host, upgrade, packet, send_frame, read_frame
process, log, _, _, port = run_host("build-asan/tests/gateway/net/arena_websocket_test_host", "chaos_packet")
try:
    peer, _ = upgrade(port)
    with peer:
        send_frame(peer, 2, packet(b"x" * 4096))
        first = read_frame(peer)
        second = read_frame(peer)
        print("first opcode/bytes:", first[0], len(first[1]))
        print("second opcode/bytes:", second[0], len(second[1]))
        print("assembled bytes:", len(first[1] + second[1]), "expected:", len(packet(b"x" * 4096, 2)))
        assert first[1] == packet(b"x" * 4096, 2), "frame is not the complete WebSocket message"
finally:
    stop_host(process, log)
