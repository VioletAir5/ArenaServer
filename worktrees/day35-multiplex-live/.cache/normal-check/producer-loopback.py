
from pathlib import Path
import hashlib, json, os, socket, subprocess, sys, time

out = Path(__file__).resolve().parent
tree = out.parent.parent
sys.path.insert(0, str(tree / 'tests/lobby'))
from PublicProducerControl import decode_result, decode_takeover, encode_go, GoBinding

exe = tree / '.cache/native-release/tests/lobby/arena_public_hot_producer'
if len(sys.argv) == 2:
    exe = Path(sys.argv[1]).resolve()
assert len(sys.argv) <= 2
peer_exe = out / 'producer-loopback-peer'
def read_exact(s, size):
    buf = bytearray()
    while len(buf) < size:
        part = s.recv(size - len(buf))
        if not part:
            raise RuntimeError('unexpected control EOF')
        buf += part
    return bytes(buf)
def birth(p):
    return int(Path(f'/proc/{p}/stat').read_text().rsplit(')', 1)[1].split()[19])
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

with socket.socket() as listener:
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    client = socket.create_connection(listener.getsockname(), timeout=2)
    peer, _ = listener.accept()
client.setblocking(True)
control, inherited = socket.socketpair()
control.settimeout(94)
with client, peer, control, inherited:
    producer = subprocess.Popen([str(exe), '--socket-fd', str(client.fileno()),
                                 '--control-fd', str(inherited.fileno())],
                                pass_fds=(client.fileno(), inherited.fileno()), stderr=subprocess.PIPE, text=True)
    client.close()
    inherited.close()
    remote = subprocess.Popen([str(peer_exe), str(peer.fileno())], pass_fds=(peer.fileno(),),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    peer.close()
    try:
        takeover = decode_takeover(read_exact(control, 128))
        assert takeover.pid == producer.pid and takeover.parent_pid == os.getpid()
        start = time.monotonic_ns() + 250_000_000
        go = GoBinding(b'L' * 16, bytes.fromhex(sha(exe)), takeover.boot, os.getpid(), birth(os.getpid()),
                       remote.pid, birth(remote.pid), takeover.pid, takeover.birth, start,
                       start + 60_000_000_000, takeover.endpoint, 7, 9,
                       ((10, 11, 12), (20, 21, 22)), 1000)
        control.sendall(encode_go(go))
        res = decode_result(read_exact(control, 8192), go)
        assert not control.recv(1)
        _, message = producer.communicate(timeout=5)
        p_out, p_err = remote.communicate(timeout=5)
        records, sent, first, incomplete_bytes = map(int, p_out.split())
        evidence = dict(scope='private TCP, real producer, typed fixture replies only',
                        binary_sha256=sha(exe), peer_sha256=sha(peer_exe), elapsed_ns=time.monotonic_ns()-start,
                        producer_status=producer.returncode, peer_status=remote.returncode,
                        peer_received=records, peer_replies_sent=sent, peer_first_reply_after_ordinal=first,
                        peer_incomplete_bytes=incomplete_bytes, transport_complete=res.transport_complete,
                        failure=res.failure, flags=res.flags, peak_outstanding=res.peak_outstanding,
                        counts=dict(res.counts), typed_results=res.input_results, first_sample=res.samples[0],
                        last_sample=res.samples[-1], start_ns=start, end_ns=go.end_ns)
        assert remote.returncode == 0 and not p_err
        report = out / ('fixture-loopback-'+str(time.time_ns())+'.json')
        report.write_text(json.dumps(evidence,indent=2)+'\n')
        print(str(report), message.strip(), json.dumps(evidence), flush=True)
    finally:
        control.close()
        producer.wait(timeout=8)
        remote.wait(timeout=8)
