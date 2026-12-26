from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-receipt-summary');before=root/'.cache/receipt-summary/before'
# The untouched baseline contains legacy formatting. Preserve those bytes,
# while retaining clang-format14 output for the actual new declarations/tests.
p=root/'tests/lobby/RoomMigrationTest.cpp';s=p.read_text();marker='TEST_F(\n    RoomMigrationTest,\n    WeakRecordsShareUnchangedRoomsWithoutRetainingPayload\n)';assert s.count(marker)==1;tail=s[s.index(marker):];p.write_text((before/'tests/lobby/RoomMigrationTest.cpp').read_text().rstrip()+'\n\n'+tail)
p=root/'services/lobby/include/lobby/RoomDirectory.h';s=p.read_text();start=s.index('    /** @brief Observes immutable record ownership');end=s.index('    /** @brief Borrows committed archive metadata',start);insert=s[start:end];base=(before/'services/lobby/include/lobby/RoomDirectory.h').read_text();anchor='    const RoomRouteRecord* find(RoomIdentity) const noexcept;\n';assert base.count(anchor)==1;p.write_text(base.replace(anchor,anchor+insert))
p=root/'services/lobby/src/RoomDirectory.cpp';s=p.read_text();start=s.index('std::weak_ptr<const RoomRouteRecord>\n');end=s.index('const RoomArchiveHead*\n',start);insert=s[start:end];base=(before/'services/lobby/src/RoomDirectory.cpp').read_text();anchor='const RoomArchiveHead*\n';assert base.count(anchor)==1;p.write_text(base.replace(anchor,insert+anchor))
print(subprocess.check_output(['git','diff','--stat'],cwd=root,text=True));print(subprocess.check_output(['git','diff','--check'],cwd=root,text=True))