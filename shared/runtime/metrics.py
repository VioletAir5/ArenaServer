"""Fixed-cardinality Prometheus metrics independent of structured logging."""
import threading

U64_MAX = (1 << 64) - 1
MAX_RENDER_BYTES = 16384
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
SERVICES = ("gateway", "lobby", "room", "storage", "auth")
BOUNDARIES_NS = (1_000_000, 5_000_000, 10_000_000, 25_000_000,
                 50_000_000, 100_000_000, 200_000_000, 500_000_000,
                 1_000_000_000, 2_000_000_000, 5_000_000_000, 10_000_000_000)
_BOUNDARY_TEXT = ("0.001", "0.005", "0.01", "0.025", "0.05", "0.1",
                  "0.2", "0.5", "1", "2", "5", "10", "+Inf")
_HISTOGRAMS = ("arena_rpc_server_duration_seconds",
               "arena_rpc_client_duration_seconds",
               "arena_tick_durable_ack_lag_seconds")
_RESULTS = ("arena_rpc_server_results_total", "arena_rpc_client_results_total")
GAUGES = ("arena_rpc_active", "arena_rpc_peers", "arena_queue_depth",
          "arena_queue_capacity", "arena_data_queue_depth",
          "arena_control_queue_depth", "arena_workers_busy",
          "arena_workers_capacity")
_DIRECTIONS = ("server", "client")


def _u64(value):
    return type(value) is int and 0 <= value <= U64_MAX


def _seconds(nanoseconds):
    # Integer conversion preserves the same exact decimal in both runtimes.
    whole, fraction = divmod(nanoseconds, 1_000_000_000)
    return str(whole) if not fraction else f"{whole}.{fraction:09d}".rstrip("0")


class _Histogram:
    __slots__ = ("buckets", "sum_ns")

    def __init__(self):
        self.buckets = [0] * len(_BOUNDARY_TEXT)
        self.sum_ns = 0

    def fits(self, duration_ns):
        return (self.buckets[-1] < U64_MAX
                and duration_ns <= U64_MAX - self.sum_ns)

    def observe(self, duration_ns):
        index = 0
        while index < len(BOUNDARIES_NS) and duration_ns > BOUNDARIES_NS[index]:
            index += 1
        for bucket in range(index, len(self.buckets)):
            self.buckets[bucket] += 1
        self.sum_ns += duration_ns


class Registry:
    """Own one fixed service's counters, histograms and explicitly known gauges.

    The lock also permits worker callers; rendering sees one coherent snapshot.
    There are no user-supplied metric names, label values or registered callbacks.
    """
    __slots__ = ("_service", "_lock", "_histograms", "_results", "_gauges",
                 "_saturated", "_invalid")

    def __init__(self, service):
        if type(service) is not str or service not in SERVICES:
            raise ValueError("invalid metrics service")
        self._service = service
        self._lock = threading.Lock()
        self._histograms = tuple(_Histogram() for _ in _HISTOGRAMS)
        self._results = ([0] * 13, [0] * 13)
        self._gauges = [None] * len(GAUGES)
        self._saturated = False
        self._invalid = 0

    @property
    def service(self):
        return self._service

    def _reject(self, *, saturated=False):
        if saturated or self._invalid == U64_MAX:
            self._saturated = True
        if self._invalid < U64_MAX:
            self._invalid += 1
        return False

    def observe_rpc(self, direction, status, duration_ns):
        """Record one terminal status and duration together, or neither."""
        with self._lock:
            if (type(direction) is not str or direction not in _DIRECTIONS
                    or type(status) is not int or not 0 <= status < 13
                    or not _u64(duration_ns)):
                return self._reject()
            index = _DIRECTIONS.index(direction)
            histogram = self._histograms[index]
            if not histogram.fits(duration_ns) or self._results[index][status] == U64_MAX:
                return self._reject(saturated=True)
            histogram.observe(duration_ns)
            self._results[index][status] += 1
            return True

    def observe_tick_durable_ack_lag(self, duration_ns):
        """Accept only a final durable ACK lag measured in integer nanoseconds."""
        with self._lock:
            if not _u64(duration_ns):
                return self._reject()
            histogram = self._histograms[2]
            if not histogram.fits(duration_ns):
                return self._reject(saturated=True)
            histogram.observe(duration_ns)
            return True

    def set_gauge(self, name, value):
        """Publish an observed value; unknown gauges remain absent."""
        with self._lock:
            if type(name) is not str or name not in GAUGES or not _u64(value):
                return self._reject()
            self._gauges[GAUGES.index(name)] = value
            return True

    def render(self):
        """Return a bounded classic exposition with inclusive cumulative buckets."""
        with self._lock:
            label = f'service="{self.service}"'
            lines = []
            for name, histogram in zip(_HISTOGRAMS, self._histograms):
                lines.extend((f"# HELP {name} Observed monotonic duration in seconds.",
                              f"# TYPE {name} histogram"))
                for bound, count in zip(_BOUNDARY_TEXT, histogram.buckets):
                    lines.append(f'{name}_bucket{{{label},le="{bound}"}} {count}')
                lines.append(f"{name}_sum{{{label}}} {_seconds(histogram.sum_ns)}")
                lines.append(f"{name}_count{{{label}}} {histogram.buckets[-1]}")
            for name, counters in zip(_RESULTS, self._results):
                lines.extend((f"# HELP {name} Selected terminal RPC results.",
                              f"# TYPE {name} counter"))
                for status, count in enumerate(counters):
                    lines.append(f'{name}{{{label},status="{status}"}} {count}')
            for name, value in zip(GAUGES, self._gauges):
                if value is not None:
                    lines.extend((f"# HELP {name} Current observed owner value.",
                                  f"# TYPE {name} gauge",
                                  f"{name}{{{label}}} {value}"))
            lines.extend(("# HELP arena_metrics_saturated A bounded counter or sum saturated.",
                          "# TYPE arena_metrics_saturated gauge",
                          f"arena_metrics_saturated{{{label}}} {int(self._saturated)}",
                          "# HELP arena_metrics_invalid_samples_total Rejected metric observations.",
                          "# TYPE arena_metrics_invalid_samples_total counter",
                          f"arena_metrics_invalid_samples_total{{{label}}} {self._invalid}"))
            encoded = ("\n".join(lines) + "\n").encode("ascii")
            # At most 111 fixed-schema lines, each below 128 bytes, including
            # every optional gauge and the largest uint64 values.
            if len(encoded) > MAX_RENDER_BYTES:
                raise RuntimeError("metrics rendering bound exceeded")
            return encoded
