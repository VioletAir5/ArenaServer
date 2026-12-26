from pathlib import Path
p=Path('tests/lobby/ReplayArchiveTest.cpp')
s=p.read_text().replace('++wrong.actor.players.front().lastDx;', '++wrong.actor.players.front().x;')
p.write_text(s)
p=Path('services/lobby/src/ReplayArchive.cpp')
s=p.read_text()
a='''ReadResult readArchives(const AtomicJournal::Snapshot& snapshot,
                        service::room::ReplayFileLimits limits,
                        std::size_t maxRecords, bool physics)'''
b='''// The structural instantiation cannot invoke a room kernel.
template<bool Physics>
ReadResult readArchives(const AtomicJournal::Snapshot& snapshot,
                        service::room::ReplayFileLimits limits,
                        std::size_t maxRecords)'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('(physics && archive.finalSnapshot !=', '(Physics && archive.finalSnapshot !=')
s=s.replace('if (physics)', 'if constexpr (Physics)')
s=s.replace('readArchives(snapshot, limits, maxRecords, false)', 'readArchives<false>(snapshot, limits, maxRecords)')
s=s.replace('readArchives(snapshot, limits, maxRecords, true)', 'readArchives<true>(snapshot, limits, maxRecords)')
assert 'physics' not in s
p.write_text(s)