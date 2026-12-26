from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/RoomDirectory.cpp';s=p.read_text()
s=s.replace('#include <openssl/sha.h>','#include "room/RoomWire.h"')
a=s.index('namespace\n{\nvoid appendNumber(');b=s.index('} // namespace\n',a)+len('} // namespace\n');s=s[:a]+s[b:]
a=s.index('    // Fixed-width network-order metadata precedes the opaque payload.');b=s.index('\n}',a)
s=s[:a]+'''    const auto proof = service::room::wire::imageFingerprint(
        {id.room, id.incarnation, image.tick, image.checksum, image.cursor, image.logicalTick},
        image.checkpoint);
    if (!proof) throw std::runtime_error("room image fingerprint unavailable");
    return *proof;'''+s[b:];p.write_text(s)
p=root/'services/lobby/include/lobby/RoomDirectory.h';s=p.read_text().replace('std::size_t maxImageBytes{256 * 1024};','std::size_t maxImageBytes{128 * 1024};');p.write_text(s)
p=root/'services/lobby/src/RoomMigration.cpp';s=p.read_text().replace('#include "lobby_state.pb.h"','#include "lobby_state.pb.h"\n#include "room/RoomWire.h"')
a=s.index('bool identity(RoomIdentity id)')
s=s[:a]+'''bool validImageProof(std::string_view value)
{
    return value.size() == 64 && std::all_of(value.begin(), value.end(), [](char c)
        { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); });
}
'''+s[a:]
s=s.replace('h.frozenFingerprint.size() == SHA256_DIGEST_LENGTH','validImageProof(h.frozenFingerprint)')
s=s.replace('limits.maxImageBytes > wireLimit','limits.maxImageBytes > service::room::wire::kMaxImageBytes')
p.write_text(s)