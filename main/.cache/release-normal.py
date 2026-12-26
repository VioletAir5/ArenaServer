from pathlib import Path
import json, subprocess
root=Path('/home/wzt/ArenaServer')
p=root/'CMakePresets.json'
p.write_text(json.dumps(json.loads(p.read_text()),indent=4)+'\n')
subprocess.run(['cmake','--preset','gcc15-release','-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST='+str(root/'build/_deps/googletest-src')],cwd=root,check=True)
subprocess.run(['cmake','--build','--preset','gcc15-release'],cwd=root,check=True)