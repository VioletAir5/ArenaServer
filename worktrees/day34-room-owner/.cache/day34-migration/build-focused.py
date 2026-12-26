import subprocess, pathlib, sys
root=pathlib.Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
logs=root/'.cache/day34-migration'
steps=[('configure',['cmake','-S','.','-B','build','-DCMAKE_CXX_COMPILER=/usr/bin/g++-15','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/home/wzt/ArenaServer/build/_deps/googletest-src','-DCMAKE_BUILD_TYPE=Debug','-DARENA_ENABLE_POSTGRES_TESTS=OFF','-DARENA_ENABLE_REDIS_TESTS=OFF']),('build',['cmake','--build','build','--target','arena_room_migration_tests','arena_lobby_state_tests','arena_room_aggregate_tests','arena_room_service_recovery_tests','arena_lobby_codec_tests','arena_lobby_authority_tests','arena_lobby_service_tests','-j4'])]
for name,args in steps:
    print('START',name,flush=True)
    with (logs/(name+'.log')).open('w') as log:
        p=subprocess.run(args,cwd=root,stdout=log,stderr=subprocess.STDOUT)
    print('EXIT',name,p.returncode,flush=True)
    if p.returncode:
        print((logs/(name+'.log')).read_text()[-16000:],flush=True)
        sys.exit(p.returncode)