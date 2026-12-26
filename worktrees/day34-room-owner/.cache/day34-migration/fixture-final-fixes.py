from pathlib import Path
p=Path('tests/lobby/ServiceStackFixture.py')
s=p.read_text()
a='''    def __init__(self, args, *, battle_ticks=400, ready_ticks=600, grace_ms=10000):
        super().__init__(args)'''
b='''    def __init__(self, args, *, battle_ticks=400, ready_ticks=600, grace_ms=10000):
        selected = getattr(args, 'room', None)
        if selected is None:
            selected = Path(args.lobby).resolve().parents[2]/'services/room/worker/ArenaRoom'
        args.room = Path(selected).resolve()
        require(args.room.is_file() and os.access(args.room, os.X_OK), 'real ArenaRoom executable is required')
        with args.room.open('rb') as executable:
            require(executable.read(4) == b'\\x7fELF', 'Room worker must be a real ELF executable')
        super().__init__(args)'''
assert s.count(a)==1
s=s.replace(a,b)
a='''        selected = getattr(args, 'room', None)
        if selected is None:
            selected = Path(args.lobby).resolve().parents[2]/'services/room/worker/ArenaRoom'
        args.room = Path(selected).resolve()
        require(args.room.is_file() and os.access(args.room, os.X_OK), 'real ArenaRoom executable is required')
        with args.room.open('rb') as executable:
            require(executable.read(4) == b'\\x7fELF', 'Room worker must be a real ELF executable')
        used=set(self.ports.values())'''
b='''        for role in self.room_roles:
            (self.cluster.root/role).mkdir(mode=0o700)
        used=set(self.ports.values())'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=Path('tests/lobby/LobbyProcessIntegrationTest.py')
s=p.read_text().replace("len(set(before.values())) == 4,'roles are not distinct processes'", "len(before) == 6 and len(set(before.values())) == 6,'six roles are not distinct processes'")
p.write_text(s)
p=Path('tests/lobby/ServiceBoundaryProcessTest.py')
s=p.read_text().replace('actual four-process listener', 'actual six-process listener')
s=s.replace("len(set(pids.values())) == 4, 'roles do not own distinct processes'", "len(pids) == 6 and len(set(pids.values())) == 6, 'six roles do not own distinct processes'")
s=s.replace("for role in ('gateway', 'lobby', 'auth', 'storage'):", "for role in ('gateway', 'lobby', *reversed(self.room_roles), 'auth', 'storage'):")
s=s.replace('''                                sockets=len(socket_inodes(pid)))''','''                                sockets=len(socket_inodes(pid)),
                                rss_bytes=int(Path(f'/proc/{pid}/statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE'))''')
p.write_text(s)
p=Path('tests/lobby/ServiceSupervisorTest.py')
s=p.read_text()
a='''        for extra in cases:
            with self.subTest(extra=extra):'''
b='''        cases.append(tuple(part for index in range(15) for part in
                           ("--room-node", "room-extra-"+str(index)+":"+str(20000+index))))
        for extra in cases:
            with self.subTest(extra=extra):'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=Path('tests/storage/PersistentGatewayTest.py')
s=p.read_text().replace('Real four-process TCP/WS', 'Real six-process TCP/WS')
a='''class StorageAckProxy:'''
b=r'''def read_journal_records(data):
    """Observe complete CRC records; visibility is never an fdatasync ACK.

    Version two starts with an indivisible compacted checkpoint at revision R;
    ordinary CAS frames after its mandatory chunks resume at R+1.
    """
    require(16 <= len(data) <= 256*1024*1024, 'authority WAL bounds')
    records, offset, revision, checkpoint_frames = {}, 16, 0, 0
    checkpoint_keys = set()
    if data[:8] == b'ARLOBBY1':
        require(struct.unpack('!I', data[8:12])[0] == 1 and
                zlib.crc32(data[:12]) == struct.unpack('!I', data[12:16])[0],
                'authority version-one header CRC/version')
    else:
        require(data[:8] == b'ARLOBBY2' and len(data) >= 28, 'authority checkpoint header absent')
        version, revision, checkpoint_frames, crc = struct.unpack('!IQII', data[8:28])
        require(version == 2 and revision > 0 and checkpoint_frames <= 1000000 and
                zlib.crc32(data[:24]) == crc, 'authority checkpoint header CRC/version')
        offset = 28
    while offset < len(data):
        remaining = len(data)-offset
        require(data[offset:offset+min(4,remaining)] == b'KVTX'[:min(4,remaining)],
                'authority frame magic')
        if remaining < 24:
            require(checkpoint_frames == 0, 'incomplete mandatory checkpoint frame')
            break
        header = data[offset:offset+24]
        size, sequence, crc, header_crc = struct.unpack('!IQII', header[4:])
        require(zlib.crc32(header[:20]) == header_crc and 0 < size <= 4*1024*1024,
                'authority frame header CRC/bounds')
        require(sequence == (revision if checkpoint_frames else revision+1),
                'authority frame revision')
        if size > remaining-24:
            require(checkpoint_frames == 0, 'incomplete mandatory checkpoint payload')
            break
        payload = data[offset+24:offset+24+size]
        require(zlib.crc32(payload) == crc and len(payload) >= 4, 'authority frame CRC')
        count, = struct.unpack('!I', payload[:4])
        require(0 < count <= 65536 and count <= (len(payload)-4)//10, 'authority mutation count')
        cursor, seen = 4, set()
        for _ in range(count):
            require(len(payload)-cursor >= 9, 'authority mutation header bounds')
            tag, key_size, value_size = struct.unpack('!BII', payload[cursor:cursor+9])
            cursor += 9
            require(tag in (0,1) and 0 < key_size <= 256 and (tag or value_size == 0) and
                    key_size+value_size <= len(payload)-cursor, 'authority mutation bounds')
            key = payload[cursor:cursor+key_size].decode()
            cursor += key_size
            value = payload[cursor:cursor+value_size]
            cursor += value_size
            require(key not in seen, 'authority duplicate mutation key')
            seen.add(key)
            if checkpoint_frames:
                require(tag == 1 and key not in checkpoint_keys, 'authority invalid checkpoint mutation')
                checkpoint_keys.add(key)
            if tag:
                records[key] = value
            else:
                records.pop(key, None)
        require(cursor == len(payload), 'authority frame trailing data')
        if checkpoint_frames:
            checkpoint_frames -= 1
        revision = sequence
        offset += 24+size
    require(checkpoint_frames == 0, 'incomplete authority checkpoint')
    return records, revision


class StorageAckProxy:'''
assert s.count(a)==1
s=s.replace(a,b)
a='''        data = path.read_bytes()
        require(data[:8] == b'ARLOBBY1' '''
start=s.index(a)
end=s.index("        require('authority/meta' in records",start)
s=s[:start]+'''        records, revision = read_journal_records(path.read_bytes())
'''+s[end:]
p.write_text(s)