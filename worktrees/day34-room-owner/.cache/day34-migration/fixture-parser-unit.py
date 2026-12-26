import json
from pathlib import Path
import struct
import sys
import zlib
sys.path.insert(0,str(Path('tests/storage').resolve()))
from PersistentGatewayTest import read_journal_records
from StorageMigrationTest import Failure

def payload(pairs):
    result=struct.pack('!I',len(pairs))
    for key,value in pairs:
        key=key.encode()
        result+=struct.pack('!BII',value is not None,len(key),len(value or b''))+key+(value or b'')
    return result

def frame(revision,pairs):
    body=payload(pairs)
    header=b'KVTX'+struct.pack('!IQI',len(body),revision,zlib.crc32(body))
    return header+struct.pack('!I',zlib.crc32(header))+body

def header1():
    header=b'ARLOBBY1'+struct.pack('!I',1)
    return header+struct.pack('!I',zlib.crc32(header))

def header2(revision,count):
    header=b'ARLOBBY2'+struct.pack('!IQI',2,revision,count)
    return header+struct.pack('!I',zlib.crc32(header))

passed=[]
def check(name,data,expected=None,rejected=False):
    try:
        result=read_journal_records(data)
    except (AssertionError,ValueError,Failure):
        if not rejected: raise
    else:
        assert not rejected,(name,'unexpected acceptance')
        assert result==expected,(name,result)
    passed.append(name)

v1=header1()+frame(1,[('authority/meta',b'one')])+frame(2,[('other',b'x')])
check('v1',v1,({'authority/meta':b'one','other':b'x'},2))
v2=header2(17,2)+frame(17,[('authority/meta',b'two')])+frame(17,[('other',b'y')])
check('v2_mandatory_chunks',v2,({'authority/meta':b'two','other':b'y'},17))
check('v2_append_cas',v2+frame(18,[('authority/meta',b'three'),('other',None)]),({'authority/meta':b'three'},18))
check('v1_partial_append',v1+frame(3,[('next',b'partial')])[:-3],({'authority/meta':b'one','other':b'x'},2))
check('v2_partial_append',v2+frame(18,[('next',b'partial')])[:-3],({'authority/meta':b'two','other':b'y'},17))
check('v2_truncated_mandatory',v2[:-1],rejected=True)
check('v2_repeated_checkpoint_key',header2(17,2)+frame(17,[('same',b'a')])+frame(17,[('same',b'b')]),rejected=True)
check('v2_checkpoint_delete',header2(17,1)+frame(17,[('same',None)]),rejected=True)
check('v2_wrong_revision',v2+frame(19,[('next',b'bad')]),rejected=True)
check('v2_bad_crc',v2[:-1]+bytes([v2[-1]^1]),rejected=True)
check('v2_missing_mandatory_frame',header2(17,1),rejected=True)
check('v2_zero_chunks',header2(17,0),({},17))
print(json.dumps({'pure_journal_parser_passed':len(passed),'cases':passed}))