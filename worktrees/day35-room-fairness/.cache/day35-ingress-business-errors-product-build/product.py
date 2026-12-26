#!/usr/bin/env python3
# Exact ArenaLobby build only; no business executable invocation.
import argparse,collections,datetime,hashlib,json,os,re,shlex,signal,subprocess,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def git(r,*a):return subprocess.check_output(["git",*a],cwd=r,text=True).strip()
def tracked(r):
    ns=subprocess.check_output(["git","ls-files","-z"],cwd=r).decode().split("\0")
    return {n:sha(r/n) for n in ns if n and (r/n).is_file()}
def resource():return {"fd":len(list(Path("/proc/self/fd").iterdir())),"threads":len(list(Path("/proc/self/task").iterdir()))}
def proc(pid):
    try:
        s=Path(f"/proc/{pid}/stat").read_text();v=s[s.rfind(")")+2:].split()
        return {"pid":pid,"ppid":int(v[1]),"group":int(v[2]),"start":int(v[19])}
    except (OSError,ValueError,IndexError):return None
def members(group):
    return [v for p in Path("/proc").iterdir() if p.name.isdigit() and (v:=proc(int(p.name))) and v["group"]==group]
def alive(pid,start):
    v=proc(pid);return bool(v and v["start"]==start)
def state(p):
    if not p.is_file():return None
    s=p.stat();return {"sha256":sha(p),"bytes":s.st_size,"mtime_ns":s.st_mtime_ns,"inode":s.st_ino}
def resolve(p,wd):
    p=Path(p);return (p if p.is_absolute() else wd/p).resolve()
def recipe(p):return shlex.split(p.read_text()),p.parent.parent.parent
def ar(p):
    raw=p.read_bytes();assert raw[:8]==b"!<arch>\n","unsupported/thin ar"
    pos=8;table=b"";out=[]
    while pos<len(raw):
        h=raw[pos:pos+60];assert len(h)==60 and h[58:60]==bytes([96,10]),"invalid ar header"
        n=int(h[48:58].decode().strip());name=h[:16].decode().strip();body=raw[pos+60:pos+60+n]
        assert len(body)==n;pos+=60+n+n%2
        if name=="//":table=body;continue
        if name in ("/","/SYM64/"):continue
        if name.startswith("#1/"):
            k=int(name[3:]);name=body[:k].decode().rstrip("\0");body=body[k:]
        elif name.startswith("/") and name[1:].isdigit():
            k=int(name[1:]);end=table.find(b"/\n",k);assert end>=0;name=table[k:end].decode()
        else:name=name.rstrip("/")
        out.append({"name":name,"sha256":hashlib.sha256(body).hexdigest(),"bytes":len(body)})
    assert pos==len(raw);return out
def db(build):
    result={}
    for entry in json.loads((build/"compile_commands.json").read_text()):
        a=entry.get("arguments") or shlex.split(entry["command"])
        if "-o" in a:
            obj=str(resolve(a[a.index("-o")+1],Path(entry["directory"])))
            result[obj]={**entry,"argv":a}
    return result
def deps(obj,commands):
    p=Path(obj+".d");assert p.is_file(),"missing "+str(p)
    _,sep,body=p.read_text().replace("\\\n"," ").partition(":");assert sep
    wd=Path(commands[obj]["directory"])
    return [str(resolve(v,wd)) for v in shlex.split(body)]
def products(build):
    result={}
    for p in build.rglob("link.txt"):
        a,wd=recipe(p)
        if "-o" in a:
            q=resolve(a[a.index("-o")+1],wd)
            if q.name.startswith("Arena"):result[q.name]={"path":str(q),"file":state(q)}
    return result
def closure(build):
    links={}
    for p in build.rglob("link.txt"):
        first=p.read_text().splitlines()
        if not first:continue
        a=shlex.split(first[0]);wd=p.parent.parent.parent
        if "-o" in a:
            continue # Executable dependencies are not archive creation recipes.
        ars=[resolve(v,wd) for v in a if v.endswith(".a")]
        if ars:links[str(ars[0])]=[resolve(v,wd) for v in a if v.endswith(".o")]
    link=build/"services/lobby/CMakeFiles/ArenaLobby.dir/link.txt";a,wd=recipe(link)
    objects=[resolve(v,wd) for v in a if v.endswith(".o")];archives=[]
    for value in a:
        if not value.endswith(".a"):continue
        p=resolve(value,wd);assert p.is_file(),"missing archive "+str(p)
        ms=ar(p);obs=links[str(p)]
        assert collections.Counter(o.name for o in obs)==collections.Counter(m["name"] for m in ms)
        for obj in obs:
            assert obj.is_file()
            assert sha(obj)==next(m["sha256"] for m in ms if m["name"]==obj.name),"stale archive payload "+str(obj)
        archives.append({"path":str(p),"sha256":sha(p),"members":ms,"objects":list(map(str,obs))})
        objects+=obs
    dsos={str(resolve(v,wd)):sha(resolve(v,wd)) for v in a if v.startswith("/") and ".so" in Path(v).name}
    return {"link":str(link),"link_sha256":sha(link),"argv":a,"archives":archives,
            "objects":sorted(set(map(str,objects))),"dsos":dsos}
