from pathlib import Path
import subprocess
main=Path('/home/wzt/ArenaServer')
root=main/'.cache/worktrees/day32-config'
commands=[['cmake','-S',str(root),'-B',str(root/'build'),'-DCMAKE_BUILD_TYPE=Debug','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DCMAKE_C_COMPILER=/usr/bin/gcc-15','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST='+str(main/'build/_deps/googletest-src')],['cmake','--build',str(root/'build'),'--target','arena_runtime_config_tests','-j','4'],['ctest','--test-dir',str(root/'build'),'-R','^RuntimeConfigTest','--output-on-failure']]
for index,cmd in enumerate(commands):
    path=main/'.cache'/f'day32-config-core-{index}.log'
    print('Running '+' '.join(cmd),flush=True)
    with path.open('w') as log:
        result=subprocess.run(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT)
    print(path.read_text()[-5000:],flush=True)
    if result.returncode:raise SystemExit(result.returncode)