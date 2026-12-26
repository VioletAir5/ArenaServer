"""Local acceptance-only observer for healthy unary calls to the real Room owners."""
import asyncio
import hashlib
import struct
from threading import Event, Thread


MAX_FRAME = 256 * 1024


def trace_digest(value):
    if not value:
        return None
    from shared.runtime.trace_context import TraceParent
    parent = TraceParent(value)
    return hashlib.sha256(parent.value.encode('ascii')).hexdigest()


class RoomWitness:
    def __init__(self, backend_ports, protocol):
        self.backend_ports = backend_ports
        self.protocol = protocol
        self.create_request = protocol.message('arena.room.CreateRequest')
        self.create_reply = protocol.message('arena.room.CreateReply')
        self.records = []
        self.failures = []
        self.ports = {}
        self.ready = Event()
        self.thread = Thread(target=self._run, name='day39-private-room-witness')

    def start(self):
        self.thread.start()
        if not self.ready.wait(5) or len(self.ports) != len(self.backend_ports):
            raise AssertionError('Room witness failed to bind all private ports')

    def close(self):
        if self.thread.is_alive():
            self.ready.wait(5)
            if self.thread.is_alive() and hasattr(self, 'stop'):
                try:
                    self.loop.call_soon_threadsafe(self.stop.set)
                except RuntimeError:
                    pass
            self.thread.join(timeout=8)
        if self.thread.is_alive():
            raise AssertionError('Room witness did not shut down')

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as exc:
            self.failures.append(type(exc).__name__)
        finally:
            self.ready.set()

    async def _serve(self):
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        self.connections = set()
        listeners = []
        try:
            for role, target in self.backend_ports.items():
                server = await asyncio.start_server(
                    lambda reader, writer, role=role, target=target:
                        self._accept(role, target, reader, writer),
                    '127.0.0.1', 0,
                )
                listeners.append(server)
                self.ports[role] = server.sockets[0].getsockname()[1]
            self.ready.set()
            await self.stop.wait()
        finally:
            for server in listeners:
                server.close()
            await asyncio.gather(*(server.wait_closed() for server in listeners))
            if self.connections:
                _, pending = await asyncio.wait(self.connections.copy(), timeout=2)
                if pending:
                    self.failures.append('unclosed_private_rpc_streams')
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

    def _accept(self, role, target, reader, writer):
        task = asyncio.create_task(self._relay(role, target, reader, writer))
        self.connections.add(task)
        task.add_done_callback(self.connections.discard)

    async def _relay(self, role, target, reader, writer):
        remote = None
        try:
            upstream, remote = await asyncio.open_connection('127.0.0.1', target)
            while (request := await self._frame(reader, eof=True)) is not None:
                remote.writelines(request)
                await remote.drain()
                reply = await self._frame(upstream)
                writer.writelines(reply)
                await writer.drain()
                parsed = self.protocol.Request.FromString(request[1])
                if parsed.method != 'room.create':
                    continue
                output = self.protocol.Response.FromString(reply[1])
                assert output.request_id == parsed.request_id
                assert output.status == 0 and parsed.caller_service == 'lobby'
                assert parsed.target_service == 'room' and tuple(parsed.service_path) == ('lobby',)
                create = self.create_request.FromString(parsed.payload)
                created = self.create_reply.FromString(output.payload)
                assert create.worker_id == created.worker_id and created.worker_id.startswith(role + ':')
                assert create.room_id == created.image.room_id
                assert create.incarnation == created.image.incarnation
                assert len(self.records) < 8
                self.records.append({
                    'role': role,
                    'room': str(create.room_id),
                    'incarnation': create.incarnation,
                    'trace_sha256': trace_digest(parsed.traceparent),
                })
        except (ConnectionResetError, BrokenPipeError):
            # An idle client can close immediately after receiving its last response.
            pass
        except Exception as exc:
            self.failures.append(type(exc).__name__)
        finally:
            streams = [stream for stream in (writer, remote) if stream is not None]
            for stream in streams:
                stream.close()
            await asyncio.gather(*(stream.wait_closed() for stream in streams),
                                 return_exceptions=True)

    @staticmethod
    async def _frame(reader, *, eof=False):
        try:
            header = await reader.readexactly(4)
        except asyncio.IncompleteReadError as exc:
            if eof and not exc.partial:
                return None
            raise
        size, = struct.unpack('!I', header)
        if not 0 < size <= MAX_FRAME:
            raise ValueError('invalid private unary frame length')
        return header, await reader.readexactly(size)
