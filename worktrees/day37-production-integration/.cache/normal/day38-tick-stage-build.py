from pathlib import Path
import hashlib,json,os,shlex,subprocess
root=Path.cwd()
assert not subprocess.check_output(["git","status","--porcelain"],text=True).strip()
release=root/".cache/release"
view=root/".cache/day38-tick-stage-view"
view.mkdir(mode=0o700,exist_ok=True)
for rel in ("services/auth/ArenaAuth","services/gateway/app/ArenaServer","services/room/worker/ArenaRoom","shared/generated/rpc.desc"):
    dest=view/rel
    dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():
        os.link(release/rel,dest)
    assert dest.read_bytes()==(release/rel).read_bytes()
lobby=view/"services/lobby/ArenaLobby"
lobby.parent.mkdir(parents=True,exist_ok=True)
origin=root/"services/lobby/src/LobbyAuthority.cpp"
probe=view/"LobbyAuthority.cpp"
s=origin.read_text()
changes=[
 ("""        Clock::time_point due;
    };
    struct ScheduleCell""", """        Clock::time_point due;
        Clock::time_point probeBuild{}, probeSubmit{}, probeAck{};
    };
    struct ScheduleCell"""),
 ("""        Clock::time_point timingBuildAt{}, timingSubmittedAt{};
""", """        Clock::time_point timingBuildAt{}, timingSubmittedAt{};
        Clock::time_point probeBuild{}, probeSubmit{};
"""),
 ("""            ++applied;
            if (config.onAutoAck && cell.firstDue)
""", r"""            ++applied;
            if (config.onAutoAck)
            {
                const auto& old = *cell.pending;
                spdlog::info("event=day38_tick_stage room_id={} incarnation={} ordinal={} due={} cut_build={} cut_submit={} cut_ack={} apply_build={} apply_submit={} durable_ack={}",
                    id.room, id.incarnation, old.ordinal, nanos(old.due), nanos(old.probeBuild),
                    nanos(old.probeSubmit), nanos(old.probeAck), nanos(batch.probeBuild),
                    nanos(batch.probeSubmit), nanos(acknowledged));
            }
            if (config.onAutoAck && cell.firstDue)
"""),
 ("""            cell.pending = admitted;
""", """            cell.pending = admitted;
            cell.pending->probeBuild = batch.probeBuild;
            cell.pending->probeSubmit = batch.probeSubmit;
            cell.pending->probeAck = acknowledged;
"""),
 ("""        const auto accepted = store->commit(
            batch->snapshot->revision - 1,""", """        if (config.onAutoAck)
            batch->probeSubmit = Clock::now();
        const auto accepted = store->commit(
            batch->snapshot->revision - 1,"""),
 ("""        if (config.observeTimings &&
            timingBuildAt == Clock::time_point{})
            timingBuildAt = Clock::now();""", """        if ((config.observeTimings || config.onAutoAck) &&
            timingBuildAt == Clock::time_point{})
            timingBuildAt = Clock::now();"""),
 ("""            auto batch = std::make_shared<Batch>();
            if (config.observeTimings)""", """            auto batch = std::make_shared<Batch>();
            batch->probeBuild = timingBuildAt;
            if (config.observeTimings)"""),
]
for old,new in changes:
    assert s.count(old)==1,(old,s.count(old))
    s=s.replace(old,new)
probe.write_text(s)
commands=subprocess.check_output(["ninja","-C",str(release),"-t","commands","ArenaLobby"],text=True).splitlines()
compile_line=next(line for line in commands if line.endswith(" -c "+str(origin)))
compile_args=shlex.split(compile_line)
object_path=view/"LobbyAuthority.o"
for argument,output in (("-o",object_path),("-MF",view/"LobbyAuthority.o.d"),("-MT",object_path)):
    compile_args[compile_args.index(argument)+1]=str(output)
compile_args[compile_args.index("-c")+1]=str(probe)
compile_args[1:1]=["-iquote",str(origin.parent)]
subprocess.run(compile_args,cwd=release,check=True)
link_line=next(line for line in commands if " -o services/lobby/ArenaLobby " in line)
assert link_line.startswith(": && ") and link_line.endswith(" && :")
link_args=shlex.split(link_line[len(": && "):-len(" && :")])
link_args[link_args.index("-o")+1]=str(lobby)
link_args[1:1]=[str(object_path)]
subprocess.run(link_args,cwd=release,check=True)
sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
record={
    "source_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
    "production_source_unchanged":not bool(subprocess.check_output(["git","status","--porcelain"],text=True).strip()),
    "instrumented_authority_sha256":sha(probe),
    "alternate_lobby_sha256":sha(lobby),
    "original_lobby_sha256":sha(release/"services/lobby/ArenaLobby")}
assert record["production_source_unchanged"] and record["alternate_lobby_sha256"]!=record["original_lobby_sha256"]
(view/"build-evidence.json").write_text(json.dumps(record,indent=2)+"\n")
print(json.dumps(record))
