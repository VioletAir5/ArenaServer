import shlex
import subprocess
from pathlib import Path

TARGETS = (
    "services/auth/ArenaAuth",
    "services/lobby/ArenaLobby",
    "services/room/worker/ArenaRoom",
    "services/gateway/app/ArenaServer",
    "tests/gateway/net/arena_asio_tcp_server_test_host",
)

root = Path.cwd()
out = Path(__file__).resolve().parent
release = root / ".cache/release"
obj = out / "MutexAcquireProfile.o"
subprocess.run(["/usr/bin/g++-15", "-std=c++23", "-O3", "-DNDEBUG",
                "-Wall", "-Wextra", "-Werror", "-pthread", "-fPIE",
                "-c", str(out / "MutexAcquireProfile.cpp"), "-o", str(obj)], check=True)
for target in TARGETS:
    original = release / target
    candidate = out / "service-probe" / target
    candidate.parent.mkdir(parents=True, exist_ok=True)
    lines = subprocess.check_output(["ninja", "-t", "commands", target], cwd=release, text=True).splitlines()
    [line] = [line for line in lines if f" -o {target} " in line]
    args = shlex.split(line.split(" && ")[1])
    args[args.index("-o") + 1] = str(candidate)
    args.extend([str(obj), "-Wl,--wrap=pthread_mutex_lock"])
    subprocess.run(args, cwd=release, check=True)
    info = subprocess.check_output(["readelf", "-Wh", str(candidate)], text=True)
    assert any("Type:" in line and ("EXEC" in line or "DYN" in line) for line in info.splitlines()), target
    if any("Type:" in line and "DYN" in line for line in info.splitlines()):
        headers = subprocess.check_output(["readelf", "-Wl", str(candidate)], text=True)
        first_load = next(line.split() for line in headers.splitlines() if line.strip().startswith("LOAD "))
        assert int(first_load[1], 16) == int(first_load[2], 16) == 0, target
    symbols = subprocess.check_output(["nm", str(candidate)], text=True)
    assert any(line.endswith(" T __wrap_pthread_mutex_lock") for line in symbols.splitlines()), target
    assert original.is_file()
    print(target, "linked and addressable", flush=True)
