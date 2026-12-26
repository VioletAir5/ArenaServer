from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();start=s.index('TEST(\n    RoomCoordinator,\n    FrozenHintReplyCannotResolveNewCommittedRetirementIntent\n)');end=s.index('TEST(\n',start+5);part=s[start:end]
needle='''    s.reload();
    source.holdNextHint = true;'''
replace='''    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        },
        300ms
    ));
    source.holdNextHint = true;'''
assert part.count(needle)==1;part=part.replace(needle,replace);p.write_text(s[:start]+part+s[end:])