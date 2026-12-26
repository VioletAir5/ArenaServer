#!/usr/bin/env python3
"""Separate managed hot cache entry. Build and run are explicit, never automatically chained."""
import argparse, datetime, hashlib, json, os, pathlib, shlex, shutil, subprocess
P = pathlib.Path
ROOT = P("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness")
CACHE = P(__file__).resolve().parent
SHA = lambda p: hashlib.sha256(P(p).read_bytes()).hexdigest()
a = argparse.ArgumentParser()
a.add_argument("stage", choices=["build", "run"])
a.add_argument("--profile", choices=["smoke", "formal"], default="smoke")
a.add_argument("--build-dir", type=P)
args = a.parse_args()
plan = json.loads((CACHE / "preparation.json").read_text())
parent_path = P(plan["release_parent"])
parent = json.loads(parent_path.read_text())
for immutable, digest in plan["immutable_smoke"].items():
    assert SHA(immutable) == digest, immutable
head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
assert head == plan["target_head"]
assert not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()
assert not os.environ.get("LD_PRELOAD"), "No replaced clocks or loader shim"
for k in ["LD_AUDIT", "ARENA_CLOCKSHIM", "CLOCKSHIM"]:
    assert not os.environ.get(k), k
assert SHA(CACHE / "managed-hot-entry.cpp") == plan["candidate_sha256"]
assert SHA(plan["collector"]) == plan["collector_sha256"]
assert SHA(plan["original_bridge"]) == plan["original_sha256"]
for p, digest in plan["target_source_hashes"].items():
    assert SHA(ROOT / p) == digest, p
for p, digest in parent["artifacts"].items():
    if p not in {str(ROOT / x) for x in plan["parent_delta"]}:
        assert SHA(p) == digest, p
# Exactly the new passive getter and its tests may differ from this ABI parent.
changed = set(subprocess.check_output(
    ["git", "diff", "--name-only", parent["source_commit"], head], cwd=ROOT, text=True).splitlines())
assert changed == set(plan["parent_delta"]), changed
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
out = CACHE / (args.stage + "-" + args.profile + "-" + stamp)
out.mkdir()
e = {"status": "STARTED", "source_commit": head, "profile": args.profile,
     "native_workload_started": False, "formal_slo": False, "commands": [],
     "parent": str(parent_path), "parent_sha": SHA(parent_path)}
def save():
    (out / "evidence.json").write_text(json.dumps(e, indent=2) + "\n")
