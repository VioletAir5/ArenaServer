import json
import shlex
import shutil
import subprocess
from pathlib import Path

candidate = Path.cwd()
out = candidate / ".cache/release-candidate"
source = candidate.parent / "day37-production-integration"
donor = source / ".cache/release"
library_path = "services/gateway/libarena_gateway.a"
library = out / Path(library_path).name

commands = json.loads((donor / "compile_commands.json").read_text())
files = {
    "services/gateway/src/net/ArenaProtocol.cpp",
    "services/gateway/src/net/RequestDispatcher.cpp",
    "tests/gateway/net/MessageDispatchTest.cpp",
}
objects = {}
for entry in commands:
    if not Path(entry["file"]).is_relative_to(source):
        continue
    file = Path(entry["file"]).relative_to(source).as_posix()
    if file not in files:
        continue
    original = Path(entry["output"]).relative_to(donor).as_posix()
    obj = out / Path(original).name
    cmd = shlex.split(entry["command"])
    for i, arg in enumerate(cmd):
        if arg == entry["file"]:
            cmd[i] = str(candidate / file)
        elif arg == original or arg == entry["output"]:
            cmd[i] = str(obj)
        elif arg.startswith("-I" + str(source)) and not arg.startswith("-I" + str(donor)):
            cmd[i] = arg.replace(str(source), str(candidate), 1)
    assert str(obj) in cmd and str(candidate / file) in cmd
    print("Compile", file, flush=True)
    subprocess.run(cmd, cwd=donor, check=True)
    objects[original] = str(obj)
assert len(objects) == len(files)
shutil.copyfile(donor / library_path, library)
updates = [obj for original, obj in objects.items() if original.startswith("services/gateway/")]
members = subprocess.check_output(["ar", "t", library], text=True).splitlines()
assert all(members.count(Path(obj).name) == 1 for obj in updates)
subprocess.run(["ar", "rD", library, *updates], check=True)
assert sorted(members) == sorted(subprocess.check_output(["ar", "t", library], text=True).splitlines())

targets = [
    "tests/arena_tests",
    "services/gateway/app/ArenaServer",
    "tests/gateway/net/arena_tcp_server_test_host",
    "tests/gateway/net/arena_asio_tcp_server_test_host",
    "tests/gateway/net/arena_websocket_test_host",
]
for target in targets:
    executable = out / Path(target).name
    lines = subprocess.check_output(["ninja", "-t", "commands", target], cwd=donor, text=True).splitlines()
    [link] = [line for line in lines if f" -o {target} " in line]
    cmd = shlex.split(link.split(" && ")[1])
    cmd[cmd.index("-o") + 1] = str(executable)
    assert library_path in cmd
    cmd = [str(library) if arg == library_path else objects.get(arg, arg) for arg in cmd]
    print("Link", target, flush=True)
    subprocess.run(cmd, cwd=donor, check=True)
