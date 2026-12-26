from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner');p=root/'shared/CMakeLists.txt';s=p.read_text()
s=s.replace('           "${ARENA_PROTO_OUT}/lobby.pb.cc" "${ARENA_PROTO_OUT}/lobby.pb.h"','           "${ARENA_PROTO_OUT}/lobby.pb.cc" "${ARENA_PROTO_OUT}/lobby.pb.h"\n           "${ARENA_PROTO_OUT}/room.pb.cc" "${ARENA_PROTO_OUT}/room.pb.h"')
s=s.replace('            "${ARENA_PROTO_DIR}/auth.proto" "${ARENA_PROTO_DIR}/lobby.proto"','            "${ARENA_PROTO_DIR}/auth.proto" "${ARENA_PROTO_DIR}/lobby.proto"\n            "${ARENA_PROTO_DIR}/room.proto"')
s=s.replace('            "${ARENA_PROTO_DIR}/lobby.proto" "${ARENA_PROTO_DIR}/envelope.proto"','            "${ARENA_PROTO_DIR}/lobby.proto" "${ARENA_PROTO_DIR}/envelope.proto"\n            "${ARENA_PROTO_DIR}/room.proto"')
s=s.replace('    "${ARENA_PROTO_OUT}/auth.pb.cc" "${ARENA_PROTO_OUT}/lobby.pb.cc"','    "${ARENA_PROTO_OUT}/auth.pb.cc" "${ARENA_PROTO_OUT}/lobby.pb.cc"\n    "${ARENA_PROTO_OUT}/room.pb.cc"')
assert s.count('/room.proto"')==2 and s.count('/room.pb.cc"')==2;p.write_text(s)
print('Registered room.proto in actual shared descriptor and C++ generation.')
