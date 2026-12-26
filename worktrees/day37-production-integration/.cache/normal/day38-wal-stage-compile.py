from pathlib import Path
import hashlib,json,os,shlex,subprocess
root=Path.cwd()
release=root/".cache/release"
view=root/".cache/day38-wal-stage-view"
view.mkdir(mode=0o700,exist_ok=True)
for rel in ("services/auth/ArenaAuth","services/gateway/app/ArenaServer","services/room/worker/ArenaRoom","shared/generated/rpc.desc"):
    dest=view/rel
    dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():
        os.link(release/rel,dest)

def replace_exact(text, changes):
    for old,new in changes:
        assert text.count(old)==1,(old,text.count(old))
        text=text.replace(old,new)
    return text

authority=root/"services/lobby/src/LobbyAuthority.cpp"
first=root/".cache/day38-tick-stage-view/LobbyAuthority.cpp"
authority_probe=view/"LobbyAuthority.cpp"
authority_probe.write_text(replace_exact(first.read_text(),[
 ("        Clock::time_point probeBuild{}, probeSubmit{}, probeAck{};", "        Clock::time_point probeBuild{}, probeSubmit{}, probeAck{};\n        std::uint64_t probeRevision{0};"),
 ('apply_submit={} durable_ack={}",','apply_submit={} durable_ack={} cut_rev={} apply_rev={}",'),
 ('nanos(batch.probeSubmit), nanos(acknowledged));','nanos(batch.probeSubmit), nanos(acknowledged), old.probeRevision, batch.snapshot->revision);'),
 ('            cell.pending->probeAck = acknowledged;','            cell.pending->probeAck = acknowledged;\n            cell.pending->probeRevision = batch.snapshot->revision;'),
]))
journal=root/"shared/src/persistence/AtomicJournal.cpp"
journal_probe=view/"AtomicJournal.cpp"
raw=journal.read_text()
a=raw.index("    Result process(Job& job)")
b=raw.index("    void deliver(Job job",a)
writer=replace_exact(raw[a:b],[
 ('    Result process(Job& job)\n    {','    Result process(Job& job)\n    {\n        const auto probeStart = TimingClock::now();'),
 ('        if (!writeAll(journal.get(), bytes, offset))','        const auto probeWrite = TimingClock::now();\n        if (!writeAll(journal.get(), bytes, offset))'),
 ('        if (!syncFile(journal.get()))','        const auto probeSync = TimingClock::now();\n        if (!syncFile(journal.get()))'),
 ('        published.store(std::move(next), std::memory_order_release);',r'''        const auto probeDone = TimingClock::now();
        const auto ns = [](auto at) { return static_cast<long long>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(at.time_since_epoch()).count()); };
        std::fprintf(stderr, "event=day38_wal_stage revision=%llu start=%lld write=%lld sync=%lld done=%lld\n",
            static_cast<unsigned long long>(next->revision), ns(probeStart), ns(probeWrite),
            ns(probeSync), ns(probeDone));
        published.store(std::move(next), std::memory_order_release);'''),
])
journal_probe.write_text(replace_exact(raw[:a]+writer+raw[b:],[("#include <chrono>","#include <chrono>\n#include <cstdio>")]))
commands=subprocess.check_output(["ninja","-C",str(release),"-t","commands","ArenaLobby"],text=True).splitlines()
def compile_object(origin,probe):
    args=shlex.split(next(line for line in commands if line.endswith(" -c "+str(origin))))
    obj=probe.with_suffix(".o")
    for option,path in (("-o",obj),("-MF",probe.with_suffix(".o.d")),("-MT",obj),("-c",probe)):
        args[args.index(option)+1]=str(path)
    args[1:1]=["-iquote",str(origin.parent)]
    subprocess.run(args,cwd=release,check=True)
    return obj
objects=[compile_object(origin,copy) for origin,copy in ((journal,journal_probe),(authority,authority_probe))]
lobby=view/"services/lobby/ArenaLobby"
lobby.parent.mkdir(parents=True,exist_ok=True)
link=next(line for line in commands if " -o services/lobby/ArenaLobby " in line)
assert link.startswith(": && ") and link.endswith(" && :")
args=shlex.split(link[len(": && "):-len(" && :")])
args[args.index("-o")+1]=str(lobby)
args[1:1]=map(str,objects)
subprocess.run(args,cwd=release,check=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
record={"source_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        "production_source_unchanged":not bool(subprocess.check_output(["git","status","--porcelain"],text=True).strip()),
        "instrumented_authority_sha256":sha(authority_probe),"instrumented_journal_sha256":sha(journal_probe),
        "alternate_lobby_sha256":sha(lobby),"original_lobby_sha256":sha(release/"services/lobby/ArenaLobby")}
assert record["production_source_unchanged"]
(view/"build-evidence.json").write_text(json.dumps(record,indent=2)+"\n")
print(json.dumps(record))
