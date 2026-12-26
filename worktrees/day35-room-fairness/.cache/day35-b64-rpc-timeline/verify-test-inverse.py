#!/usr/bin/env python3
"""Verify the diagnostic Test copy preserves the frozen business source."""
from pathlib import Path
import hashlib,re,json
r=Path(__file__).resolve().parent
s=(r/'RoomCoordinatorTest.cpp').read_text()
s=re.sub(r'// \[DEBUG-D35-B64\] BEGIN\n.*?// \[DEBUG-D35-B64\] END\n','',s,flags=re.S)
s=s.replace('                [self](auto error, auto) { \nself->close(); }\n','                [self](auto, auto) { self->close(); }\n')
b=(r/'RoomCoordinatorTest.original-9131.cpp').read_text()
assert s==b
assert hashlib.sha256(b.encode()).hexdigest()=='9131b2610414a5319cadca18deb663c73e59ce8e68c91900e9551b979cca72cf'
print(json.dumps({'inverse_exact':True,'base_sha256':hashlib.sha256(b.encode()).hexdigest()}))
