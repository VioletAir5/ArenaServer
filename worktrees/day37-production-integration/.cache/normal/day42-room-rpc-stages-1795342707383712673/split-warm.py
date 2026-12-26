import subprocess
import hashlib
import shlex
import sys
from pathlib import Path

out, build = map(Path, sys.argv[1:])
tracked=Path('tests/lobby/HotOfferServiceTest.cpp').resolve()
text=tracked.read_text()
def replace_once(old,new):
    global text
    assert text.count(old)==1,old
    text=text.replace(old,new)
replace_once('#include <boost/asio/io_context.hpp>', '#include <boost/asio/io_context.hpp>\n#include <boost/asio/thread_pool.hpp>')
replace_once('    boost::asio::io_context io;\n', '''    boost::asio::io_context io = []
    {
        (void)google::protobuf::UnknownFieldSet::default_instance();
        return boost::asio::io_context{};
    }();
    std::array<boost::asio::thread_pool, 2> workerIo{
        boost::asio::thread_pool{1}, boost::asio::thread_pool{1}};
    boost::asio::thread_pool coordinatorIo{1};
    const bool splitCoordinator = std::getenv("ARENA_PROBE_SPLIT_COORDINATOR") != nullptr;
''')
replace_once('                io.get_executor(),\n                worker',
             '                workerIo[index].get_executor(),\n                worker')
replace_once('            config\n        );', '''            config,
            splitCoordinator ? boost::asio::any_io_executor(coordinatorIo.get_executor())
                             : boost::asio::any_io_executor{}
        );''')
replace_once('        auth->stop();\n', '''        for (auto& loop : workerIo)
            loop.join();
        coordinatorIo.join();
        auth->stop();
''')
source=out/'split-warm.cpp'
source.write_text(text)
(out/'split-warm-source.sha256').write_text(hashlib.sha256(source.read_bytes()).hexdigest()+'\n')
stem='arena_hot_offer_service_tests'
lines=subprocess.check_output(['ninja','-t','commands',stem],text=True,cwd=build).splitlines()
compile_args=shlex.split(next(line for line in lines if ' -c '+str(tracked) in line))
orig_obj=compile_args[compile_args.index('-o')+1]
obj=out/'split-warm.o'
compile_args.insert(1,'-I'+str(tracked.parent))
compile_args[compile_args.index(str(tracked))]=str(source)
for flag,dest in (('-o',obj),('-MT',obj),('-MF',obj.with_suffix('.d'))):
    compile_args[compile_args.index(flag)+1]=str(dest)
link=shlex.split(next(line for line in lines if ' -o tests/lobby/'+stem+' ' in line))[2:]
link=link[:link.index('&&')]
link[link.index(orig_obj)] = str(obj)
link[link.index('-o')+1] = str(out/'split-warm-tests')
lib='services/lobby/libarena_lobby_room_coordinator.a'
lib_index=link.index(lib)
archive=out/'phases'/'libarena_lobby_room_coordinator.a'
assert archive.is_file()
link[lib_index]=str(archive)
with (out/'split-warm-build.log').open('w') as log:
    for cmd in (compile_args,link):
        subprocess.run(cmd,cwd=build,check=True,stdout=log,stderr=subprocess.STDOUT)
print(out/'split-warm-tests',flush=True)
