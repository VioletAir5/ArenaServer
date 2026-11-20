"""Optional process-owned nonblocking Unix datagram diagnostics."""
import asyncio
import errno
import os
import socket

from . import structured_log as logging


SOCKET_ENV = "ARENA_STRUCTURED_LOG_SOCKET"


class UnixDatagramWriter:
    """One explicitly configured descriptor, without a queue or retries.

    The caller supplies complete compact NDJSON from the typed encoder.
    Successful sends mean kernel acceptance, not collector durability.
    Calls and close belong to the owning asyncio loop.
    """

    def __init__(self, path):
        try:
            encoded = os.fsencode(path) if type(path) is str else b""
        except UnicodeError:
            raise ValueError("invalid logging socket path") from None
        if (not encoded.startswith(b"/") or len(encoded) > 107
                or b"\0" in encoded):
            raise ValueError("invalid logging socket path")
        self._path = encoded
        self._socket = None
        try:
            self._socket = socket.socket(
                socket.AF_UNIX,
                socket.SOCK_DGRAM | socket.SOCK_NONBLOCK | socket.SOCK_CLOEXEC)
        except OSError:
            raise OSError("logging socket creation failed") from None

    def __call__(self, record):
        # Framing only; this transport is not a JSON parser or redactor.
        if (self._socket is None or type(record) is not bytes
                or not 3 <= len(record) <= logging.MAX_RECORD_BYTES
                or not record.startswith(b"{") or not record.endswith(b"}\n")
                or record.find(b"\n") != len(record) - 1 or b"\r" in record):
            return logging.WriteResult(0, logging.WriteState.Failed)
        try:
            sent = self._socket.sendto(
                record, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL, self._path)
        except OSError as error:
            state = (logging.WriteState.WouldBlock
                     if error.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR)
                     else logging.WriteState.Failed)
            return logging.WriteResult(0, state)
        if sent != len(record):
            # Datagram progress is atomic. Refuse further sends if that
            # contract is violated, instead of retransmitting a prefix.
            self.close()
            return logging.WriteResult(0, logging.WriteState.Failed)
        return logging.WriteResult(sent, logging.WriteState.Progress)

    def close(self):
        """Close once without draining, unlinking or emitting records."""
        if self._socket is not None:
            owned, self._socket = self._socket, None
            owned.close()


class ProcessStructuredLog:
    """Own one optional logger and one finite-budget asyncio drain task.

    An absent environment variable creates no descriptor or task. An
    explicitly empty or invalid path is a fixed configuration error.
    Start before RPC admission; close after all RPC terminal callbacks.
    Pending records and sink failures remain observable at close.
    """

    def __init__(self, service):
        self._writer = self._logger = self._task = self._close_task = None
        self._started = self._closed = self.drain_failed = False
        path = os.environ.get(SOCKET_ENV)
        if path is None:
            return
        writer = UnixDatagramWriter(path)
        try:
            self._logger = logging.StructuredLog(logging.Config(service), writer)
        except BaseException:
            writer.close()
            raise
        self._writer = writer

    @property
    def logger(self):
        """Borrow the existing optional RPC diagnostics interface."""
        return self._logger

    def start(self):
        """Start at most one loop-owned task; disabled logging is inert."""
        if self._started or self._closed:
            raise ValueError("a fresh process logger is required")
        if self._logger is not None:
            self._task = asyncio.get_running_loop().create_task(self._drain())
        self._started = True

    async def _drain(self):
        try:
            while True:
                self._logger.drain(64)
                await asyncio.sleep(.01)
        except asyncio.CancelledError:
            return
        except Exception:
            # Never forward a path or exception through task diagnostics.
            self.drain_failed = True

    async def _close(self):
        try:
            if self._task is not None:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    # Cancellation may precede the coroutine's first step.
                    pass
            self._logger.close()
            try:
                self._logger.drain(4096)
            except Exception:
                self.drain_failed = True
            stats = self._logger.stats()
            if self.drain_failed:
                stats.healthy = False
            return stats
        finally:
            self._writer.close()

    async def close(self):
        """Stop the task, drain once with a fixed budget and close the FD.

        Cleanup survives caller cancellation and is shared by repeat
        calls. No retry loop waits for collector progress; unwritten
        records remain pending in the returned counter snapshot.
        """
        self._closed = True
        if self._logger is None:
            return None
        if self._close_task is None:
            self._close_task = asyncio.get_running_loop().create_task(self._close())
        interrupted = False
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError:
                interrupted = True
        stats = self._close_task.result()
        if interrupted:
            raise asyncio.CancelledError
        return stats
