from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/include/lobby/RoomDirectory.h'; s=p.read_text(); s=s.replace('std::uint64_t tick{0}; ///< Last committed logical tick.','std::uint64_t tick{0}; ///< Last committed physical simulation tick.')
old='    std::string checkpoint; ///< Opaque canonical worker checkpoint.\n'
assert s.count(old)==1
s=s.replace(old,old+'    /// Every committed 50ms cutoff, including Settling and Finished.\n    std::uint64_t logicalTick{0};\n')
s=s.replace('Includes durable ticks not yet applied.','Includes durable logical cutoffs not yet applied.')
p.write_text(s)
p=root/'services/lobby/proto/lobby_state.proto';s=p.read_text();old='message DirectoryImage\n{\n    uint64 tick = 1;\n    uint64 checksum = 2;\n    uint64 cursor = 3;\n    bytes checkpoint = 4;\n}';assert s.count(old)==1
s=s.replace(old,old[:-1]+'    // Directory version two separates logical cutoffs from physical replay ticks.\n    uint64 logical_tick = 5;\n}')
p.write_text(s)
p=root/'services/lobby/src/RoomDirectory.cpp';s=p.read_text().replace('arena-room-image/v1','arena-room-image/v2').replace('    appendNumber(canonical, image.cursor);','    appendNumber(canonical, image.cursor);\n    appendNumber(canonical, image.logicalTick);');p.write_text(s)
p=root/'services/lobby/src/RoomMigration.cpp';s=p.read_text()
s=s.replace('    out->set_cursor(image.cursor);','    out->set_cursor(image.cursor);\n    out->set_logical_tick(image.logicalTick);')
s=s.replace('        image.checkpoint()\n','        image.checkpoint(),\n        image.logical_tick()\n')
s=s.replace('set_version(1)','set_version(2)').replace('version() != 1','version() != 2')
s=s.replace('room.image.tick > room.admittedTick','room.image.logicalTick > room.admittedTick')
s=s.replace('auto tick = room.image.tick;','auto tick = room.image.logicalTick;')
s=s.replace('room->admittedTick = c.image.tick;','room->admittedTick = c.image.logicalTick;')
a=s.index('                            const auto count = c.image.cursor -');b=s.index('                            room->inbox.erase(',a)
section=s[a:b].replace('auto tick = room->image.tick;','auto logical = room->image.logicalTick;').replace('++tick;','++logical;')
old='''                            if (c.image.tick != tick)
                                return reject(Error::Invalid);
                            if (tick != room->image.tick)'''
new='''                            if (c.image.logicalTick != logical || c.image.tick < room->image.tick ||
                                c.image.tick - room->image.tick > logical - room->image.logicalTick)
                                return reject(Error::Invalid);
                            if (c.image.tick != room->image.tick)'''
assert section.count(old)==1
section=section.replace(old,new).replace('c.replay->lastTick != tick','c.replay->lastTick != c.image.tick')
s=s[:a]+section+s[b:];p.write_text(s)
p=root/'tests/lobby/RoomMigrationTest.cpp';s=p.read_text().replace('set_version(1)','set_version(2)')
old='''            "worker-image/" + std::to_string(tick) + "/" +
                std::to_string(cursor)
'''
assert s.count(old)==1;s=s.replace(old,old.rstrip()+',\n            tick\n')
s=s.replace('record.mutable_image()->set_tick(count);','record.mutable_image()->set_tick(count);\n            record.mutable_image()->set_logical_tick(count);')
p.write_text(s)