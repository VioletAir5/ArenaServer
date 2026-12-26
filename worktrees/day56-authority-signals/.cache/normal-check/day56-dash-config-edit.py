exec(open('.cache/normal-check/day56-dash-core-edit.py').read().split("\nedit('services/room/include")[0])
edit('shared/proto/runtime_config.proto',
    ('  optional uint32 room_movement_percent = 5;', '''  optional uint32 room_movement_percent = 5;
  // Managed room cohort that may additionally enable the dash ability.
  optional uint32 room_dash_percent = 6;'''))
edit('shared/include/runtime/RuntimeConfig.h',
    ('    /** @brief Returns the immutable canonical node order. */', '''    /** @brief Returns the optional dash rollout for matched rooms. */
    std::optional<std::uint32_t> roomDashPercent() const noexcept
    {
        return m_roomDashPercent;
    }
    /** @brief Returns the immutable canonical node order. */'''),
    ('    std::optional<std::uint32_t> m_roomMovementPercent;',
     '''    std::optional<std::uint32_t> m_roomMovementPercent;
    /// Optional managed-match dash cohort override.
    std::optional<std::uint32_t> m_roomDashPercent;'''))
edit('shared/src/runtime/RuntimeConfig.cpp',
    ('{"roomMovementPercent", "room_movement_percent"})',
     '{"roomMovementPercent", "room_movement_percent", "roomDashPercent", "room_dash_percent"})'),
    ('                                            .room_movement_percent();',
     '''                                            .room_movement_percent();
    if (document.has_room_dash_percent())
        result->m_roomDashPercent = document.room_dash_percent();'''))
edit('shared/runtime/config.py',
    ('    room_movement_percent: int | None = None',
     '    room_movement_percent: int | None = None\n    room_dash_percent: int | None = None'),
    ('''                or (self.room_movement_percent is not None
                    and (type(self.room_movement_percent) is not int
                         or not 0 <= self.room_movement_percent <= 100))):''',
     '''                or any(percent is not None and (type(percent) is not int or not 0 <= percent <= 100)
                       for percent in (self.room_movement_percent, self.room_dash_percent))):'''),
    ("('roomMovementPercent', 'room_movement_percent'):",
     "('roomMovementPercent', 'room_movement_percent', 'roomDashPercent', 'room_dash_percent'):"),
    ('''                       message.room_movement_percent if message.HasField('room_movement_percent') else None)''',
     '''                       message.room_movement_percent if message.HasField('room_movement_percent') else None,
                       message.room_dash_percent if message.HasField('room_dash_percent') else None)'''))
edit('services/lobby/include/lobby/LobbyAuthority.h',
    ('    struct Config\n    {', '''    struct RoomRollout
    {
        /// Share of newly reserved room incarnations using tick credit.
        std::uint32_t movementPercent{0};
        /// Share of matched rooms also eligible for the finite dash ability.
        std::uint32_t dashPercent{0};
    };

    struct Config
    {'''),
    ('''        /// Share of newly reserved room incarnations using tick
        /// credit.
        std::uint32_t roomMovementPercent{0};''',
     '''        /// Startup cohorts used when the runtime document omits them.
        RoomRollout roomRollout;'''),
    ('        std::uint32_t currentRoomMovementPercent() const noexcept;',
     '''        /** @brief Reads both cohorts from the same published version. */
        RoomRollout currentRoomRollout() const noexcept;'''))
edit('services/lobby/proto/authority_meta.proto',
    ('  uint32 movement_burst = 10;', '  uint32 movement_burst = 10;\n  bool dash_enabled = 11;'))
