"""Schema-v1 typed diagnostics. No business retry or implicit sink thread."""
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import hmac
import json
import os
import re
import struct
import threading

MAX_RECORD_BYTES, RPC_STATUS_COUNT = 4096, 13
_U64 = (1 << 64) - 1

class Service(Enum):
    Gateway="gateway"; Lobby="lobby"; Room="room"; Storage="storage"; Auth="auth"; Match="match"
class Kind(Enum):
    RpcRequest="rpc_request"; RpcResult="rpc_result"; Lifecycle="lifecycle"; Diagnostic="diagnostic"; ErrorSummary="error_summary"
class Operation(Enum):
    Rpc="rpc"; Connection="connection"; Process="process"; Persistence="persistence"
class EncodeError(Enum):
    InvalidEvent="invalid_event"; InvalidUtf8="invalid_utf8"; TooLarge="too_large"; CryptoFailure="crypto_failure"
class LogError(ValueError):
    """Only a fixed category is public; no backend exception is forwarded."""
    def __init__(self, category):
        super().__init__(category.value)
        self.category = category

@dataclass(frozen=True, slots=True)
class ErrorDescriptor:
    name: str
    severity: str
    retryability: str
    preserve_first: bool

_CATALOG = tuple(ErrorDescriptor(*row) for row in (
    ("OK","info","never",False),
    ("INVALID_ARGUMENT","warning","explicit_only",False),
    ("NOT_FOUND","info","explicit_only",False),
    ("UNAVAILABLE","warning","explicit_only",False),
    ("OVERLOADED","warning","explicit_only",False),
    ("DEADLINE_EXCEEDED","warning","explicit_only",False),
    ("CANCELLED","info","explicit_only",False),
    ("CONFLICT","warning","explicit_only",False),
    ("INTERNAL","error","explicit_only",True),
    ("OUTCOME_UNKNOWN","critical","never",True),
    ("UNAUTHENTICATED","warning","explicit_only",False),
    ("INCOMPATIBLE_VERSION","error","never",True),
    ("CALL_CYCLE","error","never",True),
))
def describe_rpc_status(status):
    return _CATALOG[status] if type(status) is int and 0 <= status < RPC_STATUS_COUNT else None
def _u64(value):
    return type(value) is int and 0 <= value <= _U64

class TraceId:
    """Only numeric public process nonce/root counter creates an identity."""
    __slots__ = ("_text", "_request")
    def __init__(self):
        raise TypeError("use make_trace_id")
    def __setattr__(self, name, value):
        raise AttributeError("immutable diagnostic identity")
    def view(self):
        return self._text
    def request_id(self):
        return self._request
def make_trace_id(nonce_high, nonce_low, request):
    if not all(_u64(v) for v in (nonce_high,nonce_low,request)) or not (nonce_high or nonce_low) or not request:
        raise LogError(EncodeError.InvalidEvent)
    result = object.__new__(TraceId)
    object.__setattr__(result, "_text", f"trace-{nonce_high:016x}-{nonce_low:016x}-{request:016x}")
    object.__setattr__(result, "_request", request)
    return result


def read_trace_id(text):
    """Read only canonical numeric traces, never arbitrary correlation text."""
    if type(text) is not str or not re.fullmatch(
            r"trace-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}", text):
        raise LogError(EncodeError.InvalidEvent)
    return make_trace_id(int(text[6:22], 16), int(text[23:39], 16),
                         int(text[40:56], 16))

class TraceSource:
    """One owned nonce and independent bounded root sequence, never a hop ID."""
    __slots__ = ("_high", "_low", "_sequence", "_discontinuities", "_exhaustions", "_lock")
    def __init__(self, nonce_high=None, nonce_low=None):
        if nonce_high is None and nonce_low is None:
            try:
                nonce = os.urandom(16)
                nonce_high, nonce_low = struct.unpack(">QQ", nonce)
                if not (nonce_high or nonce_low):
                    raise ValueError("zero nonce")
            except Exception:
                raise LogError(EncodeError.CryptoFailure) from None
        if (not _u64(nonce_high) or not _u64(nonce_low)
                or not (nonce_high or nonce_low)):
            raise LogError(EncodeError.InvalidEvent)
        self._high, self._low = nonce_high, nonce_low
        self._sequence = self._discontinuities = self._exhaustions = 0
        self._lock = threading.Lock()
    def next(self):
        with self._lock:
            if self._sequence == _U64:
                self._exhaustions = min(_U64, self._exhaustions + 1)
                raise LogError(EncodeError.TooLarge)
            value = make_trace_id(self._high, self._low, self._sequence + 1)
            self._sequence += 1
            return value
    def select(self, correlation, *, parent_expected=True):
        if correlation == "" and not parent_expected:
            return self.next()
        try:
            return read_trace_id(correlation)
        except LogError:
            with self._lock:
                self._discontinuities = min(_U64, self._discontinuities + 1)
            return self.next()
    @property
    def exhaustions(self):
        with self._lock:
            return self._exhaustions
    @property
    def discontinuities(self):
        with self._lock:
            return self._discontinuities

