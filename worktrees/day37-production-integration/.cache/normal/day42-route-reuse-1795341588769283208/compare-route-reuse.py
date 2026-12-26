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
text = (out/'original.cpp').read_text() if variant == 'original' else tracked.read_text()
def replace(old, new):
    global text
    assert text.count(old) == 1, old
    text = text.replace(old, new)
replace('#include <atomic>', '#include <atomic>\n#include <cstdio>')
replace('    ~State()\n    {', '''    ~State()
    {
        std::fprintf(stderr, "[PROBE-work-view] cold=%llu incremental=%llu classify_cold=%llu classify_incremental=%llu grants=%llu\\n",
            observedFullPlans, observedIncrementalPlans, observedFullClassifications,
            observedIncrementalClassifications, observedGrants);''')
replace('        if (changed)\n        {\n            std::vector<RoomIdentity> reclassify(', '''        if (changed)
        {
            ++observedIncrementalPlans;
            std::vector<RoomIdentity> reclassify(''')
replace('                if (snapshot->roomImages.contains(room))\n                    classify(room);', '''                if (snapshot->roomImages.contains(room))
                {
                    ++observedIncrementalClassifications;
                    classify(room);
                }''')
replace('        else\n            for (const auto& [id, image] : snapshot->roomImages)\n            {\n                (void)image;\n                classify(id);\n            }', '''        else
        {
            ++observedFullPlans;
            observedFullClassifications += snapshot->roomImages.size();
            for (const auto& [id, image] : snapshot->roomImages)
            {
                (void)image;
                classify(id);
            }
        }''')
if variant == 'original':
    replace('                self->workView.reset();\n                self->installed[route.identity]',
            '                ++self->observedGrants;\n                self->workView.reset();\n                self->installed[route.identity]')
else:
    replace('                self->reclassifyGrants.push_back(route.identity);',
            '                ++self->observedGrants;\n                self->reclassifyGrants.push_back(route.identity);')
replace('    std::shared_ptr<const WorkView> workView;', '''    std::shared_ptr<const WorkView> workView;
    unsigned long long observedFullPlans{0}, observedIncrementalPlans{0},
        observedFullClassifications{0}, observedIncrementalClassifications{0}, observedGrants{0};''')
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
