from pathlib import Path
import subprocess,json
root=Path.cwd();out=sorted((root/'.cache/day34-real').glob('lobby-profile-*'))[-1]
for data in sorted(out.glob('*.data')):
 cmd=['perf','report','--stdio','--no-children','-g','none','--sort','symbol','--percent-limit','1','-i',str(data)]
 r=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
 text=subprocess.run(['c++filt','-n'],input=r.stdout,capture_output=True,text=True,timeout=10).stdout
 dest=data.with_suffix('.brief.txt');dest.write_text(text+r.stderr)
 print(data.name, 'exit',r.returncode)
 lines=[line for line in text.splitlines() if line.strip() and not line.startswith('#')]
 print('\n'.join(line[:500] for line in lines[:18]))