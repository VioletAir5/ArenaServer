from pathlib import Path
import json,subprocess,hashlib,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta');cache=root/'.cache/room-delta';green=cache/'green'
co=green/'services/lobby/src/RoomCoordinator.cpp'
assert 'reservedBytes <= authorityCodecMaxBytes' in co.read_text()
(cache/'codec-only-co.cpp').write_bytes(co.read_bytes())
h=green/'services/lobby/include/lobby/LobbyAuthority.h';s=h.read_text();anchor='''    /** @brief Admits bounded room-local work with the same''';assert s.count(anchor)==1
s=s.replace(anchor,'''    /** @brief Returns immutable per-job typed admission limits. Active
     * queue occupancy may still cause a transient Capacity rejection. */
    RoomBudget roomBudgetLimits() const noexcept;
'''+anchor);h.write_text(s)
p=green/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text();anchor='''std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitRooms(''';assert s.count(anchor)==1
s=s.replace(anchor,'''LobbyAuthority::RoomBudget
LobbyAuthority::roomBudgetLimits() const noexcept
{
    return {
        m_state->config.directoryLimits.maxCommands,
        std::min(
            m_state->config.journal.maxRecordBytes,
            m_state->config.journal.maxPendingBytes
        )};
}
'''+anchor);p.write_text(s)
s=co.read_text();s=s.replace('''        std::size_t roomBytes = 0;
        while''','''        const auto limits = authority.roomBudgetLimits();
        std::size_t roomCommands = 0, roomBytes = 0;
        while''')
s=s.replace('''               (!roomOnly || actions.front()->roomBudget.bytes <=
                                 authorityCodecMaxBytes - roomBytes
               ) &&''','''               (!roomOnly ||
                (actions.front()->roomBudget.commands <=
                     limits.commands - roomCommands &&
                 actions.front()->roomBudget.bytes <=
                     limits.bytes - roomBytes)) &&''')
s=s.replace('''            if (roomOnly)
                roomBytes += item->roomBudget.bytes;''','''            if (roomOnly)
            {
                roomCommands += item->roomBudget.commands;
                roomBytes += item->roomBudget.bytes;
            }''')
s=s.replace('''                {cost, roomBytes},''','''                {roomCommands, roomBytes},''')
s=s.replace('''        if (localApply && reservedBytes <= authorityCodecMaxBytes)''','''        const auto limits = authority.roomBudgetLimits();
        if (localApply && limits.commands >= 1 &&
            reservedBytes <= limits.bytes)''')
assert 'authorityCodecMaxBytes - roomBytes' not in s and 'reservedBytes <= authorityCodecMaxBytes' not in s
co.write_text(s)
p=green/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text();s=s.replace('''    explicit Stack(std::size_t maxRooms = 32)
''','''    explicit Stack(
        std::size_t maxRooms = 32,
        std::size_t maxRecordBytes = authorityCodecMaxBytes
    )
''');s=s.replace('''        config.journal.directory = directory / "lobby";
''','''        config.journal.directory = directory / "lobby";
        config.journal.maxRecordBytes = maxRecordBytes;
''')
a=s.index('''TEST(
    RoomCoordinator,
    RetainedReceiptReservationFallsBackWithoutStarvingCanonicalApply
)''');b=s.index('''TEST(
    RoomCoordinator, StableOwnerUsesOneActivationAcrossCanonicalTicks
)''',a)
block=s[a:b]
start=block.index('{');body=block[start:]
body=body.replace('''    Stack s;''','''    Stack s(32, journalBytes);''',1)
body=body.replace('''    // The canonical record fits the unchanged 4 MiB journal limit;
''','''    // The canonical record fits the configured journal limit;
''')
body=body.replace('''    constexpr std::size_t responseBytes = 32640;
''','')
body=body.replace('''group != 2''','''group != groups''')
body=body.replace('''ASSERT_GT(retainedLowerBound, authorityCodecMaxBytes);''','''ASSERT_GT(retainedLowerBound, journalBytes);''')
helper='''void exerciseRetainedReceiptReservation(
    std::size_t journalBytes,
    unsigned groups,
    std::size_t responseBytes
)
'''+body
# Test helpers require no test-only production hook. Both use unchanged
# public Authority/Coordinator APIs and real canonical WAL completion.
tests='''TEST(
    RoomCoordinator,
    RetainedReceiptReservationFallsBackWithoutStarvingCanonicalApply
)
{
    exerciseRetainedReceiptReservation(authorityCodecMaxBytes, 2, 32640);
}
TEST(
    RoomCoordinator,
    ConfiguredRecordBudgetFallsBackWithoutStarvingCanonicalApply
)
{
    exerciseRetainedReceiptReservation(32 * 1024, 1, 350);
}

'''
s=s[:a]+helper+tests+s[b:];p.write_text(s)
manifest=json.loads((cache/'green-manifest.json').read_text());patch=[]
for relative,item in manifest['files'].items():
    candidate=green/relative;formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/relative)],input=candidate.read_bytes(),capture_output=True,check=True)
    candidate.write_bytes(formatted.stdout);item['green_sha256']=hashlib.sha256(candidate.read_bytes()).hexdigest()
    patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(keepends=True),candidate.read_text().splitlines(keepends=True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'green-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');(cache/'green.patch').write_text(''.join(patch))
r=json.loads((cache/'green-review.json').read_text());r['expected_registered_counts']['RoomCoordinator']=22;r['semantic_changes'].append('immutable Authority roomBudgetLimits contract exposes actual configured command/min(record,pendingBytes) cap; Co fallback and typed batching obey actual limits, generic full rules unchanged');r['new_tests'].append('32KiB configured journal + 64x350B applied responses, genuine record fits but reservation exceeds configured cap; real two-room ACK');(cache/'green-review.json').write_text(json.dumps(r,indent=2)+'\n')
print(json.dumps({'stage':'cache effective-limits candidate prepared; actual source not changed','hashes':{p:v['green_sha256'] for p,v in manifest['files'].items() if p in ['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']}},indent=2))