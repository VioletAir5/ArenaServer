from argparse import Namespace
import asyncio
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
root = Path.cwd()
cache = Path("/home/wzt/ArenaServer/.cache")
sys.path[:0] = [str(root), str(root/"tests/storage")]
from StorageMigrationTest import Cluster
from StorageRpcTest import Acceptance

source = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
assert source == "548bc68a710464975de6009dc7900010bcc6680e"
pg = cache/"postgresql14/root/usr"
desc = cache/"day64-package-proof-1861397/build/shared/generated/rpc.desc"
args = Namespace(repository_root=root, pg_bin=pg/"lib/postgresql/14/bin",
                 pg_share=pg/"share/postgresql/14", pg_lib=pg/"lib/x86_64-linux-gnu",
                 descriptor=desc, native_probe=None)
cluster = Cluster(args)
test = Acceptance(args,cluster)
result = {"source":source,"passed":False}
try:
    cluster.start()
    test.setup()
    asyncio.run(test.case("legacy_match_allocation_and_normal_receipt", test.reserve_around_legacy_settlements))
    result["cases"] = test.report["cases"]
    result["passed"] = True
finally:
    try:
        test.stop()
        result["service_graceful_shutdowns"] = len(test.log)
    finally:
        cluster.close()
        result["cluster_cleaned"] = not cluster.root.exists()
        result["passed"] &= result["cluster_cleaned"]
        output = json.dumps(result, sort_keys=True)
        print(output)
        (cache/"day64-integrated-normal-storage-result.json").write_text(output+"\n")