_PROCESS_TRACE_SOURCE = None
_PROCESS_TRACE_LOCK = threading.Lock()
def process_trace_source():
    """Lazily share one nonce/root source across diagnostics in this process."""
    global _PROCESS_TRACE_SOURCE
    with _PROCESS_TRACE_LOCK:
        if _PROCESS_TRACE_SOURCE is None:
            _PROCESS_TRACE_SOURCE = TraceSource()
        return _PROCESS_TRACE_SOURCE

class PlayerHash:
    """Opaque public pseudonym; no arbitrary string constructor."""
    __slots__ = ("_hex",)
    def __init__(self):
        raise TypeError("use PlayerHasher")
    def __setattr__(self, name, value):
        raise AttributeError("immutable diagnostic identity")
    def view(self):
        return self._hex
class PlayerHasher:
    """Owns an explicitly injected key; no default secret or implicit env."""
    __slots__ = ("_key",)
    def __init__(self, key):
        if (type(key) not in (bytes,bytearray,memoryview)
                or not 32 <= (key.nbytes if type(key) is memoryview else len(key)) <= 64):
            raise LogError(EncodeError.InvalidEvent)
        self._key = bytearray(key)
    def close(self):
        # Only the owned buffer is erased; runtime/library copies are not
        # guaranteed erased. No destructor emits diagnostics.
        for i in range(len(self._key)):
            self._key[i] = 0
        self._key.clear()
    def __del__(self):
        if hasattr(self,"_key"):
            self.close()
    def hash(self, player):
        if not _u64(player) or not player:
            raise LogError(EncodeError.InvalidEvent)
        if not self._key:
            raise LogError(EncodeError.CryptoFailure)
        result = object.__new__(PlayerHash)
        try:
            digest = hmac.new(self._key,b"arena-player-log-v1:"+struct.pack(">Q",player),hashlib.sha256).hexdigest()
        except Exception:
            raise LogError(EncodeError.CryptoFailure) from None
        object.__setattr__(result, "_hex", digest)
        return result

@dataclass(frozen=True, slots=True)
class TypedEvent:
    kind: Kind = Kind.RpcResult
    operation: Operation = Operation.Rpc
    request_id: int = 0
    rpc_request_id: int = 0
    trace: TraceId | None = None
    player_hash: PlayerHash | None = None
    status: int = 0
    retryable_hint: bool = False
    timestamp_unix_ms: int = 0
    duration_ns: int = 0
@dataclass(slots=True)
class CodeCounters:
    seen: int=0
    emitted: int=0
    suppressed: int=0
    dropped: int=0
    pending: int=0
@dataclass(slots=True)
class Stats(CodeCounters):
    records_written: int=0
    invalid: int=0
    recursive: int=0
    sink_failures: int=0
    pending_critical: int=0
    counter_overflow: bool=False
    healthy: bool=True
    accepting: bool=True
    codes: list=field(default_factory=lambda:[CodeCounters() for _ in range(RPC_STATUS_COUNT)])
def _counters(value):
    return {name:getattr(value,name) for name in ("seen","emitted","suppressed","dropped","pending")}
