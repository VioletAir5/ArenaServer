from pathlib import Path

def edit(file, *replacements):
    p = Path(file)
    original = p.read_text()
    updated = original
    for old, new in replacements:
        assert updated.count(old) == 1, (file, old, updated.count(old))
        updated = updated.replace(old, new, 1)
    p.write_text(updated)

edit('services/room/include/room/RoomActor.h',
    ('    std::int32_t positionLimit{1000000};\n',
     '''    std::int32_t positionLimit{1000000};
    /// Maximum saved grid steps. Each owner tick earns one step.
    /// Zero preserves the version-one simulation for legacy rooms.
    std::uint32_t movementBurst{0};
    static constexpr std::uint32_t maxMovementBurst = 64;
    bool operator==(const ActorConfig&) const = default;
'''),
    ('    NotMember,\n    Invalid\n', '    NotMember,\n    Invalid,\n    MovementLimit\n'),
    ('    std::int32_t lastDx{0}, lastDy{0};\n',
     '''    std::int32_t lastDx{0}, lastDy{0};
    /// Latest tick at which the saved movement credit was evaluated.
    std::uint64_t movementTick{0};
    /// Unspent movement credit at movementTick.
    std::uint32_t movementCredits{0};
'''),
    ('    std::vector<PlayerState> players;\n    bool operator==(const Snapshot&)',
     '''    std::vector<PlayerState> players;
    /// Movement policy pinned to this actor incarnation.
    std::uint32_t movementBurst{0};
    bool operator==(const Snapshot&)'''),
    ('    static constexpr std::uint64_t checksumVersion = 1;\n',
     '''    static constexpr std::uint64_t checksumVersion = 1;
    static constexpr std::uint64_t movementChecksumVersion = 2;
    static constexpr std::uint64_t versionFor(std::uint32_t movementBurst) noexcept
    {
        return movementBurst ? movementChecksumVersion : checksumVersion;
    }
'''))

edit('services/room/src/RoomActor.cpp',
    ('!config.historyTicks || config.positionLimit <= 0)',
     '!config.historyTicks || config.positionLimit <= 0 ||\n        config.movementBurst > ActorConfig::maxMovementBurst)'),
    ('if (!snapshot.incarnation ||\n        snapshot.players.size()',
     'if (!snapshot.incarnation ||\n        snapshot.movementBurst != config.movementBurst ||\n        snapshot.players.size()'),
    ('        const auto& player = snapshot.players[index];\n        if (!player.member.epoch ||',
     '''        const auto& player = snapshot.players[index];
        const auto invalidCredit = config.movementBurst
            ? (!player.movementTick || player.movementTick > snapshot.tick ||
               player.movementCredits > config.movementBurst)
            : (player.movementTick || player.movementCredits);
        if (invalidCredit || !player.member.epoch ||'''),
    ('    hash.u64(RoomActor::checksumVersion);',
     '    hash.u64(RoomActor::versionFor(config.movementBurst));'),
    ('    hash.u32(static_cast<std::uint32_t>(config.positionLimit));',
     '''    hash.u32(static_cast<std::uint32_t>(config.positionLimit));
    if (config.movementBurst)
        hash.u32(config.movementBurst);'''),
    ('        hash.u32(static_cast<std::uint32_t>(player.lastDy));',
     '''        hash.u32(static_cast<std::uint32_t>(player.lastDy));
        if (config.movementBurst)
        {
            hash.u64(player.movementTick);
            hash.u32(player.movementCredits);
        }'''),
    ('current{roomId, incarnation, 0, 0, {}}',
     'current{roomId, incarnation, 0, 0, {}, limits.movementBurst}'),
    ('reconcile(const std::vector<Member>& members) const',
     'reconcile(const std::vector<Member>& members, std::uint64_t tick) const'),
    ('            else\n                players.push_back({member});',
     '''            else
            {
                auto& player = players.emplace_back(PlayerState{member});
                if (config.movementBurst)
                {
                    player.movementTick = tick;
                    player.movementCredits = 1;
                }
            }'''),
    ('        std::vector<PlayerState>& players, const Input& input\n    ) const noexcept',
     '        Snapshot& working, const Input& input\n    ) const noexcept'),
    ('        auto* player = find(players, input.member);',
     '        auto* player = find(working.players, input.member);'),
    ('        player->x = moved(player->x, input.dx, config.positionLimit);',
     '''        if (config.movementBurst && (input.dx || input.dy))
        {
            // Idle ticks earn bounded credit. Rejected input keeps its
            // sequence available for a later retry.
            const auto elapsed = std::min<std::uint64_t>(
                working.tick - player->movementTick, config.movementBurst
            );
            const auto available = std::min<std::uint32_t>(
                player->movementCredits + static_cast<std::uint32_t>(elapsed),
                config.movementBurst
            );
            if (!available)
                return InputStatus::MovementLimit;
            player->movementTick = working.tick;
            player->movementCredits = available - 1;
        }
        player->x = moved(player->x, input.dx, config.positionLimit);'''),
    ('        state.reconcile(members)\n',
     '        state.reconcile(members, state.current.tick + 1),\n        state.config.movementBurst\n'),
    ('                                              working.players,',
     '                                              working,'))

edit('services/room/src/RoomRuntime.cpp',
    ('           p.actor.positionLimit > 0 && p.maxCommands &&',
     '''           p.actor.positionLimit > 0 &&
           p.actor.movementBurst <= ActorConfig::maxMovementBurst &&
           p.maxCommands &&'''))

edit('shared/proto/room.proto',
    ('    sint32 last_dy = 6;\n', '    sint32 last_dy = 6;\n    uint64 movement_tick = 7;\n    uint32 movement_credits = 8;\n'),
    ('    sint32 position_limit = 4;\n', '    sint32 position_limit = 4;\n    uint32 movement_burst = 5;\n'),
    ('    repeated Player players = 5;\n', '    repeated Player players = 5;\n    uint32 movement_burst = 6;\n'),
    ('    INVALID_INPUT = 6;\n', '    INVALID_INPUT = 6;\n    MOVEMENT_LIMIT = 7;\n'))

edit('services/lobby/proto/lobby_state.proto',
    ('    sint32 position_limit = 4;\n', '    sint32 position_limit = 4;\n    uint32 movement_burst = 5;\n'),
    ('    sint32 last_dy = 6;\n', '    sint32 last_dy = 6;\n    uint64 movement_tick = 7;\n    uint32 movement_credits = 8;\n'),
    ('    repeated PlayerState players = 5;\n', '    repeated PlayerState players = 5;\n    uint32 movement_burst = 6;\n'))

edit('shared/proto/envelope.proto',
    ('  ROOM_INPUT_INVALID = 7;\n', '  ROOM_INPUT_INVALID = 7;\n  ROOM_INPUT_MOVEMENT_LIMIT = 8;\n'),
    ('  sint32 last_dy = 8;\n', '  sint32 last_dy = 8;\n  uint64 movement_tick = 9;\n  uint32 movement_credits = 10;\n'),
    ('  sint32 position_limit = 7;\n', '  sint32 position_limit = 7;\n  uint32 movement_burst = 8;\n'))
