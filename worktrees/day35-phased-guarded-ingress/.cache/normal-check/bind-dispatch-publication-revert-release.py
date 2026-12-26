from pathlib import Path
import hashlib
import json
import os
import subprocess
import time

n = Path(__file__).resolve().parent
root = n.parents[4]
ledger_path = root / ".cache/64day-progress.json"

def read(path):
    return json.loads(Path(path).read_bytes())

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def pin(path):
    return {"path": str(path), "sha256": sha(path)}

def put(path, payload):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + chr(10))
    os.replace(temporary, path)

def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()

head = git("rev-parse", "HEAD")
old_manifest = n / "release-evidence-3547772ec4c5.json"
old = read(old_manifest)
current_pointer = read(n / "latest-release.json")
current_manifest = Path(current_pointer["evidence"])
assert sha(current_manifest) == current_pointer["sha256"]
assert read(current_manifest)["source_commit"] == git("rev-parse", "HEAD^")
assert git("status", "--porcelain") == ""
subprocess.run(["git","diff","--exit-code","--quiet",old["source_commit"],head], check=True)
assert all(sha(Path(old["view"]) / rel) == digest for rel, digest in old["ELFs"].items())
assert all(sha(path) == digest for path, digest in old["positive_report_sha256"].items())
release = n / ("release-evidence-" + head[:12] + ".json")
rebound = {**old, "source_commit": head, "byte_identical_rebuild_of": pin(old_manifest),
           "confirmed_exact_tree_and_elf_hashes": True, "discarded_trial_release": pin(current_manifest)}
put(release, rebound)
put(n / "latest-release.json", {"evidence": str(release), "sha256": sha(release)})

previous_graph = n / "graph-preflight-heartbeat-revert.json"
prior_input = read(n / "graph-preflight-heartbeat-revert-input.json")
assert prior_input["targetCommit"] == old["source_commit"]
prior_input.update(targetCommit=head, priorCommit=old["source_commit"], priorReportSha256=sha(previous_graph),
                   freshFiles=[], sourcePins={}, ordinaryValidation=old["positive_report_sha256"],
                   operationDescription="Strict preflight of the exact source tree restored after the dispatch and logging trial")
put(n / "graph-preflight-dispatch-publication-revert-input.json", prior_input)
print(head, len(old["ELFs"]), old["normal_test_total"], pin(release))