def encode(service,event,summary=None):
    """Typed whitelist only, never an exception/SQL/payload dictionary."""
    if type(service) is not Service or type(event) is not TypedEvent:
        raise LogError(EncodeError.InvalidEvent)
    d=describe_rpc_status(event.status)
    if (type(event.kind) is not Kind or type(event.operation) is not Operation or d is None
            or not all(_u64(v) for v in (event.request_id,event.rpc_request_id,event.timestamp_unix_ms,event.duration_ns))
            or not event.request_id or type(event.trace) is not TraceId or event.trace.request_id()!=event.request_id
            or (event.player_hash is not None and type(event.player_hash) is not PlayerHash)
            or not re.fullmatch(r"trace-[0-9a-f]{16}-[0-9a-f]{16}-[0-9a-f]{16}", event.trace.view())
            or (event.player_hash is not None and not re.fullmatch(r"[0-9a-f]{64}", event.player_hash.view()))
            or type(event.retryable_hint) is not bool
            or (event.kind is Kind.ErrorSummary)!=(summary is not None)
            or (summary is not None and (type(summary) is not Stats or event.status!=0))):
        raise LogError(EncodeError.InvalidEvent)
    data=dict(schema_version=1,service=service.value,event=event.kind.value,operation=event.operation.value,
        request_id=event.request_id,rpc_request_id=event.rpc_request_id,trace_id=event.trace.view(),
        player_hash=event.player_hash.view() if event.player_hash else None,error_code=event.status,
        error_name=d.name,severity=d.severity,retryability=d.retryability,
        retryable=event.retryable_hint and d.retryability=="explicit_only",
        timestamp_unix_ms=event.timestamp_unix_ms,duration_ns=event.duration_ns)
    if summary is not None:
        if (type(summary.codes) is not list or len(summary.codes)!=RPC_STATUS_COUNT
                or not all(_u64(v) for v in _counters(summary).values())
                or not all(type(c) is CodeCounters and all(_u64(v) for v in _counters(c).values()) for c in summary.codes)):
            raise LogError(EncodeError.InvalidEvent)
        data["totals"]=_counters(summary)
        data["errors"]=[dict(code=i,**_counters(c)) for i,c in enumerate(summary.codes)]
    value=(json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode("utf-8")
    if len(value)>MAX_RECORD_BYTES:
        raise LogError(EncodeError.TooLarge)
    return value
def json_string(value):
    """Pure UTF-8 escaping, not redaction or an accepted logger field."""
    try:
        if type(value) is bytes:
            raw=value
            if len(raw)>96:
                raise LogError(EncodeError.TooLarge)
            value=raw.decode("utf-8","strict")
        elif type(value) is str:
            raw=value.encode("utf-8","strict")
        else:
            raise LogError(EncodeError.InvalidEvent)
    except UnicodeError:
        raise LogError(EncodeError.InvalidUtf8) from None
    if len(raw)>96:
        raise LogError(EncodeError.TooLarge)
    return json.dumps(value,ensure_ascii=False,separators=(",",":")).encode("utf-8")

class EmitResult(Enum):
    Queued="queued"; Suppressed="suppressed"; Dropped="dropped"; Invalid="invalid"; Recursive="recursive"; Closed="closed"
class WriteState(Enum):
    Progress="progress"; WouldBlock="would_block"; Failed="failed"
@dataclass(frozen=True, slots=True)
class WriteResult:
    consumed: int=0
    state: WriteState=WriteState.WouldBlock
@dataclass(slots=True)
class DrainResult:
    records: int=0
    stalled: bool=False
    failed: bool=False
@dataclass(frozen=True, slots=True)
class Config:
    service: Service=Service.Gateway
    queue_capacity: int=64
    sample_every: int=64
@dataclass(slots=True)
class _Slot:
    record: bytes
    sequence: int
    code: int
    offset: int=0
_TLS=threading.local()

class StructuredLog:
    """Finite explicit drain; no owned FD/thread or destructor I/O."""
    def __init__(self,config,write):
        if (type(config) is not Config or type(config.service) is not Service
                or type(config.queue_capacity) is not int or not 1<=config.queue_capacity<=1024
                or type(config.sample_every) is not int or not 1<=config.sample_every<=1000000 or not callable(write)):
            raise LogError(EncodeError.InvalidEvent)
        self._config,self._write=config,write
        self._lock=threading.Lock()
        self._queue=[None]*config.queue_capacity
        self._critical=[None]*RPC_STATUS_COUNT
        self._first=[False]*RPC_STATUS_COUNT
        self._valid_seen=[0]*RPC_STATUS_COUNT
        self._stats=Stats()
        self._head=self._size=self._sequence=0
        self._draining=False
    def _bump(self,value,name):
        old=getattr(value,name)
        if old==_U64: self._stats.counter_overflow=True
        else: setattr(value,name,old+1)
    def _drop(self,code):
        self._bump(self._stats,"dropped")
        if describe_rpc_status(code) is not None: self._bump(self._stats.codes[code],"dropped")
    def _snapshot(self):
        result=Stats(**_counters(self._stats))
        for n in ("records_written","invalid","recursive","sink_failures","pending_critical","counter_overflow","healthy","accepting"):
            setattr(result,n,getattr(self._stats,n))
        result.codes=[CodeCounters(**_counters(c)) for c in self._stats.codes]
        return result
    def emit(self,event):
        with self._lock:
            summary=self._snapshot() if type(event) is TypedEvent and event.kind is Kind.ErrorSummary else None
            code=event.status if type(event) is TypedEvent else -1
            self._bump(self._stats,"seen")
            descriptor=describe_rpc_status(code)
            if descriptor is not None: self._bump(self._stats.codes[code],"seen")
            if getattr(_TLS,"inside_sink",False):
                self._drop(code); self._bump(self._stats,"recursive"); return EmitResult.Recursive
            if not self._stats.accepting:
                self._drop(code); return EmitResult.Closed
            try: record=encode(self._config.service,event,summary)
            except Exception:
                self._drop(code); self._bump(self._stats,"invalid"); return EmitResult.Invalid
            if self._valid_seen[code]==_U64: self._stats.counter_overflow=True
            else: self._valid_seen[code]+=1
            first=descriptor.preserve_first and not self._first[code]
            if not first and code and self._valid_seen[code]!=1 and self._valid_seen[code]%self._config.sample_every:
                self._bump(self._stats,"suppressed"); self._bump(self._stats.codes[code],"suppressed")
                return EmitResult.Suppressed
            if (not first and self._size==len(self._queue)) or self._sequence==_U64:
                if self._sequence==_U64: self._stats.counter_overflow=True
                self._drop(code); return EmitResult.Dropped
            try:
                slot=_Slot(record,self._sequence+1,code)
            except Exception:
                self._drop(code)
                return EmitResult.Dropped
            self._sequence+=1
            if first:
                self._critical[code]=slot; self._first[code]=True; self._stats.pending_critical+=1
            else:
                self._queue[(self._head+self._size)%len(self._queue)]=slot; self._size+=1
            self._bump(self._stats,"pending"); self._bump(self._stats.codes[code],"pending")
            return EmitResult.Queued
    def drain(self,max_writes=64):
        if type(max_writes) is not int or max_writes<0: raise LogError(EncodeError.InvalidEvent)
        result=DrainResult()
        with self._lock:
            if self._draining or getattr(_TLS,"inside_sink",False) or not max_writes: return result
            self._draining=True
        try:
            for _ in range(min(max_writes,4096)):
                with self._lock:
                    selected=self._queue[self._head] if self._size else None
                    critical=False
                    for slot in self._critical:
                        if slot is not None and (selected is None or slot.sequence<selected.sequence):
                            selected,critical=slot,True
                    if selected is None: break
                remaining=selected.record[selected.offset:]
                try:
                    _TLS.inside_sink=True
                    outcome=self._write(remaining)
                except Exception: outcome=WriteResult(0,WriteState.Failed)
                finally: _TLS.inside_sink=False
                with self._lock:
                    if type(outcome) is WriteResult and outcome.state is WriteState.WouldBlock and type(outcome.consumed) is int and outcome.consumed==0:
                        result.stalled=True; break
                    if (type(outcome) is not WriteResult or outcome.state is not WriteState.Progress
                            or type(outcome.consumed) is not int or not 0<outcome.consumed<=len(remaining)):
                        self._bump(self._stats,"sink_failures"); self._stats.healthy=False; result.failed=True; break
                    selected.offset+=outcome.consumed
                    if selected.offset!=len(selected.record): continue
                    self._stats.pending-=1; self._stats.codes[selected.code].pending-=1
                    self._bump(self._stats,"emitted"); self._bump(self._stats.codes[selected.code],"emitted"); self._bump(self._stats,"records_written")
                    if critical:
                        self._critical[selected.code]=None; self._stats.pending_critical-=1
                    else:
                        self._queue[self._head]=None; self._head=(self._head+1)%len(self._queue); self._size-=1
                    result.records+=1
        finally:
            with self._lock: self._draining=False
        return result
    def close(self):
        # Retained critical is not durable after object/process destruction.
        # Sink failure/unwritten pending must fail observability acceptance.
        with self._lock: self._stats.accepting=False
    def stats(self):
        with self._lock: return self._snapshot()
