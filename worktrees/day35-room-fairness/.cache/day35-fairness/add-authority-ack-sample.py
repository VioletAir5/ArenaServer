from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');out=root/'.cache/day35-fairness/authority-scheduler-proposal'
p=out/'LobbyAuthority-green.h';s=p.read_text();old='''            pendingAutoDebt{0}, maxAutoAckLagNanos{0};
''';new='''            pendingAutoDebt{0}, maxAutoAckLagNanos{0};
        /// Last automatic canonical ACK sample, in steady nanoseconds.
        std::uint64_t lastAutoAckDueNanos{0}, lastAutoAckNanos{0};
''';assert s.count(old)==1;s=s.replace(old,new);p.write_text(s)
p=out/'LobbyAuthority-green.cpp';s=p.read_text();s=s.replace('''        std::uint64_t applied = 0, maximumLag = 0;''','''        std::uint64_t applied = 0, maximumLag = 0, lastDue = 0;''')
old='''            ++applied;
            cell.pending.reset();''';new='''            lastDue = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    cell.pending->due.time_since_epoch()
                ).count()
            );
            ++applied;
            cell.pending.reset();''';assert s.count(old)==1;s=s.replace(old,new)
old='''        counts.maxAutoAckLagNanos = std::max(
            counts.maxAutoAckLagNanos,
            maximumLag
        );
        return true;'''
# Format output may inline std::max. Match by terminal marker instead.
if old not in s:
 old='''        counts.maxAutoAckLagNanos = std::max(
            counts.maxAutoAckLagNanos, maximumLag
        );
        return true;'''
assert s.count(old)==1
new=old.replace('''        return true;''','''        if (applied)
        {
            counts.lastAutoAckDueNanos = lastDue;
            counts.lastAutoAckNanos = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    acknowledged.time_since_epoch()
                ).count()
            );
        }
        return true;''');s=s.replace(old,new);p.write_text(s)
p=out/'LobbyAuthorityTest-green.cpp';s=p.read_text();marker='''    const auto last = authority->snapshot()''';idx=s.index(marker,s.index('RealSteadyDueDebt'))
s=s[:idx]+'''    EXPECT_GE(completed.lastAutoAckNanos, completed.lastAutoAckDueNanos);
    EXPECT_LE(completed.lastAutoAckNanos - completed.lastAutoAckDueNanos,
              completed.maxAutoAckLagNanos);
    RecordProperty("last_original_due_ns",
                   std::to_string(completed.lastAutoAckDueNanos));
    RecordProperty("last_actual_canonical_ack_ns",
                   std::to_string(completed.lastAutoAckNanos));
'''+s[idx:];p.write_text(s)
print('last actual due/ACK timestamp pair prepared')
