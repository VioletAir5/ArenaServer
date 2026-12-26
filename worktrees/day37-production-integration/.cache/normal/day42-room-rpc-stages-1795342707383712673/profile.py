import hashlib
import shlex
import subprocess
import sys
from pathlib import Path

out, build = map(Path, sys.argv[1:3])
variant = sys.argv[3]
stage = out/variant
stage.mkdir(exist_ok=True)
tracked = Path('services/lobby/src/RoomCoordinator.cpp').resolve()
src = stage/'RoomCoordinator.cpp'
text=tracked.read_text()
def rep(old,new):
    global text
    assert text.count(old)==1,old
    text=text.replace(old,new)
rep('#include <atomic>','#include <atomic>\n#include <cstdio>')
rep('    struct RpcDelivery\n',
'''    struct Latency
    {
        unsigned long long started{0}, replied{0}, timeout{0}, overloaded{0}, failed{0}, success{0};
        unsigned long long wireMicros{0}, ownerMicros{0}, maxWireMicros{0}, maxOwnerMicros{0};
        void received(Mono::time_point start, Mono::time_point arrival, arena::rpc::Status status)
        {
            const auto now = Mono::now();
            const auto wire = static_cast<unsigned long long>(
                std::chrono::duration_cast<std::chrono::microseconds>(arrival-start).count());
            const auto owner = static_cast<unsigned long long>(
                std::chrono::duration_cast<std::chrono::microseconds>(now-arrival).count());
            ++replied;
            timeout += status == arena::rpc::DEADLINE_EXCEEDED;
            overloaded += status == arena::rpc::OVERLOADED;
            failed += status != arena::rpc::OK;
            success += status == arena::rpc::OK;
            wireMicros += wire;
            ownerMicros += owner;
            maxWireMicros = std::max(maxWireMicros, wire);
            maxOwnerMicros = std::max(maxOwnerMicros, owner);
        }
        void print(const char* phase) const
        {
            std::fprintf(stderr, "[PROBE-rpc] phase=%s started=%llu replied=%llu success=%llu timeout=%llu overloaded=%llu failed=%llu wire_us=%llu owner_us=%llu max_wire_us=%llu max_owner_us=%llu\\n",
                phase, started, replied, success, timeout, overloaded, failed,
                wireMicros, ownerMicros, maxWireMicros, maxOwnerMicros);
        }
    };
    Latency activation, execution;
    struct RpcDelivery
''')
rep('    ~State()\n    {','''    ~State()
    {
        activation.print("activate");
        execution.print("execute");''')
rep('        /** @brief Reverse member destruction releases credits last.',
'''        Latency* probe = nullptr;
        if constexpr (std::is_same_v<Reply, pb::CacheReceipt>)
        {
            const auto* job = running.find(token);
            if (job && job->lane == Lane::Data)
                probe = &activation;
        }
        if constexpr (std::is_same_v<Reply, pb::ExecuteReply>)
            probe = &execution;
        if (probe) ++probe->started;
        /** @brief Reverse member destruction releases credits last.''')
rep('            std::optional<RoomClient::Result<Reply>> result;',
'''            std::optional<RoomClient::Result<Reply>> result;
            Mono::time_point arrival{};''')
rep('delivery->consume = [capture]() noexcept','delivery->consume = [capture, probe, started = Mono::now()]() noexcept')
rep('            --self->transports;\n            try',
'''            --self->transports;
            if (probe)
                probe->received(started, capture->arrival,
                    *capture->result ? arena::rpc::OK : capture->result->error());
            try''')
rep('            delivery->state.store(2, std::memory_order_release);',
'''            capture->arrival = Mono::now();
            delivery->state.store(2, std::memory_order_release);''')
src.write_text(text)
source_hash = hashlib.sha256(src.read_bytes()).hexdigest()
(stage/'source.sha256').write_text(source_hash+'\n')
stem = 'arena_hot_offer_service_tests'
lines = subprocess.check_output(['ninja','-t','commands',stem], text=True, cwd=build).splitlines()
compile_args = shlex.split(next(line for line in lines if ' -c ' + str(tracked) in line))
orig_obj = compile_args[compile_args.index('-o')+1]
obj = stage/'RoomCoordinator.o'
for flag, dest in (('-o',obj),('-MT',obj),('-MF',obj.with_suffix('.d'))):
    compile_args[compile_args.index(flag)+1] = str(dest)
compile_args[compile_args.index(str(tracked))] = str(src)
compile_args.insert(1,'-I'+str(tracked.parent))
lib = 'services/lobby/libarena_lobby_room_coordinator.a'
archive = stage/'libarena_lobby_room_coordinator.a'
build_archive = shlex.split(next(line for line in lines if 'rm -f '+lib+' &&' in line))
ar = build_archive[build_archive.index('/usr/bin/ar'):]
ar = ar[:ar.index('&&')]
ar[ar.index(lib)] = str(archive)
ar[ar.index(orig_obj)] = str(obj)
link = shlex.split(next(line for line in lines if ' -o tests/lobby/'+stem+' ' in line))[2:]
link = link[:link.index('&&')]
link[link.index('-o')+1] = str(stage/stem)
for i, token in enumerate(link):
    if token == lib:
        link[i] = str(archive)
assert str(archive) in link and '-fsanitize=thread' in compile_args
with (stage/'build.log').open('w') as log:
    for cmd in (compile_args,ar,link):
        subprocess.run(cmd,cwd=build,check=True,stdout=log,stderr=subprocess.STDOUT)
print(stage/stem,source_hash,flush=True)
