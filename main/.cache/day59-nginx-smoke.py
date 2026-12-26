import base64
import hashlib
import http.server
import json
import pathlib
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

config_path = pathlib.Path(sys.argv[1])
cache = pathlib.Path('/home/wzt/ArenaServer/.cache')
nginx = cache / 'day59-nginx-tool/usr/sbin/nginx'
trace = '00-5e7efb51f6984e6c83e6a6d622351b12-c09b77a6d0f5d6e0-01'
origin = 'https://localhost:3000'
observed = []

class Upgrade(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        observed.append((self.path, self.headers['Origin'], self.headers['X-Request-ID'],
                         self.headers['traceparent'], self.headers['X-Forwarded-Proto']))
        self.send_response(101)
        self.send_header('Connection', 'Upgrade')
        self.send_header('Upgrade', 'websocket')
        challenge = self.headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
        accept = base64.b64encode(hashlib.sha1(challenge.encode()).digest()).decode()
        self.send_header('Sec-WebSocket-Accept', accept)
        self.end_headers()
        self.close_connection = True

    def log_message(self, *_):
        pass

def probe(port, cert, version, name):
    request_id = f'arena-edge-{name}'
    context = ssl.create_default_context(cafile=str(cert))
    context.minimum_version = context.maximum_version = version
    for attempt in range(40):
        try:
            raw = socket.create_connection(('127.0.0.1', port), timeout=1)
            break
        except ConnectionRefusedError:
            if attempt == 39:
                raise
            time.sleep(.025)
    with raw, context.wrap_socket(raw, server_hostname='localhost') as peer:
        assert peer.version() == name
        peer.sendall((f'GET /ws HTTP/1.1\r\nHost: localhost:{port}\r\nOrigin: {origin}\r\n'
                      f'X-Request-ID: {request_id}\r\ntraceparent: {trace}\r\n'
                      'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
                      'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n').encode())
        with peer.makefile('rb') as stream:
            assert stream.readline().startswith(b'HTTP/1.1 101 ')
            headers = http.client.parse_headers(stream)
        assert headers['X-Request-ID'] == request_id
    assert observed[-1] == ('/ws', origin, request_id, trace, 'https')

with tempfile.TemporaryDirectory(prefix='day59-nginx-', dir=cache) as folder, \
        http.server.ThreadingHTTPServer(('127.0.0.1', 0), Upgrade) as upstream:
    prefix = pathlib.Path(folder)
    (prefix/'tls').mkdir()
    cert, key = prefix/'tls/fullchain.pem', prefix/'tls/privkey.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                    '-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost',
                    '-keyout',str(key),'-out',str(cert)], check=True, capture_output=True)
    with socket.socket() as peer:
        peer.bind(('127.0.0.1', 0))
        port = peer.getsockname()[1]
    config = config_path.read_text().replace('listen 8443 ssl;', f'listen 127.0.0.1:{port} ssl;')
    config = config.replace('server 127.0.0.1:8889;', f'server 127.0.0.1:{upstream.server_port};')
    (prefix/'arena.conf').write_text(config)
    command = [str(nginx), '-p', str(prefix)+'/', '-c', 'arena.conf', '-e', 'stderr']
    subprocess.run(command+['-t'], check=True, timeout=3)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    child = subprocess.Popen(command)
    try:
        for version, name in ((ssl.TLSVersion.TLSv1_2,'TLSv1.2'), (ssl.TLSVersion.TLSv1_3,'TLSv1.3')):
            probe(port, cert, version, name)
    finally:
        child.terminate()
        child.wait(timeout=4)
        upstream.shutdown()
        thread.join(timeout=2)
    entries = [json.loads(line) for line in (prefix/'arena-access.jsonl').read_text().splitlines()]
    assert sorted(row['tls'] for row in entries) == ['TLSv1.2','TLSv1.3'], entries
    for row in entries:
        assert row['status'] == 101 and row['traceparent'] == trace
        assert all(float(row[key]) >= 0 for key in ['request_time','upstream_connect_time',
                   'upstream_header_time','upstream_response_time'])
    for row in entries:
        print(json.dumps(row))
    print('Real Nginx config, TLS 1.2/1.3, 101, upstream request and trace headers, and timers passed')
