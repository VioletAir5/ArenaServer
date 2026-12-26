from pathlib import Path

def edit(file, *replacements):
    p = Path(file)
    text = p.read_text()
    for old, new in replacements:
        assert text.count(old)==1, (file, old, text.count(old))
        text=text.replace(old,new)
    p.write_text(text)

edit('services/room/include/room/RoomActor.h',
    ('    static constexpr std::uint32_t maxMovementBurst = 64;\n',
     '''    /// Enables the finite dash ability for this simulation.
    bool dashEnabled{false};
    static constexpr std::uint32_t maxMovementBurst = 64;
    static constexpr std::uint32_t dashDistance = 2;
    static constexpr std::uint32_t dashCapacity = 3;
    static constexpr std::uint64_t dashCooldownTicks = 20;
'''),
    ('    std::int32_t dy;\n    bool operator==(const Input&)',
     '''    std::int32_t dy;
    /// Requests a dash. Cost, cooldown and remaining uses are server-owned.
    bool dash{false};
    bool operator==(const Input&)'''),
    ('    MovementLimit\n};', '    MovementLimit,\n    DashCooldown,\n    DashDepleted\n};'),
    ('    std::uint32_t movementCredits{0};\n',
     '''    std::uint32_t movementCredits{0};
    /// Most recent accepted dash tick, zero before the first spend.
    std::uint64_t lastDashTick{0};
    /// Lifetime spends for this membership. Remaining uses are derived.
    std::uint32_t dashUses{0};
    /// Dash bit in the last applied input for exact retry detection.
    bool lastDash{false};
'''),
    ('    /// Version-one FNV-1a64 over explicit little-endian integer\n',
     '    /// Versioned FNV-1a64 over explicit little-endian integer\n'),
    ('    std::uint32_t movementBurst{0};\n    bool operator==(const Snapshot&)',
     '    std::uint32_t movementBurst{0};\n    /// Pinned dash availability for this actor incarnation.\n    bool dashEnabled{false};\n    bool operator==(const Snapshot&)'),
    ('    static constexpr std::uint64_t movementChecksumVersion = 2;\n',
     '''    static constexpr std::uint64_t movementChecksumVersion = 2;
    static constexpr std::uint64_t dashChecksumVersion = 3;
    /** @brief Finds the checksum format for a pinned rules profile. */
'''),
    ('checksumVersionFor(std::uint32_t movementBurst) noexcept\n    {\n',
     '''checksumVersionFor(std::uint32_t movementBurst, bool dashEnabled = false) noexcept
    {
        if (dashEnabled)
            return dashChecksumVersion;
'''))

