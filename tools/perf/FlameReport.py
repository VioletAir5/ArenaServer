#!/usr/bin/env python3
"""Report user CPU samples and scheduler sleep time from a mixed Linux perf capture."""
import argparse
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree as ET

OFF_CPU = "offcpu-time"
FIELDS = "comm,pid,tid,time,period,event,ip,sym,dso"
HEADER = re.compile(
    r"^\s*(?P<comm>\S.*?)\s+(?P<pid>\d+)(?:/\s*\d+)?\s+"
    r"(?P<seconds>\d+)\.(?P<nanoseconds>\d{9}):\s*(?P<period>\d+)\s+"
    r"(?P<event>\S+?):(?:[ \t]+(?P<frame>.*?))?[ \t]*$")
FRAME = re.compile(r"^\s*(?:0x)?[a-fA-F0-9]+\s+(.+?)\s+\((.*)\)\s*$")
SYMBOL_OFFSET = re.compile(r"\+0x[0-9a-fA-F]+(?:/0x[0-9a-fA-F]+)?$")
WAIT_SITES = (
    ("lock_wait", re.compile(r"mutex_lock|mutex::lock|rwlock_(?:rd|wr)lock|rt_mutex|queued_spin_lock")),
    ("io_wait", re.compile(r"fdatasync|fsync|pwrite|pread|io_schedule|jbd2_log_wait_commit|folio_wait_bit")),
    ("event_wait", re.compile(r"epoll_wait|ep_poll|poll_schedule_timeout|pthread_cond_wait|sem_wait")),
    ("timer_wait", re.compile(r"nanosleep|schedule_timeout|hrtimer")),
)


def file_ref(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return dict(path=str(path.resolve()), sha256=digest.hexdigest())


def frame_from(line, line_no):
    parts = FRAME.match(line)
    if parts is None:
        raise ValueError(f"unexpected perf frame at line {line_no}")
    name, dso = parts.groups()
    return SYMBOL_OFFSET.sub("", name), dso


def samples(stream, lost):
    """Consume perf caller stacks in leaf-first order without discarding unresolved events."""
    current = None
    frames = []
    for number, line in enumerate(stream, 1):
        line = line.rstrip()
        if "PERF_RECORD_LOST" in line or "LOST_SAMPLES" in line:
            lost.append(line)
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if header := HEADER.match(line):
            if current is not None:
                yield current, tuple(frames)
            current = header.groupdict()
            frames = [frame_from(current["frame"], number)] if current["frame"] else []
        elif current is not None and line[:1].isspace():
            frames.append(frame_from(line, number))
        else:
            raise ValueError(f"unexpected perf record at line {number}")
    if current is not None:
        yield current, tuple(frames)


def category_and_leaf(off_cpu, frames):
    unknown = ("[unknown]", "[unknown]")
    if not frames:
        return "unclassified", unknown
    if not off_cpu:
        return ("unclassified" if frames[0][0] == "[unknown]" else "cpu"), frames[0]
    for frame in frames:
        for category, symbol in WAIT_SITES:
            if symbol.search(frame[0]):
                return category, frame
    # A futex may park either an idle condition variable or a contended mutex.
    return "unclassified", frames[0]


@dataclass
class Profile:
    unit: str
    samples: int = 0
    first_ns: int | None = None
    last_ns: int | None = None
    categories: Counter = field(default_factory=Counter)
    exclusive: Counter = field(default_factory=Counter)
    stacks: Counter = field(default_factory=Counter)

    def observe(self, header, frames):
        off = self.unit == "blocked_ns"
        weight = int(header["period"]) if off else 1
        if weight <= 0:
            raise ValueError("sample period must be positive")
        stamp = int(header["seconds"]) * 1_000_000_000 + int(header["nanoseconds"])
        self.samples += 1
        self.first_ns = stamp if self.first_ns is None else min(stamp, self.first_ns)
        self.last_ns = stamp if self.last_ns is None else max(stamp, self.last_ns)
        category, (leaf, dso) = category_and_leaf(off, frames)
        self.categories[category] += weight
        self.exclusive[category, leaf, dso] += weight
        stack = tuple(f"{symbol} ({module})" for symbol, module in reversed(frames))
        self.stacks[(header["comm"], category, *(stack or ("[unknown]",)))] += weight

    def summary(self):
        total = sum(self.categories.values())
        explained = total - self.categories["unclassified"]
        span = self.last_ns - self.first_ns if self.first_ns is not None else None
        return dict(unit=self.unit, samples=self.samples, first_ns=self.first_ns,
                    last_ns=self.last_ns, observed_timestamp_span_ns=span, total_weight=total,
                    classified_fraction=explained / total if total else None,
                    categories=dict(self.categories),
                    top_sites=[dict(category=category, function=leaf, module=dso, weight=weight,
                                    fraction=weight / total)
                               for (category, leaf, dso), weight in self.exclusive.most_common(3)])


def summarize(stream, cpu_event):
    on_cpu, off_cpu = Profile("samples"), Profile("blocked_ns")
    lost = []
    other = Counter()
    for header, stack in samples(stream, lost):
        name = header["event"]
        if name == cpu_event:
            on_cpu.observe(header, stack)
        elif name == OFF_CPU:
            off_cpu.observe(header, stack)
        else:
            other[name] += 1
    return on_cpu, off_cpu, lost, other


@dataclass
class Node:
    weight: int = 0
    children: dict = field(default_factory=dict)

    def include(self, stack, weight):
        node = self
        node.weight += weight
        for name in stack:
            node = node.children.setdefault(name, Node())
            node.weight += weight


def flame_svg(profile, title, path):
    root = Node()
    for stack, weight in profile.stacks.items():
        root.include(stack, weight)
    frame_depth = max(map(len, profile.stacks))
    width, row_height, margin = 1200, 18, 12
    height = 40 + (frame_depth + 1) * row_height
    image = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=str(width), height=str(height),
                       viewBox=f"0 0 {width} {height}", role="img")
    ET.SubElement(image, "title").text = title
    ET.SubElement(image, "rect", width=str(width), height=str(height), fill="#fff")
    ET.SubElement(image, "text", x="12", y="20", fill="#171717",
                  attrib={"font-size": "15", "font-family": "sans-serif"}).text = title
    full_width = width - 2 * margin
    pending = [(root, "All weighted profiles", 0, margin)]
    while pending:
        node, name, depth, x = pending.pop()
        span = full_width * node.weight / root.weight
        y = height - (depth + 1) * row_height
        hue = int.from_bytes(hashlib.sha256(name.encode()).digest()[:2], "big") % 55
        group = ET.SubElement(image, "g")
        ET.SubElement(group, "title").text = f"{name} · {node.weight} {profile.unit} · {node.weight/root.weight:.2%}"
        ET.SubElement(group, "rect", x=f"{x:.3f}", y=str(y), width=f"{span:.3f}", height="17",
                      fill=f"hsl({hue}, 78%, 75%)", stroke="#fff")
        chars = int((span - 5) / 7)
        if chars >= 4:
            label = name if len(name) <= chars else name[:chars-1] + "…"
            ET.SubElement(group, "text", x=f"{x + 3:.3f}", y=str(y + 12), fill="#171717",
                          attrib={"font-size": "11", "font-family": "monospace"}).text = label
        next_x = x
        for child_name, child in sorted(node.children.items()):
            pending.append((child, child_name, depth + 1, next_x))
            next_x += full_width * child.weight / root.weight
    with path.open("xb") as stream:
        ET.ElementTree(image).write(stream, encoding="utf-8", xml_declaration=True)