edit('services/lobby/src/LobbyAuthority.cpp',
    ('            (stagedManual &&\n             live->second->policy.actor.movementBurst',
     '''            (pending.dash_enabled() &&
             (!pending.match_id() ||
              pending.movement_burst() < room::ActorConfig::dashDistance)) ||
            (stagedManual &&
             live->second->policy.actor.movementBurst'''),
    ('''        const auto
            movementPercent = pairs.empty()
                                  ? 0
                                  : config.currentRoomMovementPercent(
                                    );''',
     '''        if (pairs.empty())
            return;
        const auto rollout = config.currentRoomRollout();'''),
    ('''                movementPercent
            ));
            if (const auto trace''',
     '''                rollout.movementPercent
            ));
            pending->set_dash_enabled(
                pending->movement_burst() &&
                inRoomCohort(pending->incarnation(), rollout.dashPercent)
            );
            if (const auto trace'''),
    ('''                            reservation->movement_burst() ||
                        route->matchJoinTraces''',
     '''                            reservation->movement_burst() ||
                        image->policy.actor.dashEnabled != reservation->dash_enabled() ||
                        route->matchJoinTraces'''),
    ('''std::uint32_t
LobbyAuthority::Config::currentRoomMovementPercent() const noexcept
{
    if (runtime)
        return runtime->snapshot()->roomMovementPercent().value_or(
            roomMovementPercent
        );
    return roomMovementPercent;
}''',
     '''LobbyAuthority::RoomRollout LobbyAuthority::Config::currentRoomRollout() const noexcept
{
    if (!runtime)
        return roomRollout;
    const auto snapshot = runtime->snapshot();
    return {
        snapshot->roomMovementPercent().value_or(roomRollout.movementPercent),
        snapshot->roomDashPercent().value_or(roomRollout.dashPercent)
    };
}'''),
    ('''    // Multiplying within the bucket range spreads adjacent rooms
    // across the cohort. Seven steps cover 300 ms plus the current
    // tick.
    constexpr std::uint32_t burst = 7;
    return ((incarnation % 100) * 61) % 100 < percent ? burst : 0;''',
     '''    // Seven steps cover 300 ms plus the current tick.
    constexpr std::uint32_t burst = 7;
    return inRoomCohort(incarnation, percent) ? burst : 0;'''),
    ('        !config.maxReceipts || config.roomMovementPercent > 100 ||',
     '        !config.maxReceipts || config.roomRollout.movementPercent > 100 ||\n        config.roomRollout.dashPercent > 100 ||'))
p=Path('services/lobby/src/LobbyAuthority.cpp')
s=p.read_text()
anchor='namespace service::lobby\n{\nnamespace\n{\n'
assert s.count(anchor)==1
p.write_text(s.replace(anchor,anchor+'''/** @brief Selects the stable cohort of a server-reserved incarnation. */
bool inRoomCohort(std::uint64_t incarnation, std::uint32_t percent) noexcept
{
    return ((incarnation % 100) * 61) % 100 < percent;
}

'''))
edit('services/lobby/src/LobbyService.cpp',
    ('config.authority.currentRoomMovementPercent()', 'config.authority.currentRoomRollout().movementPercent'))
edit('services/lobby/src/RoomCoordinator.cpp',
    ('                                  .movement_burst();\n        auto policy',
     '                                  .movement_burst();\n        selectedPolicy.actor.dashEnabled = reservation.dash_enabled();\n        auto policy'))
edit('services/lobby/app/main.cpp',
    ('    config.authority.roomMovementPercent = startupSetting(',
     '    config.authority.roomRollout.movementPercent = startupSetting('),
    ('        "ARENA_ROOM_MOVEMENT_PERCENT",\n        0,\n        100,\n        0\n    );',
     '''        "ARENA_ROOM_MOVEMENT_PERCENT",
        0,
        100,
        0
    );
    config.authority.roomRollout.dashPercent = startupSetting(
        "ARENA_ROOM_DASH_PERCENT", 0, 100, 0
    );'''))
edit('tools/runtime/RunServices.py',
    ('              "ARENA_ROOM_MOVEMENT_PERCENT": 100,',
     '              "ARENA_ROOM_MOVEMENT_PERCENT": 100,\n              "ARENA_ROOM_DASH_PERCENT": 100,'),
    ('                    "ARENA_ROOM_MOVEMENT_PERCENT": 0,',
     '                    "ARENA_ROOM_MOVEMENT_PERCENT": 0,\n                    "ARENA_ROOM_DASH_PERCENT": 0,'))
