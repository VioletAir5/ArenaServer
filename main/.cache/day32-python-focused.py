from pathlib import Path
import subprocess
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config';py=main/'.cache/storage-venv/bin/python'
commands=[('config',[str(py),str(root/'tests/shared/runtime/ConfigTest.py'),'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--report',str(main/'.cache/day32-python-config-report.json')]),('rpc',[str(py),str(root/'tests/shared/rpc/RpcTest.py'),'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--report',str(main/'.cache/day32-python-rpc-report.json')]),('storage',[str(py),str(root/'tests/shared/clock/RunWithClock.py'),'--clock-shim',str(main/'build/tests/shared/clock/libarena_test_clock.so'),'--sanitizer-binary',str(main/'build/tests/shared/rpc/arena_storage_probe'),'--',str(py),str(root/'tests/storage/StorageRpcTest.py'),'--repository-root',str(root),'--pg-bin',str(main/'.cache/postgresql14/root/usr/lib/postgresql/14/bin'),'--pg-share',str(main/'.cache/postgresql14/root/usr/share/postgresql/14'),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--native-probe',str(main/'build/tests/shared/rpc/arena_storage_probe'),'--report',str(main/'.cache/day32-legacy-storage-rpc-report.json')])]
for name,command in commands:
    path=main/'.cache'/('day32-python-'+name+'.log')
    print('Running '+name,flush=True)
    with path.open('w') as log:r=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT)
    print(path.read_text()[-1800:],flush=True)
    if r.returncode:raise SystemExit(r.returncode)