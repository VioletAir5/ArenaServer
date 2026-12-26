from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/src/AuthorityCodec.cpp')
s=p.read_text().replace('room(item.room_id())','arena::domain::RoomId{identity(item.room_id())}')
p.write_text(s)