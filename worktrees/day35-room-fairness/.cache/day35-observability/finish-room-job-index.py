from pathlib import Path
import hashlib,json,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-running-index'
h=root/'services/lobby/src/RoomJobIndex.h'
test=root/'tests/lobby/RoomCoordinatorTest.cpp'
s=h.read_text()
s=s.replace('    RoomIdentity room;\n    std::string owner;\n    std::uint64_t epoch{0};\n    RoomJobLane lane{RoomJobLane::Control};',
'''    /// Exact durable room lifetime.
    RoomIdentity room;
    /// Qualified process UUID, not only its configured node.
    std::string owner;
    /// Canonical ownership epoch retained by this physical job.
    std::uint64_t epoch{0};
    /// Independent Data or Control admission lane.
    RoomJobLane lane{RoomJobLane::Control};''')
anchor='    using Lane = RoomJobLane;\n'
assert s.count(anchor)==1
s=s.replace(anchor,anchor+'''
    /** @brief Starts an empty index with a fixed owner-value address. */
    RoomJobIndex() = default;
    /** @brief Prevents copying or relocating borrowed map-key pointers. */
    RoomJobIndex(const RoomJobIndex&) = delete;
    RoomJobIndex& operator=(const RoomJobIndex&) = delete;
    RoomJobIndex(RoomJobIndex&&) = delete;
    RoomJobIndex& operator=(RoomJobIndex&&) = delete;
''')
s=s.replace('    std::size_t size(Lane lane) const noexcept','    /** @brief Counts exact physical jobs in one independent lane. */\n    std::size_t size(Lane lane) const noexcept')
s=s.replace('    std::size_t size() const noexcept','    /** @brief Counts all indexed physical jobs. */\n    std::size_t size() const noexcept')
s=s.replace('    bool empty() const noexcept','    /** @brief Reports whether all indexed physical jobs have returned. */\n    bool empty() const noexcept')
s=s.replace('    const Key* find(Token token) const noexcept','    /** @brief Borrows one token key until its exact owner release. */\n    const Key* find(Token token) const noexcept')
h.write_text(s)
s=test.read_text()
s=s.replace('#include <array>','#include <algorithm>\n#include <array>',1)
s=s.replace('#include <thread>','#include <thread>\n#include <type_traits>',1)
anchor='''    using Key = Index::Key;
    Index jobs;'''
assert s.count(anchor)==1
s=s.replace(anchor,'''    using Key = Index::Key;
    static_assert(!std::is_copy_constructible_v<Index>);
    static_assert(!std::is_copy_assignable_v<Index>);
    static_assert(!std::is_move_constructible_v<Index>);
    static_assert(!std::is_move_assignable_v<Index>);
    Index jobs;''')
test.write_text(s)
for p in [h,test]:
    proc=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
        '--assume-filename='+str(p)],input=p.read_text(),text=True,capture_output=True,check=True)
    p.write_text(proc.stdout)
# Original real integration test bodies remain byte-identical after the first old case.
original=(out/'original/tests/lobby/RoomCoordinatorTest.cpp').read_text()
anchor='TEST(RoomCoordinator, OrdinaryReplyRetainsTheQualifiedCutoffDomain)'
assert original[original.index(anchor):]==test.read_text()[test.read_text().index(anchor):]
manifest=json.loads((out/'source-manifest.json').read_text())
manifest['files']={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in
['services/lobby/src/RoomJobIndex.h','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp']}
manifest['original_registered_test_bodies_byte_identical']=True
manifest['noncopyable_nonmovable']=True
(out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest,indent=2))
