from pathlib import Path
import subprocess,json,time,xml.etree.ElementTree as ET
r=Path.cwd();out=r/'.cache/day34-real/journal-identity-seal';out.mkdir(parents=True,exist_ok=True)
t=time.monotonic()
with (out/'build.log').open('w') as f: rc=subprocess.run(['cmake','--build','build','--target','arena_atomic_journal_tests','--parallel','2'],stdout=f,stderr=subprocess.STDOUT,timeout=240).returncode
if rc:
 print((out/'build.log').read_text()[-6000:]);raise SystemExit(rc)
with (out/'test.log').open('w') as f: rc=subprocess.run(['build/tests/shared/persistence/arena_atomic_journal_tests','--gtest_color=no','--gtest_output=xml:'+str(out/'test.xml')],stdout=f,stderr=subprocess.STDOUT,timeout=120).returncode
stats=ET.parse(out/'test.xml').getroot().attrib if (out/'test.xml').exists() else {};ok=rc==0 and int(stats.get('tests',0))==22 and int(stats.get('failures',1))==0
row=dict(passed=ok,tests=stats,seconds=time.monotonic()-t);(out/'evidence.json').write_text(json.dumps(row,indent=2)+'\n');print(json.dumps(row));print((out/'test.log').read_text()[-5000:]);raise SystemExit(0 if ok else 1)