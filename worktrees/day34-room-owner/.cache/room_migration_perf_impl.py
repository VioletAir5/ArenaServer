from pathlib import Path
p=Path('services/lobby/include/lobby/RoomDirectory.h');s=p.read_text();needle='    std::shared_ptr<const AtomicJournal::Snapshot> m_durable;';assert needle in s;s=s.replace(needle,'    /// Exact persisted replay-key count, including retired room history.\n    std::size_t m_replayRecords{0};\n'+needle);p.write_text(s)
p=Path('services/lobby/src/RoomMigration.cpp');s=p.read_text();start=s.index('RoomMigration::load(');pos=s.index('        return out;',start);s=s[:pos]+'        out->m_replayRecords = replayRecords;\n'+s[pos:]
a=s.index('        std::size_t replayRecords = 0;',s.index('RoomMigration::plan('));b=s.index('        for (const auto& [key, value] : writes)',a);s=s[:a]+'''        auto replayRecords = base.m_replayRecords;
        if(replayRecords>itemLimit)
            return std::unexpected(Error::Capacity);
'''+s[b:]
a=s.index('                if (value && !existed)',s.index('RoomMigration::plan('));b=s.index('        std::size_t total = 0;',a)
s=s[:a]+'''                if (value && !existed)
                {
                    if(replayRecords==itemLimit)
                        return std::unexpected(Error::Capacity);
                    ++replayRecords;
                }
                else if (!value && existed)
                {
                    if(!replayRecords)
                        return std::unexpected(Error::Invalid);
                    --replayRecords;
                }
            }
        next->m_replayRecords=replayRecords;
'''+s[b:]
a=s.index('    const auto mutationFor =',s.index('RoomMigration::publish('));b=s.index('    // The directory, map nodes',a)
s=s[:a]+'''    // Journal proves this exact durable transition, including the unchanged
    // owned namespace. Verification scales with the admitted batch, not history.
    if(!candidate.m_planned->m_durable || !durable->verifiesNamespaceTransition(
        *candidate.m_planned->m_durable,prefix,candidate.m_mutations))
        return std::unexpected(Error::NotDurable);
'''+s[b:];p.write_text(s)