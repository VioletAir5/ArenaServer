exec(open('.cache/normal-check/day56-movement-core-edit.py').read().split("\nedit('services/room/include")[0])

edit('services/room/worker/src/RoomWire.cpp',
    ('    p.set_last_dy(v.lastDy);',
     '    p.set_last_dy(v.lastDy);\n    p.set_movement_tick(v.movementTick);\n    p.set_movement_credits(v.movementCredits);'),
    ('        p.last_dy()\n', '        p.last_dy(),\n        p.movement_tick(),\n        p.movement_credits()\n'),
    ('    a.set_position_limit(v.actor.positionLimit);',
     '    a.set_position_limit(v.actor.positionLimit);\n    a.set_movement_burst(v.actor.movementBurst);'),
    ('         a.position_limit()},',
     '         a.position_limit(),\n         a.movement_burst()},'),
    ('    p.set_checksum(v.checksum);\n    std::uint64_t previous = 0;',
     '    p.set_checksum(v.checksum);\n    p.set_movement_burst(v.movementBurst);\n    std::uint64_t previous = 0;'),
    ('        p.checksum(),\n        {}\n    };',
     '        p.checksum(),\n        {},\n        p.movement_burst()\n    };'),
    ('            c->set_position_limit(v.config.positionLimit);',
     '            c->set_position_limit(v.config.positionLimit);\n            c->set_movement_burst(v.config.movementBurst);'),
    ('                 p.config().position_limit()},',
     '                 p.config().position_limit(),\n                 p.config().movement_burst()},'))

edit('services/room/worker/src/RoomWorker.cpp',
    ('''            check(
                a.maxMembers == b.maxMembers &&
                a.maxInputsPerTick == b.maxInputsPerTick &&
                a.historyTicks == b.historyTicks &&
                a.positionLimit == b.positionLimit
            );''', '            check(a == b);'))

edit('services/lobby/src/AuthorityCodec.cpp',
    ('    w->set_position_limit(v.positionLimit);',
     '    w->set_position_limit(v.positionLimit);\n    w->set_movement_burst(v.movementBurst);'),
    ('        w.position_limit()\n', '        w.position_limit(),\n        w.movement_burst()\n'),
    ('    w->set_last_dy(v.lastDy);',
     '    w->set_last_dy(v.lastDy);\n    w->set_movement_tick(v.movementTick);\n    w->set_movement_credits(v.movementCredits);'),
    ('        w.last_dy()\n', '        w.last_dy(),\n        w.movement_tick(),\n        w.movement_credits()\n'),
    ('    w->set_checksum(v.checksum);\n    budget.collection(v.players.size());',
     '    w->set_checksum(v.checksum);\n    w->set_movement_burst(v.movementBurst);\n    budget.collection(v.players.size());'),
    ('        w.checksum(),\n        {}\n    };',
     '        w.checksum(),\n        {},\n        w.movement_burst()\n    };'))

edit('services/lobby/src/Protocol.cpp',
    ('    member.set_last_dy(player.lastDy);',
     '    member.set_last_dy(player.lastDy);\n    member.set_movement_tick(player.movementTick);\n    member.set_movement_credits(player.movementCredits);'),
    ('        service::room::RoomActor::checksumVersion',
     '        service::room::RoomActor::versionFor(snapshot.movementBurst)'),
    ('    response.set_position_limit(positionLimit);',
     '    response.set_position_limit(positionLimit);\n    response.set_movement_burst(snapshot.movementBurst);'),
    ('    case Status::Invalid:\n        return arena::protocol::ROOM_INPUT_INVALID;',
     '    case Status::Invalid:\n        return arena::protocol::ROOM_INPUT_INVALID;\n    case Status::MovementLimit:\n        return arena::protocol::ROOM_INPUT_MOVEMENT_LIMIT;'))

edit('services/lobby/src/RoomSnapshotSync.cpp',
    ('        player.last_dy()};', '        player.last_dy(),\n        player.movement_tick(),\n        player.movement_credits()};'),
    ('            room::RoomActor::checksumVersion ||',
     '            room::RoomActor::versionFor(state.movement_burst()) ||'),
    ('        state.checksum(),\n        {}};',
     '        state.checksum(),\n        {},\n        state.movement_burst()};'),
    ('             player.last_dy()}', '             player.last_dy(),\n             player.movement_tick(),\n             player.movement_credits()}'),
    ('        config.positionLimit = state.position_limit();',
     '        config.positionLimit = state.position_limit();\n        config.movementBurst = state.movement_burst();'),
    ('    next.set_position_limit(base.position_limit());',
     '    next.set_position_limit(base.position_limit());\n    next.set_movement_burst(base.movement_burst());'),
    ('            base.position_limit() == full.full().position_limit() &&',
     '            base.position_limit() == full.full().position_limit() &&\n            base.movement_burst() == full.full().movement_burst() &&'))

edit('services/lobby/src/RoomInputSignals.cpp',
    ('    case wire::ROOM_INPUT_STALE:',
     '    case wire::ROOM_INPUT_MOVEMENT_LIMIT:\n        record(Reason::MovementLimit);\n        return;\n    case wire::ROOM_INPUT_STALE:'),
    ('std::array<std::string_view, 5>', 'std::array<std::string_view, 6>'),
    ('        "sequence_stale"};', '        "sequence_stale",\n        "movement_limit"};'))

edit('services/lobby/include/lobby/RoomInputSignals.h',
    ('        SequenceStale,\n', '        SequenceStale,\n        MovementLimit,\n'))

