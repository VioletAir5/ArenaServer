import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess

def summarize(binary, capture):
    threads = {}
    sites = defaultdict(list)
    for line in capture.read_text().splitlines():
        kind, tid, *fields = line.split("\t")
        if kind == "thread":
            if tid in threads:
                raise ValueError("duplicate thread summary")
            threads[tid] = tuple(map(int, fields))
        elif kind == "site":
            address, *counts = fields
            counts = tuple(map(int, counts))
            if len(counts) != 6:
                raise ValueError("site schema")
            samples, elapsed, off_cpu, long, long_off_cpu, maximum = counts
            if not (long <= samples and maximum <= off_cpu <= elapsed and long_off_cpu <= off_cpu):
                raise ValueError("site counters")
            sites[int(address, 16)].append((tid, counts))
        else:
            raise ValueError("unknown row")
    if not threads or not sites:
        raise ValueError("missing thread or site summaries")
    masks = {row[1] for row in threads.values()}
    if len(masks) != 1:
        raise ValueError("mixed sample rates")
    [mask] = masks
    per_thread = defaultdict(int)
    for rows in sites.values():
        for tid, counts in rows:
            if tid not in threads:
                raise ValueError("site with no teardown summary")
            per_thread[tid] += counts[0]
    for tid, (span, _, calls, sample, lost) in threads.items():
        if span <= 0 or calls < sample or sample != per_thread[tid] + lost:
            raise ValueError(f"incomplete thread summary for {tid}")
    exposure = sum(row[0] for row in threads.values())
    addresses = sorted(sites)
    symbols = subprocess.check_output(
        ["addr2line", "-a", "-f", "-C", "-i", "-e", str(binary)],
        input="".join(f"{address - 1:x}\n" for address in addresses),
        text=True,
    ).splitlines()
    resolved = {}
    cursor = 0
    for address in addresses:
        if cursor >= len(symbols) or int(symbols[cursor], 16) != address - 1:
            raise ValueError("incomplete ELF symbol resolution")
        cursor += 1
        frames = []
        while cursor + 1 < len(symbols) and not symbols[cursor].startswith("0x"):
            frames.append(dict(function=symbols[cursor], source=symbols[cursor + 1]))
            cursor += 2
        if not frames:
            raise ValueError("no ELF stack frame")
        resolved[address] = frames
    if cursor != len(symbols):
        raise ValueError("unexpected ELF symbol output")
    result = []
    for address in addresses:
        counts = [row for _, row in sites[address]]
        samples, elapsed, off_cpu, long, long_off_cpu = (sum(row[i] for row in counts) for i in range(5))
        result.append(dict(
            return_pc=hex(address), inline_frames=resolved[address],
            **resolved[address][-1],
            samples=samples, elapsed_ns=elapsed, off_cpu_ns=off_cpu, long_samples=long,
            long_off_cpu_ns=long_off_cpu, max_off_cpu_ns=max(row[5] for row in counts),
            estimated_long_off_cpu_share=(mask + 1) * long_off_cpu / exposure,
        ))
    result.sort(key=lambda row: row["long_off_cpu_ns"], reverse=True)
    return dict(binary=str(binary), capture=str(capture), sample_period=mask + 1,
                thread_count=len(threads), total_thread_exposure_ns=exposure,
                total_lock_calls=sum(row[2] for row in threads.values()),
                total_samples=sum(row[3] for row in threads.values()),
                lost_samples=sum(row[4] for row in threads.values()),
                long_wait_threshold_ns=50_000,
                limits=["Instrumented references to pthread_mutex_lock only.",
                        "Thread exposure spans the first lock attempt to normal exit.",
                        "Off-CPU time inside lock may include scheduler preemption."],
                sites=result)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.binary, args.capture), indent=2))
