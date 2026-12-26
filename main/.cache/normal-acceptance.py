from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer')
commands=[['cmake','-S','.','-B','build'],['ctest','--test-dir','build','-E','Performance','--output-on-failure','-j','4']]
with (root/'build/normal-acceptance.log').open('w') as log:
    for command in commands:
        result=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT)
        log.flush()
        if result.returncode:
            print((root/'build/normal-acceptance.log').read_text()[-12000:])
            raise SystemExit(result.returncode)
print((root/'build/normal-acceptance.log').read_text()[-6000:])