def report(directory, capture, script, cpu_event):
    directory.mkdir(mode=0o700, parents=True)
    if capture:
        exported = directory / "perf-script.txt"
        command = ["perf", "script", "--ns", "--show-lost-events", "-F", FIELDS, "-i", str(capture)]
        with exported.open("xb") as out, (directory / "perf-script.stderr").open("xb") as errors:
            subprocess.run(command, stdout=out, stderr=errors, check=True, timeout=120)
        script = exported
    else:
        command = None
    with script.open(encoding="utf-8") as stream:
        cpu, off, lost, other = summarize(stream, cpu_event)
    outputs = {}
    for profile, basename, title in ((cpu, "on-cpu.svg", "On-CPU samples"),
                                      (off, "off-cpu.svg", "Off-CPU blocked time")):
        if profile.samples:
            path = directory / basename
            flame_svg(profile, title, path)
            outputs[basename] = file_ref(path)
    cpu_info, off_info = cpu.summary(), off.summary()
    value = dict(capture=file_ref(capture) if capture else None, perf_script=file_ref(script),
                 decoder_argv=command, events=dict(cpu=cpu_event, off_cpu=OFF_CPU),
                 on_cpu=cpu_info, off_cpu=off_info, lost_records=lost, other_events=dict(other),
                 plots=outputs,
                 represented_classification_gate=all(
                     info["classified_fraction"] is not None and info["classified_fraction"] >= .90
                     for info in (cpu_info, off_info)) and not lost,
                 measured_overhead_fraction=None,
                 duration_note="Off-CPU accumulated records may share dump timestamps. Establish the 60s steady window and overhead with paired runtime evidence.")
    with (directory / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(value, stream, allow_nan=False, indent=2)
        stream.write("\n")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--perf-data", type=Path)
    source.add_argument("--script", type=Path, help=f"existing text from perf script --ns -F {FIELDS}")
    parser.add_argument("--cpu-event", default="cpu-clock:u")
    parser.add_argument("--report-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.cpu_event == OFF_CPU:
        parser.error("--cpu-event must designate an on-CPU counter")
    try:
        value = report(args.report_dir, args.perf_data, args.script, args.cpu_event)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"profile report error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(dict(report=str(args.report_dir / "report.json"),
                          on_cpu=value["on_cpu"]["samples"], off_cpu=value["off_cpu"]["samples"])))
    return int(not value["represented_classification_gate"])


if __name__ == "__main__":
    sys.exit(main())
