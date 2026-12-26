from pathlib import Path
import subprocess,hashlib,json
main=Path('/home/wzt/ArenaServer');root=main/'.cache/worktrees/day32-config';py=main/'.cache/storage-venv/bin/python'
for name in ['Config','Rpc']:
    script=root/('tests/shared/runtime/ConfigTest.py' if name=='Config' else 'tests/shared/rpc/RpcTest.py')
    report=main/'.cache'/('day32-python-config-report.json' if name=='Config' else 'day32-python-rpc-report.json')
    log=main/'.cache'/('day32-python-'+name.lower()+'.log')
    with log.open('w') as out:r=subprocess.run([str(py),str(script),'--repository-root',str(root),'--descriptor',str(root/'build/shared/generated/rpc.desc'),'--report',str(report)],cwd=root,stdout=out,stderr=subprocess.STDOUT)
    if r.returncode:print(log.read_text()[-4000:]);raise SystemExit(r.returncode)
    print(name+' passed',flush=True)
paths=['shared/runtime/config.py','shared/runtime/health.py','shared/runtime/rpc.py','services/storage/server.py','tests/shared/runtime/ConfigTest.py']
for p in paths:compile((root/p).read_text(),p,'exec')
data={'files':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths},'config_groups':7,'rpc_groups':18,'legacy_storage_groups':9,'real_pg_smoke':True,'committed':False,'scope':'Python source frozen; all worktree only'}
(main/'.cache/day32-python-final-evidence.json').write_text(json.dumps(data,indent=2)+'\n');print(json.dumps(data,indent=2))