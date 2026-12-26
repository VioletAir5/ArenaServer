from argparse import Namespace
import asyncio
import json
from pathlib import Path
import sys

root = Path.cwd()
base = root.parents[2]
args = Namespace(
    repository_root=root, descriptor=root.parent/'day37-production-integration/.cache/release/shared/generated/rpc.desc',
    pg_bin=base/'.cache/postgresql14/root/usr/lib/postgresql/14/bin',
    pg_share=base/'.cache/postgresql14/root/usr/share/postgresql/14',
    pg_lib=base/'.cache/postgresql14/root/usr/lib/x86_64-linux-gnu', native_probe=None,
    report=Path(sys.argv[1]).resolve())
sys.path.insert(0,str(root/'tests/storage'))
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/"tests/auth"))
from AuthProcessIntegrationTest import PrivateCluster
from StorageRpcTest import Acceptance
from shared.runtime.rpc import RpcError

cluster=PrivateCluster(args)
test=Acceptance(args,cluster)
try:
    cluster.start()
    test.setup()
    mode=sys.argv[2]

    async def main():
        if mode=='focused':
            await test.case("reserve_match_ids_around_legacy_settlements",test.reserve_around_legacy_settlements)
        else:
            assert mode=='normal-regressions'
            await test.case("persist_restart_idempotent_result_with_redis_down",test.persist_restart_replay)
            await test.case("reserve_match_ids_around_legacy_settlements",test.reserve_around_legacy_settlements)

    asyncio.run(main())
    test.report['passed']=True
except RpcError as error:
    test.report['rpc_error']=dict(status=error.status,retryable=error.retryable)
    raise
finally:
    try:
        test.stop()
    finally:
        if (cluster.data/'postmaster.pid').exists():
            cluster.stop_server()
        cluster.tmp.cleanup()
        test.report['service_shutdowns']=test.log
        test.report['cluster_cleaned']=not cluster.root.exists()
        args.report.write_text(json.dumps(test.report,indent=2)+'\n')
