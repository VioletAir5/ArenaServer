"""Measure normal production TCP listener withdrawal on loopback."""
import errno
import hashlib
import json
import math
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time

source, binary, report = map(Path, sys.argv[1:])
sys.path.insert(0, str(source / "tests/gateway/net"))
from ApplicationLifecycleIntegrationTest import admission_counts, connect_ready, contents, environment, exact, ports


def percentile_ns(values, percent):
    return sorted(values)[math.ceil(len(values) * percent / 100) - 1]


def time_stop(backend):
    tcp, ws = ports()
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([str(binary), backend, "raw"], stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, env=environment(tcp, ws))
        start = None
        try:
            with connect_ready(process, tcp) as existing:
                existing.sendall(b"normal-drain")
                assert exact(existing, 12) == b"normal-drain"
                started = time.monotonic_ns()
                start = started
                process.send_signal(signal.SIGTERM)
                first_refused = None
                confirmation_count = 0
                attempts = 0
                transitional_resets = 0
                inconclusive_probes = 0
                while time.monotonic_ns() - started < 2_000_000_000:
                    timer = time.monotonic_ns()
                    with socket.socket() as client:
                        client.settimeout(.025)
                        status = client.connect_ex(("127.0.0.1", tcp))
                    attempts += 1
                    if status == errno.ECONNREFUSED:
                        confirmation_count += 1
                        if first_refused is None:
                            first_refused = time.monotonic_ns()
                        if confirmation_count == 3:
                            break
                    elif status in (0, errno.ECONNRESET, errno.ECONNABORTED):
                        transitional_resets += status != 0
                        first_refused = None
                        confirmation_count = 0
                    elif status in (errno.EAGAIN, errno.ETIMEDOUT):
                        inconclusive_probes += 1
                        first_refused = None
                        confirmation_count = 0
                    else:
                        raise AssertionError("Unexpected loopback connection status", status)
                    elapsed = time.monotonic_ns() - timer
                    if elapsed < 1_000_000:
                        time.sleep((1_000_000 - elapsed) / 1e9)
                assert confirmation_count == 3 and first_refused is not None
                assert select.select([existing], [], [], 8)[0]
                assert existing.recv(1) == b""
            # Closing the peer after the server FIN completes the normal TCP teardown.
            process_exit_bound = started + 10_000_000_000
            assert process.wait(timeout=max(.01, (process_exit_bound-time.monotonic_ns())/1e9)) == 0
            exited = time.monotonic_ns()
            counters = admission_counts(contents(log))
            assert counters[0] == counters[2] == 0
            return dict(backend=backend, connect_observations=attempts,
                        transitional_resets=transitional_resets, inconclusive_probes=inconclusive_probes,
                        observed_admission_closed_ns=first_refused-started,
                        process_exit_observed_ns=exited-started,
                        outstanding_connections=counters[0])
        finally:
            if process.poll() is None:
                if start is None:
                    process.send_signal(signal.SIGTERM)
                process.wait(timeout=12)


def main():
    before = len(list(Path("/proc/self/fd").iterdir()))
    result = dict(scope="Raw Gateway TCP echo and orderly SIGTERM on loopback. "
                        "Admission uses the first of three consecutive ECONNREFUSED probes, "
                        "and includes harness wakeup time. Echo clients close on FIN. Both modes start a fresh production executable.",
                  source=subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"],
                                                 text=True).strip(),
                  binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), runs=[])
    try:
        for i in range(100):
            result["runs"].append(time_stop(("epoll", "asio")[i % 2]))
        result["parent_fd_delta"] = len(list(Path("/proc/self/fd").iterdir())) - before
        result["measurements"] = {}
        for backend in ("epoll", "asio"):
            rows = [row for row in result["runs"] if row["backend"]==backend]
            closed = [row["observed_admission_closed_ns"] for row in rows]
            exited = [row["process_exit_observed_ns"] for row in rows]
            result["measurements"][backend] = dict(runs=len(rows), admission_p99_ns=percentile_ns(closed,99),
                admission_max_ns=max(closed), exit_p99_ns=percentile_ns(exited,99), exit_max_ns=max(exited),
                admission_above_100ms=sum(value>100_000_000 for value in closed),
                exit_above_10s=sum(value>10_000_000_000 for value in exited))
        result["passed"] = (result["parent_fd_delta"]==0 and all(
            row["admission_above_100ms"]==row["exit_above_10s"]==0 for row in result["measurements"].values()))
    except BaseException as err:
        result["error"] = type(err).__name__
        result["passed"] = False
        raise
    finally:
        report.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({"passed":result["passed"],"measurements":result["measurements"],
                      "parent_fd_delta":result["parent_fd_delta"]},sort_keys=True))
    assert result["passed"]


if __name__ == "__main__":
    main()