def terminate_owned(owned,group,sig):
    # Only same-birth processes observed in this build's new group.
    sent=[]
    for pid,start in sorted(owned.items(),reverse=True):
        v=proc(pid)
        if v and v["start"]==start and v["group"]==group:
            try:os.kill(pid,sig);sent.append({"pid":pid,"start":start,"signal":sig})
            except ProcessLookupError:pass
    return sent
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--source-commit",required=True);ap.add_argument("--run",action="store_true");ap.add_argument("--bind",action="store_true")
    args=ap.parse_args();plan=json.loads((HERE/"plan.json").read_text());r=Path(plan["root"]);b=Path(plan["build"])
    assert not (args.bind and args.run), "Binding never builds"
    if args.bind:
        assert plan["source_commit"] is None, "Already bound; do not rewrite frozen plan"
        assert git(r,"rev-parse","HEAD")==args.source_commit and not git(r,"status","--porcelain","--untracked-files=no")
        assert set(git(r,"diff","--name-only",plan["baseline_commit"],args.source_commit).splitlines())==set(plan["candidate_pins"])
        for name,expected in plan["candidate_pins"].items():assert sha(r/name)==expected,name
        plan.update(source_commit=args.source_commit,tracked_pins=tracked(r),status="FROZEN_PREPARED_NOT_RUN",script_sha256=sha(Path(__file__)))
        (HERE/"plan.json").write_text(json.dumps(plan,indent=2)+"\n")
        print(json.dumps({"status":"BOUND_NOT_RUN","plan_sha256":sha(HERE/"plan.json"),"source_commit":args.source_commit}));return 0
    assert plan["source_commit"] and args.source_commit==plan["source_commit"],"actual tested commit binding required"
    assert sha(Path(__file__))==plan["script_sha256"],"frozen builder changed"
    if not args.run:print(json.dumps({"status":"PREPARED_NOT_RUN","argv":plan["argv"]}));return 0
    assert git(r,"rev-parse","HEAD")==args.source_commit and not git(r,"status","--porcelain","--untracked-files=no")
    src=tracked(r);assert src==plan["tracked_pins"],"tracked pins changed"
    bp=Path(plan["baseline_evidence"]);assert sha(bp)==plan["baseline_sha256"]
    prior=json.loads(bp.read_text());assert prior["status"]=="BUILT_NOT_RUN" and prior["source_commit"]==plan["baseline_commit"]
    for name,v in prior["products_after"].items():
        if v["file"]:assert sha(Path(v["path"]))==v["file"]["sha256"],"baseline product changed: "+name
    assert "CMAKE_BUILD_TYPE:STRING=Release" in (b/"CMakeCache.txt").read_text()
    before=closure(b);commands=db(b);header=str(r/"services/lobby/include/lobby/LobbyAuthority.h")
    beforeobjects={p:state(Path(p)) for p in before["objects"]}
    beforeusers=[p for p in before["objects"] if header in deps(p,commands)]
    changed={str((r/p).resolve()) for p in plan["changed_linked_inputs"]}
    beforedeps={p:{v:sha(Path(v)) for v in deps(p,commands)} for p in before["objects"]}
    required=[p for p in before["objects"] if changed.intersection(beforedeps[p])]
    assert {str(Path(commands[p]["file"]).resolve()) for p in required}=={str(r/p) for p in plan["expected_required_sources"]},"changed-input dependency intersection differs"

    out=HERE/("build-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"));out.mkdir()
    parents=resource();prods=products(b)
    e={"status":"STARTING","source_commit":args.source_commit,"argv":plan["argv"],"plan_sha256":sha(HERE/"plan.json"),
       "script_sha256":sha(Path(__file__)),"sources_before":src,"before_closure":before,"objects_before":beforeobjects,
       "header_users_before":beforeusers,"required_fresh_objects":required,"changed_linked_inputs":sorted(changed),
       "dependencies_before":beforedeps,"products_before":prods,"resources_before":parents,"baseline":str(bp),
       "business_run":False,"forced":False,"signals":[]}
    process=None;owned={};start=time.monotonic();code=None
    try:
        with (out/"build.log").open("wb") as log:
            process=subprocess.Popen(plan["argv"],cwd=r,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            identity=proc(process.pid);assert identity and identity["group"]==process.pid
            owned[process.pid]=identity["start"];e["root_identity"]=identity
            (out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n");heartbeat=start
            while process.poll() is None:
                for v in members(process.pid):
                    assert owned.setdefault(v["pid"],v["start"])==v["start"],"birth token changed"
                now=time.monotonic()
                if now-start>900:raise TimeoutError("build-only guard900s")
                if now-heartbeat>=20:
                    print(json.dumps({"status":"BUILDING","out":str(out),"seconds":round(now-start)}),flush=True);heartbeat=now
                time.sleep(.1)
            code=process.wait();e["exit"]=code
        assert not members(process.pid),"build group remains";assert code==0,"build failed"
        after=closure(b);commands=db(b);afterobjects={p:state(Path(p)) for p in after["objects"]}
        users=[p for p in after["objects"] if header in deps(p,commands)];fresh=[];reused=[]
        assert set(after["objects"])==set(before["objects"]),"unexpected linked object membership change"
        afterdeps={p:{v:sha(Path(v)) for v in deps(p,commands)} for p in after["objects"]}
        for obj in after["objects"]:
            old=beforeobjects.get(obj);new=afterobjects[obj];entry=commands[obj]
            rebuilt=old is None or old["mtime_ns"]!=new["mtime_ns"]
            if obj in required:assert rebuilt,"changed dependency user not rebuilt: "+obj
            if rebuilt:
                assert "-O3" in entry["argv"] and "-DNDEBUG" in entry["argv"]
                assert not any("-fsanitize" in flag for flag in entry["argv"])
                fresh.append({"object":obj,"source":entry["file"],"required_by_changed_input":obj in required,
                    "changed_dependencies":sorted(changed.intersection(afterdeps[obj])),"state":new,"compile":entry,"dep_sha256":sha(Path(obj+".d"))})
            else:
                assert old==new and beforedeps[obj]==afterdeps[obj],"reused object or its dependencies changed: "+obj
                reused.append({"object":obj,"source":entry["file"],"state":new,"all_dependency_bytes_unchanged":True})
        ah=next(v for v in after["archives"] if Path(v["path"]).name=="libarena_lobby_authority.a")
        assert collections.Counter(v["name"] for v in ah["members"])==collections.Counter(plan["expected_ah_members"])
        nowproducts=products(b)
        for name,v in prods.items():
            if name!="ArenaLobby":assert nowproducts.get(name)==v,"other product touched "+name
        assert nowproducts["ArenaLobby"]["file"]
        e.update({"status":"BUILT_NOT_RUN","after_closure":after,"objects_after":afterobjects,"header_users_after":users,
          "actual_fresh_linked_objects":fresh,"actual_fresh_AH_header_users":[v for v in fresh if v["object"] in users],
          "actual_reused_linked_objects":reused,"dependencies_after":afterdeps,"actual_AH_archive":ah,"products_after":nowproducts,
          "actual_compile_output_scope":re.findall(r"Building CXX object ([^\r\n]+\.o)",(out/"build.log").read_text(errors="replace")),
          "unavailable_product_names":sorted(set(plan["expected_products"])-set(nowproducts)),
          "other_existing_products_unchanged":True,"actual_AH_header_sha256":sha(Path(header)),
          "actual_AH_CMakeLists_sha256":sha(r/"services/lobby/CMakeLists.txt"),
          "ArenaLobby_product_sha256":nowproducts["ArenaLobby"]["file"]["sha256"]})
    except BaseException as error:
        e["status"]="FAILED_PRESERVED";e["error"]=repr(error)
        if process is not None and (process.poll() is None or members(process.pid)):
            e["forced"]=True
            for v in members(process.pid):owned.setdefault(v["pid"],v["start"])
            e["signals"]+=terminate_owned(owned,process.pid,signal.SIGTERM);time.sleep(.5)
            e["signals"]+=terminate_owned(owned,process.pid,signal.SIGKILL)
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:pass
    finally:
        e["elapsed_seconds"]=time.monotonic()-start;e["owned_birth_tokens"]=owned
        e["owned_gone"]={str(p):not alive(p,t) for p,t in owned.items()}
        e["all_owned_gone"]=all(e["owned_gone"].values());e["group_remaining"]=members(process.pid) if process else []
        e["sources_after"]=tracked(r);e["source_stable"]=e["sources_after"]==src
        e["head_after"]=git(r,"rev-parse","HEAD");e["clean_after"]=not git(r,"status","--porcelain","--untracked-files=no")
        e["resources_after"]=resource();e["parent_resources_stable"]=parents==e["resources_after"]
        hard=e["source_stable"] and e["head_after"]==args.source_commit and e["clean_after"] and e["all_owned_gone"] and not e["group_remaining"] and e["parent_resources_stable"] and not e["forced"]
        e["hard_stability_flags_pass"]=bool(hard)
        if not hard:e["status"]="FAILED_PRESERVED"
        (out/"evidence.json").write_text(json.dumps(e,indent=2)+"\n")
        print(json.dumps({"status":e["status"],"out":str(out),"exit":code,"hard_stability_flags_pass":bool(hard)}),flush=True)
    return 0 if e["status"]=="BUILT_NOT_RUN" else 1
if __name__=="__main__":raise SystemExit(main())
