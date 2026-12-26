from collections import Counter
import json
from pathlib import Path
import struct
import sys
import zlib

cache=Path(sys.argv[1])
wal=cache/'v09-soak/v09-j5brv8x3/run/state/lobby/authority.wal'
prefix=b'room-directory/room/'
rooms={}
last={}
cleared={}

def number(data,p):
    value=0
    shift=0
    while True:
        byte=data[p]
        value |= (byte & 127) << shift
        p+=1
        if byte < 128:
            return value,p
        shift+=7

def facts(data):
    p=phase=count=0
    while p<len(data):
        key,p=number(data,p)
        field,wire=key >> 3, key & 7
        n,p=number(data,p)
        if wire==0:
            if field==14:
                phase=n
        elif wire==2:
            if field==11:
                count+=1
            p+=n
        else:
            raise RuntimeError((field,wire))
    assert p==len(data)
    return phase,count

with wal.open('rb') as stream:
    hdr=stream.read(16)
    if hdr.startswith(b'ARLOBBY1'):
        rev,remaining=0,0
    else:
        hdr+=stream.read(12)
        assert hdr.startswith(b'ARLOBBY2')
        rev,remaining=struct.unpack_from('>QI',hdr,12)
    assert zlib.crc32(hdr[:-4])==int.from_bytes(hdr[-4:],'big')
    while hdr:=stream.read(24):
        tag,size,current,pcrc,hcrc=struct.unpack('>4sIQII',hdr)
        data=stream.read(size)
        assert zlib.crc32(hdr[:20])==hcrc and zlib.crc32(data)==pcrc
        assert current==rev+(remaining==0)
        n,=struct.unpack_from('>I',data)
        p=4
        for _ in range(n):
            operation,width,size=struct.unpack_from('>BII',data,p)
            p+=9
            key=data[p:p+width]
            p+=width
            if key.startswith(prefix):
                part=data[p:p+size]
                if operation==0:
                    rooms.pop(key,None)
                    last.pop(key,None)
                elif operation in (1,2):
                    if operation==2:
                        old=rooms[key]
                        n,pfx,sfx=struct.unpack_from('>III',part)
                        assert len(old)==n and pfx+sfx<=n
                        part=old[:pfx]+part[12:]+(old[-sfx:] if sfx else b'')
                    before=last.get(key)
                    rooms[key]=part
                    value=facts(part)
                    if value==(2,0) and before is not None and before[0]==2 and before[1]>0:
                        cleared[key]=before[1]
                    last[key]=value
                else:
                    raise RuntimeError(operation)
            p+=size
        assert p==len(data)-(4 if tag==b'KVMS' else 0)
        rev=current
        remaining=max(0,remaining-1)
out={'logical_scope':'stopped CRC-validated source 834574f, nonzero retired receipts before final prune to zero',
     'known_rooms':len(rooms), 'retired_zero_records':sum(v==(2,0) for v in last.values()),
     'observed_expiry_batches':len(cleared), 'total_receipts_removed_in_final_expiry':sum(cleared.values()),
     'counts_before_final_prune':dict(sorted(Counter(cleared.values()).items()))}
(cache/'day57-retired-expiration-history.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps(out))
