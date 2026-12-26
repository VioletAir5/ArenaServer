from pathlib import Path
import hashlib,json,shlex,subprocess

root = Path(__file__).resolve().parents[3]
build = root / ".cache/native-production"
work = Path(__file__).resolve().parent
normal = work.parent
pointer = json.loads((normal/"public-candidate.json").read_bytes())
closed = json.loads((Path(pointer["run"])/"evidence.json").read_bytes())
assert closed["controller_reaped"]
commands = json.loads((build/"compile_commands.json").read_bytes())
old = "9d5bf9a8ad4417229010f7ff49647e347e3334f5"
candidate = subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()
assert candidate == closed["source_commit"]
relative = "services/room/worker/src/RoomWire.cpp"
prior = work/"RoomWire-baseline.cpp"
prior.write_bytes(subprocess.check_output(["git","show",old+":"+relative],cwd=root))

def entry(file):
    rows = [r for r in commands if r["file"].endswith(file)]
    result, = rows
    return result

def compile_entry(row, source, output):
    command = shlex.split(row["command"])
    assert "-c" in command and "-o" in command and "&&" not in command
    command[command.index("-c")+1] = str(source)
    command[command.index("-o")+1] = str(output)
    subprocess.run(command, cwd=row["directory"],check=True)

compile_entry(entry("tests/room/RoomWireTest.cpp"), work/"bench.cpp",work/"bench.o")
wire=entry(relative)
compile_entry(wire,prior,work/"RoomWire-baseline.o")
links = subprocess.check_output(
    ["ninja","-t","commands","tests/room/arena_room_wire_tests"],cwd=build,text=True
).splitlines()
link = next(line for line in reversed(links)
            if "RoomWireTest.cpp.o" in line and " -o tests/room/arena_room_wire_tests " in line)
parts = shlex.split(link)
assert parts[:2] == [":","&&"]
args = parts[2:parts.index("&&",2)]
at = next(i for i,a in enumerate(args) if a.endswith("/RoomWireTest.cpp.o"))
args[at] = str(work/"bench.o")

def compare(name, override=()):
    cmd=args.copy()
    binary=work/name
    cmd[cmd.index("-o")+1]=str(binary)
    cmd[at+1:at+1]=list(map(str,override))
    subprocess.run(cmd,cwd=build,check=True)
    result=subprocess.check_output([str(binary)],text=True,cwd=root)
    return [{"authorization_entries":n,"iterations":iterations,"operator_new_calls":calls,"requested_bytes":size}
            for n,iterations,calls,size in (map(int,line.split()) for line in result.splitlines())]

old_samples=compare("baseline",[work/"RoomWire-baseline.o"])
new_samples=compare("candidate")
assert [r["authorization_entries"] for r in old_samples] == [2,4,16]
assert all(new["iterations"] == preceding["iterations"] and new["operator_new_calls"] < preceding["operator_new_calls"]
           for preceding,new in zip(old_samples,new_samples))
def pin(p):
    return {"path":str(p),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
report = work/"result.json"
report.write_text(json.dumps({"scope":"Local deterministic canonical protobuf parse, global C++ operator new requests only, no timing or allocator RSS claim",
                             "build_flags":"Exact existing CMake release compiler invocations",
                             "baseline":old,"candidate":candidate,
                             "source":pin(work/"bench.cpp"),"results":{"baseline":old_samples,"candidate":new_samples}},
                            indent=2) + chr(10))
print(json.dumps({"report":pin(report),"baseline":old_samples,"candidate":new_samples}))
