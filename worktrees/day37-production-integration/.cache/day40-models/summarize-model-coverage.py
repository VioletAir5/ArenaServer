"""Summarize each implementation's whole-file GCC coverage with unchanged baseline scope."""
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys


MODELS = {
    "MatchQueue.cpp": "services/match/src/MatchQueue.cpp",
    "OnlineRegistry.cpp": "services/lobby/src/OnlineRegistry.cpp",
    "RoomRuntime.cpp": "services/room/src/RoomRuntime.cpp",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reference(path):
    return {"path": str(path), "sha256": sha(path)}


def model_coverage(name, source_file, gcov_dir, baseline):
    path = gcov_dir / (name + ".gcov.json.gz")
    with gzip.open(path, "rt") as stream:
        data = json.load(stream)
    source = next(entry for entry in data["files"] if entry["file"].endswith("/" + source_file))
    lines = defaultdict(int)
    branches = []
    for entry in source["lines"]:
        lines[entry["line_number"]] += entry["count"]
        branches.extend(entry["branches"])
    lines_hit = sum(count > 0 for count in lines.values())
    branches_hit = sum(branch["count"] > 0 for branch in branches)
    assert len(lines) == baseline["physical_lines"]
    assert len(branches) == baseline["branches"]
    line_percent = 100 * lines_hit / len(lines)
    branch_percent = 100 * branches_hit / len(branches)
    pending = defaultdict(int)
    for entry in source["lines"]:
        pending[entry["line_number"]] += sum(not b["throw"] and b["count"] == 0
                                            for b in entry["branches"])
    nongenerated = [branch for branch in branches if not branch["throw"]]
    return {
        "source": source_file, "source_sha256": sha(Path(source_file)), "gcov": reference(path),
        "line_percent": line_percent, "branch_percent": branch_percent,
        "baseline_line_percent": baseline["line_percent"],
        "baseline_branch_percent": baseline["branch_percent"],
        "lines_covered": lines_hit, "physical_lines": len(lines),
        "branches_covered": branches_hit, "branches": len(branches),
        "non_throw_branches": len(nongenerated),
        "non_throw_branches_covered": sum(b["count"] > 0 for b in nongenerated),
        "missed_non_throw_branches_by_line": {n: v for n, v in sorted(pending.items()) if v},
        "thresholds_met": line_percent >= 90 and branch_percent >= 80,
    }


def main():
    gcov_dir, baseline_path, report_path = map(Path, sys.argv[1:])
    baseline = json.loads(baseline_path.read_text())
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    for path in MODELS.values():
        assert subprocess.run(["git", "diff", "--quiet", baseline["source_commit"], "--", path]).returncode == 0
    result = {name: model_coverage(name, source, gcov_dir, baseline["implementation_coverage"][name])
              for name, source in MODELS.items()}
    report_path.write_text(json.dumps({
        "source_commit": revision, "baseline": reference(baseline_path),
        "raw_gcc_branches": True, "coverage": result,
    }, indent=2) + "\n")
    for name, row in result.items():
        print(f"{name} {row['line_percent']:.2f}% lines, {row['branch_percent']:.2f}% branches "
              f"({row['branches_covered']}/{row['branches']})")


if __name__ == "__main__":
    main()