edit('services/room/src/RoomActor.cpp',
    ('        config.movementBurst > ActorConfig::maxMovementBurst)',
     '''        config.movementBurst > ActorConfig::maxMovementBurst ||
        (config.dashEnabled && config.movementBurst < ActorConfig::dashDistance))'''),
    ('               left.dy\n', '               left.dy,\n               left.dash\n'),
    ('                   right.dy\n', '                   right.dy,\n                   right.dash\n'),
    ('        snapshot.movementBurst != config.movementBurst ||\n',
     '        snapshot.movementBurst != config.movementBurst ||\n        snapshot.dashEnabled != config.dashEnabled ||\n'),
    ('        if (invalidCredit || !player.member.epoch ||',
     '''        const bool hasDashState = player.lastDashTick || player.dashUses || player.lastDash;
        const auto invalidDash = hasDashState &&
            (!config.dashEnabled || !player.sequence || !player.lastDashTick ||
             player.lastDashTick > snapshot.tick || !player.dashUses ||
             player.dashUses > ActorConfig::dashCapacity ||
             (player.lastDash && !player.lastDx && !player.lastDy));
        if (invalidCredit || invalidDash || !player.member.epoch ||'''),
    ('    hash.u64(RoomActor::checksumVersionFor(config.movementBurst));',
     '    hash.u64(RoomActor::checksumVersionFor(config.movementBurst, config.dashEnabled));'),
    ('            hash.u32(player.movementCredits);\n        }',
     '''            hash.u32(player.movementCredits);
        }
        if (config.dashEnabled)
        {
            hash.u64(player.lastDashTick);
            hash.u32(player.dashUses);
            hash.u32(player.lastDash);
        }'''),
    ('        , current{roomId, incarnation, 0, 0, {}, limits.movementBurst}',
     '        , current{roomId, incarnation, 0, 0, {}, limits.movementBurst, limits.dashEnabled}'),
    ('        if (!validControls(input))\n', '        if (!validControls(input) || (input.dash && !input.dx && !input.dy))\n'),
    ('                           input.dy == player->lastDy\n',
     '                           input.dy == player->lastDy &&\n                           input.dash == player->lastDash\n'),
    ('        if (config.movementBurst && (input.dx || input.dy))',
     '''        const auto distance = input.dash ? ActorConfig::dashDistance : 1U;
        if (input.dash)
        {
            if (player->dashUses == ActorConfig::dashCapacity)
                return InputStatus::DashDepleted;
            if (player->lastDashTick &&
                working.tick - player->lastDashTick < ActorConfig::dashCooldownTicks)
                return InputStatus::DashCooldown;
        }
        if (config.movementBurst && (input.dx || input.dy))'''),
    ('''            if (!available)
                return InputStatus::MovementLimit;
            player->movementTick = working.tick;
            player->movementCredits = available - 1;
        }
        player->x = moved(player->x, input.dx, config.positionLimit);
        player->y = moved(player->y, input.dy, config.positionLimit);''',
     '''            if (available < distance)
                return InputStatus::MovementLimit;
            player->movementTick = working.tick;
            player->movementCredits = available - distance;
        }
        if (input.dash)
        {
            // Spend and position updates belong to the same working tick.
            ++player->dashUses;
            player->lastDashTick = working.tick;
        }
        const auto signedDistance = static_cast<std::int32_t>(distance);
        player->x = moved(player->x, input.dx * signedDistance, config.positionLimit);
        player->y = moved(player->y, input.dy * signedDistance, config.positionLimit);'''),
    ('        player->lastDy = input.dy;\n', '        player->lastDy = input.dy;\n        player->lastDash = input.dash;\n'),
    ('    std::sort(members.begin(), members.end(), memberLess);',
     '''    if (!state.config.dashEnabled && std::ranges::any_of(inputs, &Input::dash))
        throw std::invalid_argument("dash input requires a dash-enabled room");
    std::sort(members.begin(), members.end(), memberLess);'''),
    ('        state.config.movementBurst};',
     '        state.config.movementBurst,\n        state.config.dashEnabled};'),
    ('                       initial.dy != attempt.dy;',
     '                       initial.dy != attempt.dy || initial.dash != attempt.dash;'),
    ('        if (!std::is_sorted(\n                record.inputs.begin(),\n',
     '''        if (!log.config.dashEnabled && std::ranges::any_of(record.inputs, &Input::dash))
            return invalid(expectedTick, "dash input in a legacy room");
        if (!std::is_sorted(
                record.inputs.begin(),
'''))

edit('services/room/include/room/RoomRuntime.h',
    ('    bool committed{false};\n};\n/** @brief Correlates',
     '''    bool committed{false};
    /// Dash intent on an Input command. No client-supplied cost or time.
    bool dash{false};
};
/** @brief Correlates'''))

edit('services/room/src/RoomRuntime.cpp',
    ('           p.actor.movementBurst <= ActorConfig::maxMovementBurst &&\n',
     '''           p.actor.movementBurst <= ActorConfig::maxMovementBurst &&
           (!p.actor.dashEnabled || p.actor.movementBurst >= ActorConfig::dashDistance) &&
'''),
    ('    if (!policyValid(image.policy) ||\n',
     '    if (!policyValid(image.policy) ||\n        (image.policy.actor.dashEnabled && !image.managed) ||\n'),
    ('''                    if (managed && managed->phase != Phase::Playing)
                    {''',
     '''                    const auto& c = cutoff.commands[j];
                    if ((managed && managed->phase != Phase::Playing) ||
                        (c.dash && !image.policy.actor.dashEnabled))
                    {'''),
    ('''                        const auto& c = cutoff.commands[j];
                        inputs.push_back(
                            {c.caller->member, c.sequence, c.dx, c.dy}
                        );''',
     '''                        inputs.push_back(
                            {c.caller->member, c.sequence, c.dx, c.dy, c.dash}
                        );'''))
