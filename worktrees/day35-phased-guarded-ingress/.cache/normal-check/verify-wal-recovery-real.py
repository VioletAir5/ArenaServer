from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tempfile

support=Path(__file__).resolve().parent
source=support.parents[1]
build=source/".cache/native-production"
def read(p):
    return json.loads(Path(p).read_bytes())
def pin(p):
    p=Path(p)
    digest=hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024), b""):
            digest.update(block)
    return {"path":str(p), "sha256":digest.hexdigest()}

pointer=read(support/"latest-release.json")
release=read(pointer["evidence"])
assert pin(pointer["evidence"])["sha256"]==pointer["sha256"]
archive=build/"shared/libarena_shared.a"
program=support/"read-real-wal-release"
compiler=next(l.split("=",1)[1] for l in (build/"CMakeCache.txt").read_text().splitlines()
              if l.startswith("CMAKE_CXX_COMPILER:") and "=" in l)
if not Path(compiler).is_file():
    raise RuntimeError("expected release compiler")
subprocess.run([compiler,"-O2","-std=c++23","-DBOOST_ERROR_CODE_HEADER_ONLY",
                "-I"+str(source/"shared/include"),str(support/"read-real-wal-release.cpp"),
                str(archive),"/usr/lib/x86_64-linux-gnu/liblz4.so.1","-pthread","-o",str(program)],
               check=True,cwd=source)
proof=[]
for label,pointer_name in (("first","pre-wal-lz4-retry-candidate.json"),("second","public-candidate.json")):
    pointer=read(support/pointer_name)
    run=Path(pointer["run"])
    evidence=read(run/"evidence.json")
    audit_path=run/"runtime-audit-formation.json"
    audit=read(audit_path)
    assert evidence["source_commit"]==release["source_commit"]
    assert evidence["controller_reaped"] and audit["all_known_owned_births_gone"]
    layout=audit["wal_headers_only_no_business_values"]
    assert layout["KVLC_frames"]>0
    wal=Path(pointer["root"])/"state/lobby/authority.wal"
    original=pin(wal)
    with tempfile.TemporaryDirectory(prefix="lz4-real-recovery-",dir=support) as tmp:
        copy=Path(tmp)/"authority.wal"
        shutil.copyfile(wal,copy)
        copy.chmod(wal.stat().st_mode & 0o777)
        assert pin(copy)["sha256"]==original["sha256"]
        before=subprocess.check_output([program,tmp,"off"],text=True).strip()
        after=subprocess.check_output([program,tmp,"on"],text=True).strip()
        assert pin(copy)["sha256"]==original["sha256"]
    assert before==after
    rev,keys,logical_bytes,digest=map(int,before.split())
    assert rev==layout["last_revision"]
    proof.append({"attempt":label,"authority_wal":original,"audit":pin(audit_path),
                  "compressed_append_records":layout["KVLC_frames"],"state_revision":rev,"live_keys":keys,
                  "logical_key_value_bytes":logical_bytes,"decoded_state_digest":digest,
                  "writer_opt_in_off_and_on_same_state":True,"wal_bytes_preserved":True})
report=support/"day35-wal-lz4-real-recovery.json"
report.write_text(json.dumps({"release_source":release["source_commit"],"shared_archive":pin(archive),
                              "test_binary":pin(program),"runs":proof},indent=2)+chr(10))
print(pin(report),flush=True)
print(json.dumps(proof),flush=True)
