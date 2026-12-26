import argparse
import csv
import json
from pathlib import Path
import subprocess
import time

parser = argparse.ArgumentParser(description="Record actual normal ArenaServer demo output as an MP4.")
parser.add_argument("--repo", type=Path, required=True)
parser.add_argument("--build-dir", type=Path, required=True)
parser.add_argument("--python", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--pg-home", type=Path, required=True)
parser.add_argument("--number", type=int, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=False)
source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.repo, text=True).strip()
runs = args.output / "runs"
runs.mkdir()
screen = args.output / "screen.txt"
command = [
    str(args.python), "tests/lobby/V09Soak.py", "--build-dir", str(args.build_dir),
    "--pg-bin", str(args.pg_home / "lib/postgresql/14/bin"),
    "--pg-share", str(args.pg_home / "share/postgresql/14"),
    "--pg-lib", str(args.pg_home / "lib/x86_64-linux-gnu"), "--redis-bin", "/usr/bin/redis-server",
    "--output", str(runs), "--seconds", "30", "--matches", "1",
]
labels = "Login  >  Lobby  >  Match  >  Room  >  Reconnect  >  Settlement"

def write_screen(message):
    content = f"ArenaServer / Normal demo {args.number}                     Source {source[:12]}\n"
    content += "-" * 70 + "\n" + labels + "\n\n" + message
    staging = screen.with_suffix(".new")
    staging.write_text(content, encoding="ascii")
    staging.replace(screen)

def latest_sample(root):
    try:
        lines = (root / "samples.jsonl").read_text().splitlines()
        return json.loads(lines[-1]) if lines else {}
    except (OSError, ValueError):
        return {}

def observe():
    folders = sorted(runs.glob("v09-*"))
    if not folders:
        return ["Preparing private PostgreSQL, Redis and service processes..."]
    root = folders[-1]
    sample = latest_sample(root)
    rows = [
        "Command: python tests/lobby/V09Soak.py --seconds 30 --matches 1",
        f"Production paths: {len(sample.get('metrics', {}))} service metrics observed",
        f"Monotonic sample: {sample.get('seconds', 0):.2f}s",
    ]
    if sample:
        rows.extend(["", "Process RSS (KiB) and open descriptors"])
        for name, metrics in sample["resources"].items():
            rows.append(f"  {name:12} {metrics.get('rss_kb',metrics.get('rss_kib',metrics.get('rss',0))):8} KiB     {metrics.get('fd',0):3} fd")
    try:
        with (root / "matches.csv").open() as ledger:
            complete = [row for row in csv.DictReader(ledger) if row.get("checksum")]
        if complete:
            rows.extend(["", f"Settled match {complete[-1]['match']} / tick {complete[-1]['tick']}",
                         f"Game checksum {complete[-1]['checksum']}"])
    except OSError:
        pass
    return rows

def final_display(report):
    rows = [
        f"Actual elapsed: {report.get('elapsed_seconds', 0):.3f}s",
        f"Business operations: {report.get('operations', 0)}",
        f"Business errors: {report.get('business_errors', 0)}",
        f"Matches completed: {report.get('completed_matches', 0)}",
        f"Season asset difference: {report.get('season', {}).get('asset_difference', '(unavailable)')}",
        f"Graceful service shutdowns: {report.get('graceful_services', 0)} / 6",
        f"Functional result: {'PASS' if report.get('functional_smoke_passed') else 'FAIL'}",
        "", "The original report and checksum CSV are retained beside this capture.",
    ]
    write_screen("\n".join(rows))

write_screen("Starting the actual production-binary fixture.")
filtergraph = (
    "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
    f":textfile={screen}:reload=1:expansion=none:x=36:y=31"
    ":fontcolor=0xe4edf4:fontsize=18:line_spacing=7"
)
with (args.output / "ffmpeg.log").open("wb") as encoder_log:
    encoder = subprocess.Popen([
        "/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-re", "-f", "lavfi", "-i", "color=c=0x121a24:s=960x540:r=12",
        "-vf", filtergraph, "-pix_fmt", "yuv420p", "-c:v", "libx264",
        "-preset", "ultrafast", "-threads", "1", "-movflags", "+faststart",
        str(args.output / f"arena-normal-demo-{args.number}.mp4"),
    ], stdout=encoder_log, stderr=encoder_log)
    try:
        with (args.output / "driver.log").open("wb") as driver_log:
            driver = subprocess.Popen(command, cwd=args.repo, stdout=driver_log, stderr=subprocess.STDOUT)
            while driver.poll() is None:
                write_screen("\n".join(observe()))
                time.sleep(.5)
        report_path, = list(runs.glob("v09-*/report.json"))
        report = json.loads(report_path.read_text())
        assert report["commit"] == source
        final_display(report)
        time.sleep(5)
        if driver.returncode != 0 or not report.get("functional_smoke_passed"):
            raise RuntimeError("Normal demo failed")
    finally:
        if encoder.poll() is None:
            encoder.send_signal(2)
        encoder.wait(timeout=10)
    print(json.dumps({"number": args.number, "report": str(report_path), "source": source,
                      "passed": report["functional_smoke_passed"]}))
