exec(open('.cache/normal-check/day56-dash-core-edit.py').read().split("\nedit('services/room/include")[0])
edit('services/room/src/ReplayFile.cpp',
    ('constexpr std::uint32_t movementFormatVersion = 2;',
     'constexpr std::uint32_t movementFormatVersion = 2;\nconstexpr std::uint32_t dashFormatVersion = 3;'),
    ('void input(Bytes& bytes, const Input& value)',
     'void input(Bytes& bytes, const Input& value, bool dash)'),
    ('    u32(bytes, static_cast<std::uint32_t>(value.dy));',
     '    u32(bytes, static_cast<std::uint32_t>(value.dy));\n    if (dash)\n        u32(bytes, value.dash);'),
    ('void player(Bytes& bytes, const PlayerState& value, bool movement)',
     'void player(Bytes& bytes, const PlayerState& value, const ActorConfig& config)'),
    ('    if (movement)\n    {\n        u64(bytes, value.movementTick);\n        u32(bytes, value.movementCredits);\n    }',
     '''    if (config.movementBurst)
    {
        u64(bytes, value.movementTick);
        u32(bytes, value.movementCredits);
    }
    if (config.dashEnabled)
    {
        u64(bytes, value.lastDashTick);
        u32(bytes, value.dashUses);
        u32(bytes, value.lastDash);
    }'''),
    ('        config.movementBurst > ActorConfig::maxMovementBurst)',
     '''        config.movementBurst > ActorConfig::maxMovementBurst ||
        (config.dashEnabled && config.movementBurst < ActorConfig::dashDistance))'''),
    ('               left.dy\n', '               left.dy,\n               left.dash\n'),
    ('                   right.dy\n', '                   right.dy,\n                   right.dash\n'),
    ('    if (!std::is_sorted(\n            record.inputs.begin(),',
     '''    if (!config.dashEnabled && std::ranges::any_of(record.inputs, &Input::dash))
        fail(ReplayFileErrorCode::Invalid, "dash input without enabled rules", record.tick);
    if (!std::is_sorted(
            record.inputs.begin(),'''),
    ('    const auto playerBytes = movement ? UINT64_C(60) : UINT64_C(48);\n    const auto size =',
     '    const auto playerBytes = UINT64_C(48) + (movement ? 12 : 0) + (config.dashEnabled ? 16 : 0);\n    const auto size ='),
    ('        movement ? movementFormatVersion : ReplayWriter::formatVersion',
     '        config.dashEnabled ? dashFormatVersion : (movement ? movementFormatVersion : ReplayWriter::formatVersion)'),
    ('RoomActor::checksumVersionFor(config.movementBurst)\n',
     'RoomActor::checksumVersionFor(config.movementBurst, config.dashEnabled)\n'),
    ('        player(bytes, value, movement);',
     '        player(bytes, value, config);'),
    ('    Input input()\n',
     '''    bool boolean()
    {
        const auto value = u32();
        if (value > 1)
            fail(ReplayFileErrorCode::Invalid, "invalid replay boolean", tick);
        return value != 0;
    }
    Input input(bool dash)
'''),
    ('        return {std::move(identity), sequence, dx, dy};',
     '        return {std::move(identity), sequence, dx, dy, dash && boolean()};'),
    ('    PlayerState player(bool movement)',
     '    PlayerState player(const ActorConfig& config)'),
    ('        if (movement)\n        {\n            value.movementTick = u64();\n            value.movementCredits = u32();\n        }',
     '''        if (config.movementBurst)
        {
            value.movementTick = u64();
            value.movementCredits = u32();
        }
        if (config.dashEnabled)
        {
            value.lastDashTick = u64();
            value.dashUses = u32();
            value.lastDash = boolean();
        }'''),
    ('    const bool movement = version == movementFormatVersion;\n',
     '    const bool dash = version == dashFormatVersion;\n    const bool movement = dash || version == movementFormatVersion;\n'),
    ('''    const auto
        expectedVersion = movement
                              ? RoomActor::movementChecksumVersion
                              : RoomActor::checksumVersion;''',
     '    const auto expectedVersion = RoomActor::checksumVersionFor(movement ? 1 : 0, dash);'),
    ('        movementBurst};\n    validateConfig',
     '        movementBurst,\n        dash};\n    validateConfig'),
    ('    const auto playerBytes = movement ? UINT64_C(60) : UINT64_C(48);\n    if (playerBytes *',
     '    const auto playerBytes = UINT64_C(48) + (movement ? 12 : 0) + (dash ? 16 : 0);\n    if (playerBytes *'),
    ('         movementBurst},',
     '         movementBurst,\n         dash},'),
    ('read.player(movement)', 'read.player(config)'),
    ('                            UINT64_C(40) * inputCount;',
     '                            (dash ? UINT64_C(44) : UINT64_C(40)) * inputCount;'),
    ('read.input());', 'read.input(dash));'),
    ('        const auto payload = UINT64_C(24) +',
     '''        const auto inputBytes = state.config.dashEnabled ? UINT64_C(44) : UINT64_C(40);
        const auto payload = UINT64_C(24) +'''),
    ('                             UINT64_C(40) * record.inputs.size();',
     '                             inputBytes * record.inputs.size();'),
    ('            input(encoded, value);', '            input(encoded, value, state.config.dashEnabled);'))