edit('services/lobby/src/LobbyService.cpp',
    ('''            case wire::ROOM_INPUT_INVALID:
                return HotAudit::Receipt::Invalid;''',
     '''            case wire::ROOM_INPUT_INVALID:
                return HotAudit::Receipt::Invalid;
            case wire::ROOM_INPUT_MOVEMENT_LIMIT:
                return HotAudit::Receipt::DomainReject;'''))

edit('services/lobby/src/RoomService.cpp',
    ('''            p.actor.maxMembers,
            p.actor.maxInputsPerTick,
            p.actor.historyTicks,
            p.actor.positionLimit,''', '            p.actor,'),
    ('''    const auto config = [](const auto& c)
    {
        return std::tie(
            c.maxMembers,
            c.maxInputsPerTick,
            c.historyTicks,
            c.positionLimit
        );
    };
    if (config(a.config) != config(b.config) ||''',
     '    if (a.config != b.config ||'))

edit('services/lobby/src/LobbyAuthority.cpp',
    ('''            p.actor.maxMembers,
            p.actor.maxInputsPerTick,
            p.actor.historyTicks,
            p.actor.positionLimit,''', '            p.actor,'))

edit('services/lobby/src/ReplayArchiveDetail.h',
    ('''    return left.maxMembers == right.maxMembers &&
           left.maxInputsPerTick == right.maxInputsPerTick &&
           left.historyTicks == right.historyTicks &&
           left.positionLimit == right.positionLimit;''', '    return left == right;'),
    ('        !config.historyTicks || config.positionLimit <= 0 ||\n',
     '        !config.historyTicks || config.positionLimit <= 0 ||\n        config.movementBurst > service::room::ActorConfig::maxMovementBurst ||\n        checkpoint.movementBurst != config.movementBurst ||\n'))

edit('services/room/src/ReplayFile.cpp',
    ('constexpr std::uint64_t footerBytes = 24;',
     'constexpr std::uint64_t footerBytes = 24;\nconstexpr std::uint32_t movementFormatVersion = 2;'),
    ('void player(Bytes& bytes, const PlayerState& value)',
     'void player(Bytes& bytes, const PlayerState& value, bool movement)'),
    ('    u32(bytes, static_cast<std::uint32_t>(value.lastDy));',
     '''    u32(bytes, static_cast<std::uint32_t>(value.lastDy));
    if (movement)
    {
        u64(bytes, value.movementTick);
        u32(bytes, value.movementCredits);
    }'''),
    ('!config.historyTicks || config.positionLimit <= 0)',
     '!config.historyTicks || config.positionLimit <= 0 ||\n        config.movementBurst > ActorConfig::maxMovementBurst)'),
    ('''    const auto size = UINT64_C(80) +
                      UINT64_C(48) * checkpoint.players.size();''',
     '''    const bool movement = config.movementBurst != 0;
    const auto playerBytes = movement ? UINT64_C(60) : UINT64_C(48);
    const auto size = UINT64_C(80) + (movement ? 4 : 0) +
                      playerBytes * checkpoint.players.size();'''),
    ('''    u32(bytes, ReplayWriter::formatVersion);
    u32(bytes,
        static_cast<std::uint32_t>(RoomActor::checksumVersion));''',
     '''    u32(bytes, movement ? movementFormatVersion : ReplayWriter::formatVersion);
    u32(bytes, static_cast<std::uint32_t>(RoomActor::versionFor(config.movementBurst)));'''),
    ('    u32(bytes, static_cast<std::uint32_t>(config.positionLimit));',
     '''    u32(bytes, static_cast<std::uint32_t>(config.positionLimit));
    if (movement)
        u32(bytes, config.movementBurst);'''),
    ('        player(bytes, value);', '        player(bytes, value, movement);'),
    ('    PlayerState player()\n', '    PlayerState player(bool movement)\n'),
    ('        return {std::move(identity), x, y, sequence, dx, dy};',
     '''        PlayerState value{std::move(identity), x, y, sequence, dx, dy};
        if (movement)
        {
            value.movementTick = u64();
            value.movementCredits = u32();
        }
        return value;'''),
    ('    if (read.u32() != ReplayWriter::formatVersion)',
     '''    const auto version = read.u32();
    const bool movement = version == movementFormatVersion;
    if (!movement && version != ReplayWriter::formatVersion)'''),
    ('    if (read.u32() != RoomActor::checksumVersion)\n',
     '''    const auto expectedVersion = movement
        ? RoomActor::movementChecksumVersion : RoomActor::checksumVersion;
    if (read.u32() != expectedVersion)
'''),
    ('    ActorConfig config{members, inputs, history, position};',
     '''    const auto movementBurst = movement ? read.u32() : 0;
    if (movement && !movementBurst)
        fail(ReplayFileErrorCode::Invalid, "missing movement policy");
    ActorConfig config{members, inputs, history, position, movementBurst};'''),
    ('    if (UINT64_C(48) * playerCount > read.remaining())',
     '''    const auto playerBytes = movement ? UINT64_C(60) : UINT64_C(48);
    if (playerBytes * playerCount > read.remaining())'''),
    ('        {RoomId(room), incarnation, checkpointTick, checksum, {}},',
     '        {RoomId(room), incarnation, checkpointTick, checksum, {}, movementBurst},'),
    ('log.checkpoint.players.push_back(read.player());',
     'log.checkpoint.players.push_back(read.player(movement));'))