def call(label, argv, cwd=ROOT):
    with (out / (label + ".log")).open("w") as log:
        p = subprocess.Popen(list(map(str, argv)), cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        row = {"label": label, "pid": p.pid, "argv": list(map(str, argv)), "cwd": str(cwd)}
        e["commands"].append(row); save()
        print(json.dumps(row), flush=True)
        row["rc"] = p.wait()
    save()
    if row["rc"]: raise RuntimeError((label, row["rc"]))
def changed_command(origin, source, obj):
    c = origin[:]
    c[c.index("-c") + 1] = str(source)
    c[c.index("-o") + 1] = str(obj)
    dep = P(str(obj) + ".d")
    if "-MF" in c: c[c.index("-MF") + 1] = str(dep)
    else: c += ["-MD", "-MF", str(dep)]
    assert "-O3" in c and "-DNDEBUG" in c
    assert not any("-fsanitize" in x or "--wrap" in x for x in c)
    return c
try:
    if args.stage == "build":
        origin = parent["fresh_compile_commands"][-1]
        assert "manual2s.cpp" in origin[origin.index("-c") + 1]
        obj = out / "managed.o"
        command = changed_command(origin, CACHE / "managed-hot-entry.cpp", obj)
        command += ["-DARENA_FORMAL_ENTRY=" + ("1" if args.profile == "formal" else "0"),
                    "-I" + str(P(plan["collector"]).parent)]
        call("compile-managed", command)
        worker_parent = json.loads(P(plan["worker_compile_evidence"]).read_text())
        worker = next(c for c in worker_parent["fresh_compile_commands"]
                      if P(c[c.index("-c") + 1]).name == "RoomWorker.cpp")
        worker_obj = out / "RoomWorker.cpp.o"
        call("compile-current-worker", changed_command(
            worker, ROOT / "services/room/worker/src/RoomWorker.cpp", worker_obj))
        old_worker = P(plan["worker_parent_archive"])
        members = subprocess.check_output(["ar", "t", str(old_worker)], text=True).splitlines()
        assert members == ["RoomWorker.cpp.o"], members
        new_worker = out / old_worker.name
        shutil.copyfile(old_worker, new_worker)
        call("archive-current-worker", ["ar", "r", str(new_worker), str(worker_obj)])
        call("index-current-worker", ["ranlib", str(new_worker)])
        link = parent["links"][1][:]
        old_obj = parent["fresh_compile_commands"][-1]
        old_obj = old_obj[old_obj.index("-o") + 1]
        assert link.count(old_obj) == 1 and link.count(str(old_worker)) == 1
        elf = out / "managed-entry"
        link = [str(obj) if x == old_obj else str(new_worker) if x == str(old_worker) else x
                for x in link]
        link[link.index("-o") + 1] = str(elf)
        link = [x for x in link if not x.startswith("-Wl,-Map=")]
        link.append("-Wl,-Map=" + str(out / "managed.map"))
        assert not any("gtest" in x or "--wrap" in x for x in link)
        rec = next(x for x in parent["commands"] if x["label"] == "link-helper")
        call("link-managed", link, P(rec["cwd"]))
        dependencies = {}
        for dep in [out / "managed.o.d", out / "RoomWorker.cpp.o.d"]:
            for name in shlex.split(dep.read_text().replace("\\\n", " ").split(":", 1)[1]):
                p = P(name); p = p if p.is_absolute() else ROOT / p
                dependencies[str(p.resolve())] = SHA(p)
        text = (out / "managed.map").read_text()
        assert str(new_worker) + "(RoomWorker.cpp.o)" in text
        assert "libarena_auth.a(JwtTokens.cpp.o)" in text
        assert "libarena_lobby_service.a(" not in text
        assert str(old_worker) + "(" not in text
        e.update(status="BUILT_NOT_RUN", ELF=str(elf), dependencies=dependencies,
                 artifacts={str(p): SHA(p) for p in [obj, worker_obj, new_worker, elf, out / "managed.map"]})
    else:
        assert args.build_dir
        built = json.loads((args.build_dir / "evidence.json").read_text())
        assert built["status"] == "BUILT_NOT_RUN" and built["profile"] == args.profile
        assert built["source_commit"] == head
        for group in ["dependencies", "artifacts"]:
            for p, digest in built[group].items(): assert SHA(p) == digest, p
        state = out / "state"; state.mkdir()
        e["native_workload_started"] = True
        # A nonzero result is preserved. No automatic retry, clocks, or guard extension.
        call("managed-entry", [built["ELF"], state, "--" + args.profile])
        e["status"] = "SMOKE_PASS_NOT_FORMAL" if args.profile == "smoke" else "FORMAL_CANDIDATE_TERMINAL_REQUIRES_AUDIT"
    for p, digest in plan["target_source_hashes"].items(): assert SHA(ROOT / p) == digest, p
    for p, digest in parent["artifacts"].items():
        if p not in {str(ROOT / x) for x in plan["parent_delta"]}: assert SHA(p) == digest, p
except Exception as exc:
    e["status"] = "FAILED_NO_RETRY"; e["error"] = repr(exc)
finally:
    save(); print(json.dumps({"out": str(out), "status": e["status"]}), flush=True)
raise SystemExit(0 if e["status"] not in ["STARTED", "FAILED_NO_RETRY"] else 1)
