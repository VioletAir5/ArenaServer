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
text = (out / (variant+'.cpp')).read_text()
def inject(old, new, function=''):
    start = text.index(function) if function else 0
    index = text.index(old,start)
    return text[:index]+new+text[index+len(old):]
text=inject('#include <atomic>', '#include <atomic>\n#include <cstdio>')
text=inject('constexpr std::int64_t migrationBudget', r'''constexpr std::uint64_t probeRoom = (std::uint64_t{1} << 63) | 1001;
void probeHot(RoomIdentity id, const char* stage, std::uint64_t first = 0,
              std::uint64_t second = 0, std::uint64_t third = 0)
{
    if (id.room == probeRoom)
        std::fprintf(stderr, "[PROBE-cutoff] time=%lld stage=%s first=%llu second=%llu third=%llu\n",
            static_cast<long long>(std::chrono::duration_cast<std::chrono::microseconds>(
                Mono::now().time_since_epoch()).count()), stage,
            static_cast<unsigned long long>(first),
            static_cast<unsigned long long>(second),
            static_cast<unsigned long long>(third));
}
constexpr std::int64_t migrationBudget''')
text=inject('    ~State()\n    {', r'''    ~State()
    {
        std::fprintf(stderr, "[PROBE-schedule] plans=%llu visited=%llu saturated=%llu eligible=%llu no_transport=%llu busy=%llu pending=%llu restarts=%llu\n",
            hotPlans, hotVisits, hotSaturated, hotEligibility, hotNoTransport, hotBusy, hotPending, hotRestarts);''')
text=inject('    std::shared_ptr<const WorkView> workView;', '''    std::shared_ptr<const WorkView> workView;
    unsigned long long hotPlans{0}, hotVisits{0}, hotSaturated{0},
        hotEligibility{0}, hotNoTransport{0}, hotBusy{0}, hotPending{0}, hotRestarts{0};''')
text=inject('                next->items.push_back(\n                    {id,\n                     active ?',
'''                if (id.room == probeRoom) ++hotPlans;
                next->items.push_back(
                    {id,
                     active ?''')
text=inject('    void done(RoomIdentity id, bool success = false)\n    {',
'''    void done(RoomIdentity id, bool success = false)
    {
        probeHot(id, "done", success, currentJob);''')
text=inject('    void deferRpc(RoomIdentity id)\n    {',
'''    void deferRpc(RoomIdentity id)
    {
        probeHot(id, "deferred", currentJob);''')
text=inject('        if (active)\n        {',
'''        probeHot(id, "run", active, route.image.cursor, route.admittedTick);
        if (active)
        {''','/** @brief Confirms one cache grant')
text=inject('                if (!result || self->stopping.load())\n                {',
'''                probeHot(route.identity, "activateReply", result ? 0 : result.error(), self->stopping.load());
                if (!result || self->stopping.load())
                {''','void\n    run(')
text=inject('        if (count > rw::kMaxOperations)',
'''        probeHot(id, "execute", final->sequence, count, route.image.cursor);
        if (count > rw::kMaxOperations)''','    void execute(')
text=inject('                if (!result || self->stopping.load())\n                {',
'''                probeHot(record->identity, "executeReply", result ? 0 : result.error(), self->stopping.load());
                if (!result || self->stopping.load())
                {''','    void execute(')
text=inject('        auto image = rw::unpackImage(reply.image());',
'''        probeHot(id, "proposal", reply.image().cursor(), count, before.image.cursor);
        auto image = rw::unpackImage(reply.image());''','    void proposal(')
text=inject('        enqueue(std::move(action));',
'''        probeHot(id, "applyEnqueue", static_cast<bool>(action->build));
        if (id.room == probeRoom)
        {
            auto prior = std::move(action->complete);
            action->complete = [prior = std::move(prior), id](bool applied, Status status)
            {
                probeHot(id, "applyReply", applied, status);
                prior(applied, status);
            };
        }
        enqueue(std::move(action));''','    void proposal(')
text=inject('        if (!rpcAvailable(route.owner, method) ||',
'''        if (item.room.room == probeRoom)
        {
            if (!rpcAvailable(route.owner, method)) ++hotBusy;
            if (!available({item.room, route.owner, route.ownerEpoch, Lane::Data})) ++hotPending;
        }
        if (!rpcAvailable(route.owner, method) ||''','    bool dispatchData(')
text=inject('            if ((advance && !walk(priorityAfter, true)) ||\n                !walk(routeAfter, false))\n            {',
'''            if ((advance && !walk(priorityAfter, true)) ||
                !walk(routeAfter, false))
            {
                ++hotRestarts;''')
text=inject('    bool dataClientAvailable() const\n    {\n',
'''    bool dataClientAvailable() const
    {
        ++transportChecks;
''')
text=inject('    std::shared_ptr<const WorkView> workView;',
'''    mutable unsigned long long transportChecks{0};
    unsigned long long dataStarts{0};
    std::shared_ptr<const WorkView> workView;''')
text=inject('    ~State()\n    {\n',
r'''    ~State()
    {
        std::fprintf(stderr, "[PROBE-transport] checks=%llu starts=%llu\n", transportChecks, dataStarts);
''')
text=inject('        try\n        {\n            auto wire = std::make_shared<DataWireReservation>(loan);',
'''        ++dataStarts;
        try
        {
            auto wire = std::make_shared<DataWireReservation>(loan);''','    bool dispatchData(')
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
