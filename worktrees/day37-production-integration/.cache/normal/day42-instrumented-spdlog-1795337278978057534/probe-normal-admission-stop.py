"""Measure when private production listeners stop accepting new TCP connections."""
from argparse import Namespace
import errno
import importlib.util
import json
from pathlib import Path
import socket
import sys
import time

source_runner, output = map(Path, sys.argv[1:3])
trial_number = int(sys.argv[3])
spec = importlib.util.spec_from_file_location("planned", source_runner)
planned = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planned)


class TimedTrial(planned.Trial):
    def owned_stop(self, pid, birth):
        row = self.report["planned_restarts"][-1]
        endpoints = [row["role"]]
        if row["role"] == "gateway":
            endpoints.append("gateway-ws")
        observations = {
            name: dict(refusal_started_ns=None, consecutive_refusals=0, attempts=0,
                       transitional=0, connection_success=0)
            for name in endpoints
        }
        start = time.monotonic_ns()
        super().owned_stop(pid, birth)
        deadline = start + 250_000_000
        while time.monotonic_ns() < deadline:
            for name, state in observations.items():
                if state["consecutive_refusals"] >= 3:
                    continue
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as peer:
                    peer.settimeout(0.015)
                    result = peer.connect_ex(("127.0.0.1",self.ports[name]))
                state["attempts"] += 1
                if result == errno.ECONNREFUSED:
                    state["consecutive_refusals"] += 1
                    if state["refusal_started_ns"] is None:
                        state["refusal_started_ns"] = time.monotonic_ns()
                else:
                    planned.require(result in (
                        0, errno.ECONNRESET, errno.ECONNABORTED, errno.EAGAIN, errno.ETIMEDOUT),
                        "unexpected connection observation")
                    state["connection_success"] += result == 0
                    state["transitional"] += result != 0
                    state["refusal_started_ns"] = None
                    state["consecutive_refusals"] = 0
            if all(state["consecutive_refusals"] >= 3 for state in observations.values()):
                break
            time.sleep(0.001)
        row["listener_cutover"] = {}
        for name,state in observations.items():
            first=state.pop("refusal_started_ns")
            row["listener_cutover"][name] = dict(**state, first_confirmed_refusal_ms=(first-start)/1e6 if first else None)
        planned.require(all(r["consecutive_refusals"]>=3 and r["first_confirmed_refusal_ms"]<=100
                            for r in row["listener_cutover"].values()),
                        "admission cutoff exceeds 100 ms")


planned.Trial = TimedTrial
raise SystemExit(planned.child(Namespace(number=trial_number,output=output)))
