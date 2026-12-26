from pathlib import Path
import json
root=Path.cwd();cache=root/'build-release/CMakeCache.txt'
values={line.split(':',1)[0]:line.split('=',1)[1] for line in cache.read_text().splitlines() if not line.startswith(('#','//')) and ':' in line and '=' in line}
assert values['CMAKE_BUILD_TYPE']=='Release' and values['ARENA_ENABLE_UBSAN'].upper() in ('OFF','FALSE','0','NO','N','')
print(json.dumps({k:values[k] for k in ('CMAKE_BUILD_TYPE','ARENA_ENABLE_UBSAN','ARENA_ENABLE_RPC_TESTS','ARENA_ENABLE_POSTGRES_TESTS','CMAKE_CXX_FLAGS','CMAKE_CXX_FLAGS_RELEASE')}))
p=root/'.cache/day35-fairness/run-release4dea.py';s=p.read_text()
s=s.replace("out=root/'.cache/day35-fairness'/('release4dea-'+time.strftime", "out=root/'.cache/day35-fairness'/('release4dea-resume-'+time.strftime")
s=s.replace(" run('configure',configure,timeout=300)"," e['configured_cache_reused_without_reconfigure']=str(root/'.cache/day35-fairness/release4dea-20261104-220925/evidence.json')\n assert (build/'CMakeCache.txt').is_file()\n save()")
s=s.replace("cfg['ARENA_ENABLE_UBSAN'][1]=='OFF'","cfg['ARENA_ENABLE_UBSAN'][1].upper() in ('OFF','FALSE','0','NO','N','')")
p.write_text(s)
