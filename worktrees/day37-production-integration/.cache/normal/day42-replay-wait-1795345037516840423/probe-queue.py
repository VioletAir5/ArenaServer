from pathlib import Path
import shlex
import subprocess
import sys

out, build = map(Path,sys.argv[1:3])
label=sys.argv[3]
tracked=Path('tests/lobby/ReplayArchiveStoreTest.cpp').resolve()
original=tracked.read_text()
start=original.index('    if (fault.load(std::memory_order_relaxed) == 5')
end=original.index('    if (fault.load(std::memory_order_relaxed) == 6',start)
s=original[start:end]
key='        bool exactQueue = false;'
assert s.count(key)==1
s=s.replace(key,'''        std::fprintf(stderr, "[PROBE-new] bytes=%zu", bytes);
        for (int i=0;i<size;++i)
            std::fprintf(stderr, " %p", frames[i]);
        std::fprintf(stderr, "\\n");
'''+key)
source=out/(label+'.cpp')
source.write_text(original[:start]+s+original[end:])
exe=out/(label+'-probe')
obj=out/(label+'.o')
stem='arena_lobby_replay_store_tests'
lines=subprocess.check_output(['ninja','-t','commands',stem],text=True,cwd=build).splitlines()
compile_args=shlex.split(next(line for line in lines if ' -c '+str(tracked) in line))
orig_obj=compile_args[compile_args.index('-o')+1]
compile_args[compile_args.index(str(tracked))]=str(source)
for flag,dest in (('-o',obj),('-MT',obj),('-MF',obj.with_suffix('.d'))):
    compile_args[compile_args.index(flag)+1]=str(dest)
link=shlex.split(next(line for line in lines if ' -o tests/lobby/'+stem+' ' in line))[2:]
link=link[:link.index('&&')]
link[link.index(orig_obj)]=str(obj)
link[link.index('-o')+1]=str(exe)
with (out/(label+'-build.log')).open('w') as log:
    for cmd in (compile_args,link):
        subprocess.run(cmd,cwd=build,check=True,stdout=log,stderr=subprocess.STDOUT)
print(exe,flush=True)
