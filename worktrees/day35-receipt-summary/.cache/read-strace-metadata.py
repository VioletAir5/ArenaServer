from pathlib import Path
import gzip,re,hashlib
status=Path('/var/lib/dpkg/status').read_text();entries=[x for x in status.split('\n\n') if x.startswith('Package: strace\n')]
print('PACKAGE_METADATA',entries[0] if entries else 'NOT INSTALLED IN DPKG')
p=Path('/usr/bin/strace');print('BINARY',str(p),'exists',p.exists(),'resolved',str(p.resolve()))
if p.is_file():print('BINARY_SHA',hashlib.sha256(p.read_bytes()).hexdigest())
p=Path('/usr/share/man/man1/strace.1.gz');print('MAN',p,p.exists())
if p.is_file():
 text=gzip.open(p,'rt').read();lines=text.splitlines()
 for term in ['\\-ff','\\-yy','\\-T','--absolute-timestamps','--relative-timestamps','fdatasync','trace=']:
  hits=[i for i,s in enumerate(lines) if term in s]
  print('TERM',term,'HITS',len(hits))
  for i in hits[:2]:print('\n'.join(lines[max(0,i-2):i+14]))
print('NO_STRACE_PROCESS_OR_TRACE_TARGET_STARTED')