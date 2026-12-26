from pathlib import Path
import hashlib
import json
import subprocess
import sys
import xml.etree.ElementTree as ET

out = Path(__file__).resolve().parent
source = out.parents[1]
build = source / ".cache/native-production"
tests = out / "production-tests-f810294"
tests.mkdir(exist_ok=True)
gtest_json = source.parent / "day37-overload-log-volume/.cache/input-log-build/positive-gateway-log-results.json"

def run(command, log=None):
    if log is None:
        return subprocess.check_output(command, cwd=source, text=True)
    with log.open("w") as stream:
        result = subprocess.run(command, cwd=source, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        print(log.read_text()[-3500:])
    result.check_returncode()

def sha(file):
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()

cache = (build / "CMakeCache.txt").read_text()
assert "CMAKE_BUILD_TYPE:STRING=Release" in cache and "ARENA_ENABLE_UBSAN:BOOL=OFF" in cache
assert not run(["git","status","--porcelain"]).strip()
head = run(["git","rev-parse","HEAD"]).strip()
run([sys.executable,"-B",out/"verify-core-production-lease-profile.py"], tests/"verify-core.log")
evidence = json.loads((tests/"core-integrated-positive.json").read_text())
assert evidence["source_commit"]==head and evidence["normal_test_total"]==30

binary = tests/"arena_input_log_focused"
run(["/usr/bin/g++-15","-no-pie",out/"RoomInputLogTest.o",out/"MessageDispatchTest.o","-o",binary,
     build/"services/gateway/libarena_gateway.a",build/"lib/libgtest_main.a",
     build/"shared/libarena_shared.a","-lprotobuf",build/"shared/libarena_logging.a",
     "-lcrypto","-lspdlog","-lfmt",build/"lib/libgtest.a"], tests/"gateway-link.log")
rows = json.loads(gtest_json.read_text())
names = [suite["name"]+"."+case["name"] for suite in rows["testsuites"] for case in suite["testsuite"]]
assert len(names)==16
xml = tests/"gateway-production-positive.xml"
run([binary,"--gtest_filter="+":".join(names),"--gtest_output=xml:"+str(xml)],
    tests/"gateway-production-positive.log")
root = ET.parse(xml).getroot()
assert root.attrib["tests"]=="16" and root.attrib["failures"]=="0"
tests_pins = evidence["positive_report_sha256"]
tests_pins[str(xml)] = sha(xml)

setup = out/"setup-room-status-positive.log"
assert "Ran 5 tests" in setup.read_text()
tests_pins[str(setup)] = sha(setup)
for side in ("lease-profile-gateway-positive.xml","lease-profile-launcher-positive.log"):
    tests_pins[str(out/side)] = sha(out/side)
paths = (
    "shared/generated/rpc.desc",
    "services/auth/ArenaAuth", "services/lobby/ArenaLobby",
    "services/gateway/app/ArenaServer", "services/room/worker/ArenaRoom",
    "tests/lobby/arena_public_hot_producer",
    "tests/shared/rpc/arena_rpc_multiplex_tests", "tests/lobby/arena_lobby_service_tests",
    "tests/lobby/arena_lobby_authority_tests",
)
for path in paths[1:]:
    dependencies=run(["ldd",build/path])
    assert "libubsan" not in dependencies and "libasan" not in dependencies, path
assert head==run(["git","rev-parse","HEAD"]).strip() and not run(["git","status","--porcelain"]).strip()
e = {"status":"passed","source_commit":head,"view":str(build),
     "build_profile":{"type":"Release","compiler":"GCC 15","undefined_behavior_sanitizer":False},
     "ELFs":{path:sha(build/path) for path in paths},
     "focused_gateway_test_sha256":sha(binary),"positive_report_sha256":tests_pins,
     "normal_test_total":55}
path = out/("release-evidence-"+head[:12]+".json")
path.write_text(json.dumps(e,indent=2)+chr(10))
pointer = {"evidence":str(path),"sha256":sha(path)}
(out/"latest-release.json").write_text(json.dumps(pointer,indent=2)+chr(10))
print(json.dumps({**pointer,"normal_test_total":55,"source_commit":head}))
