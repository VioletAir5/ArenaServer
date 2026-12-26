from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'build/tests/storage/day31-asset-clock-red.json'
if p.exists():(root/'build/tests/storage/day31-asset-clock-invalid-injector-probe.json').write_bytes(p.read_bytes())
p=root/'.cache/day31-remaining-clock-repro.py'
s=p.read_text()
s=s.replace("old=(root/'.cache/day31-pg-clock-step.c').read_text()", "old=(root/'.cache/day31-pg-clock-step.c').read_text().replace('#include <stdlib.h>', '#include <stdlib.h>\\n#include <string.h>').replace('static const char* step_file;', 'static char step_file[4096];').replace('step_file=getenv(\"ARENA_PRIVATE_CLOCK_STEP_FILE\");', 'const char* path=getenv(\"ARENA_PRIVATE_CLOCK_STEP_FILE\"); if(path)strncpy(step_file,path,sizeof(step_file)-1);').replace('return step_file &&', 'return step_file[0] &&')\n    backward=root/'.cache/day31-clock-step-back-v2.c';backward.write_text(old)\n    subprocess.run(['/usr/bin/gcc-15','-shared','-fPIC','-std=gnu11',str(backward),'-o',str(root/'.cache/day31-clock-step-back-v2.so')],check=True)")
s=s.replace('.cache/day31-pg-clock-forward.c','.cache/day31-clock-step-forward-v2.c').replace('.cache/day31-pg-clock-forward.so','.cache/day31-clock-step-forward-v2.so').replace("else '.cache/day31-pg-clock-step.so'", "else '.cache/day31-clock-step-back-v2.so'")
p.write_text(s)