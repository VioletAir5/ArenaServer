from pathlib import Path
import json
n=Path(".cache/normal")
script=(n/"day38-tick-stage-build.py").read_text()
edits=[
 ('day38-tick-stage-view','day38-wal-stage-view'),
 ('        Clock::time_point probeBuild{}, probeSubmit{}, probeAck{};','        Clock::time_point probeBuild{}, probeSubmit{}, probeAck{};\n        std::uint64_t probeRevision{0};'),
 ('apply_submit={} durable_ack={}",','apply_submit={} durable_ack={} cut_rev={} apply_rev={}",'),
 ('nanos(batch.probeSubmit), nanos(acknowledged));','nanos(batch.probeSubmit), nanos(acknowledged), old.probeRevision, batch.snapshot->revision);'),
 ('            cell.pending->probeAck = acknowledged;','            cell.pending->probeAck = acknowledged;\n            cell.pending->probeRevision = batch.snapshot->revision;'),
 ('compile_line=next(line', '''journal=root/"shared/src/persistence/AtomicJournal.cpp"
journal_probe=view/"AtomicJournal.cpp"
journal_text=journal.read_text()
pos=journal_text.index("    Result process(Job& job)")
end=journal_text.index("    void deliver(Job job",pos)
writer=journal_text[pos:end]
writer=writer.replace('    Result process(Job& job)\\n    {','    Result process(Job& job)\\n    {\\n        const auto probeStart = TimingClock::now();')
writer=writer.replace('        if (!writeAll(journal.get(), bytes, offset))','        const auto probeWrite = TimingClock::now();\\n        if (!writeAll(journal.get(), bytes, offset))')
writer=writer.replace('        if (!syncFile(journal.get()))','        const auto probeSync = TimingClock::now();\\n        if (!syncFile(journal.get()))')
needle='        published.store(std::move(next), std::memory_order_release);'
assert writer.count(needle)==1
writer=writer.replace(needle,r\\'''        const auto probeDone = TimingClock::now();
        const auto ns = [](auto at) { return static_cast<long long>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(at.time_since_epoch()).count()); };
        std::fprintf(stderr, "event=day38_wal_stage revision=%llu start=%lld write=%lld sync=%lld done=%lld\\\\n",
            static_cast<unsigned long long>(next->revision), ns(probeStart), ns(probeWrite),
            ns(probeSync), ns(probeDone));
\\'''+needle)
assert journal_text.count("#include <cstddef>")==1
journal_text=(journal_text[:pos]+writer+journal_text[end:]).replace("#include <cstddef>","#include <cstddef>\\n#include <cstdio>")
journal_probe.write_text(journal_text)
journal_command=next(line for line in commands if line.endswith(" -c "+str(journal)))
journal_args=shlex.split(journal_command)
journal_object=view/"AtomicJournal.o"
for argument,output in (("-o",journal_object),("-MF",view/"AtomicJournal.o.d"),("-MT",journal_object)):
    journal_args[journal_args.index(argument)+1]=str(output)
journal_args[journal_args.index("-c")+1]=str(journal_probe)
journal_args[1:1]=["-iquote",str(journal.parent)]
subprocess.run(journal_args,cwd=release,check=True)
compile_line=next(line'''.replace("\\'''","'''")),
 ('link_args[1:1]=[str(object_path)]','link_args[1:1]=[str(object_path),str(journal_object)]'),
 ('    "alternate_lobby_sha256":sha(lobby),','    "instrumented_journal_sha256":sha(journal_probe),\n    "alternate_lobby_sha256":sha(lobby),')
]
for old,new in edits:
 assert script.count(old)==1,(old,script.count(old))
 script=script.replace(old,new)
(n/"day38-wal-stage-compile.py").write_text(script)
