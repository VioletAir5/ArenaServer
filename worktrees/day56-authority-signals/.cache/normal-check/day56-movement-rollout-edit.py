exec(open('.cache/normal-check/day56-movement-core-edit.py').read().split("\nedit('services/room/include")[0])

edit('services/lobby/include/lobby/LobbyAuthority.h',
    ('        RoomServiceConfig rooms;\n        RoomDirectoryLimits directoryLimits;',
     '''        RoomServiceConfig rooms;
        /// Share of newly reserved room incarnations using tick credit.
        std::uint32_t roomMovementPercent{0};
        RoomDirectoryLimits directoryLimits;'''),
    ('class LobbyAuthority final\n{', '''class LobbyAuthority final
{'''))
p = Path('services/lobby/include/lobby/LobbyAuthority.h')
s = p.read_text()
i = s.index('    struct Config\n')
p.write_text(s[:i] + '''    /** @brief Selects a deterministic cohort from the server-assigned
     * incarnation and returns its saved movement capacity. */
    static std::uint32_t roomMovementBurst(
        std::uint64_t incarnation, std::uint32_t percent
    ) noexcept;

''' + s[i:])

edit('services/lobby/proto/authority_meta.proto',
    ('  string second_join_traceparent = 9;\n',
     '  string second_join_traceparent = 9;\n  uint32 movement_burst = 10;\n'))

edit('services/lobby/src/LobbyAuthority.cpp',
    ('            pending.deadline_nanos() <= 0 ||',
     '''            pending.deadline_nanos() <= 0 ||
            pending.movement_burst() > room::ActorConfig::maxMovementBurst ||
            (stagedManual && live->second->policy.actor.movementBurst !=
                                 pending.movement_burst()) ||'''),
    ('            pending->set_match_id(room->matchId);',
     '''            pending->set_match_id(room->matchId);
            pending->set_movement_burst(roomMovementBurst(
                pending->incarnation(), config.roomMovementPercent
            ));'''),
    ('                        !route ||\n                        route->matchJoinTraces[0]',
     '''                        !route ||
                        image->policy.actor.movementBurst !=
                            reservation->movement_burst() ||
                        route->matchJoinTraces[0]'''),
    ('LobbyAuthority::LobbyAuthority(\n',
     '''std::uint32_t LobbyAuthority::roomMovementBurst(
    std::uint64_t incarnation, std::uint32_t percent
) noexcept
{
    // Multiplying within the bucket range spreads adjacent rooms
    // across the cohort. Seven steps cover 300 ms plus the current tick.
    constexpr std::uint32_t burst = 7;
    return ((incarnation % 100) * 61) % 100 < percent ? burst : 0;
}

LobbyAuthority::LobbyAuthority(
'''),
    ('        !config.maxReceipts ||\n        config.maxPending',
     '        !config.maxReceipts || config.roomMovementPercent > 100 ||\n        config.maxPending'))

edit('services/lobby/src/LobbyService.cpp',
    ('    const auto maxRooms = config.authority.rooms.maxRooms;\n    struct AdmissionValue',
     '''    const auto maxRooms = config.authority.rooms.maxRooms;
    const auto movementPercent = config.authority.roomMovementPercent;
    struct AdmissionValue'''),
    ('        [job, lease, limits, admitted, maxRooms](',
     '        [job, lease, limits, admitted, maxRooms, movementPercent]('),
    ('                        reservation->set_match_id(0);',
     '''                        reservation->set_match_id(0);
                        reservation->set_movement_burst(
                            LobbyAuthority::roomMovementBurst(
                                reservation->incarnation(), movementPercent
                            )
                        );'''))

edit('services/lobby/src/RoomCoordinator.cpp',
    ('        auto policy = rw::packPolicy(config.policy);',
     '''        auto selectedPolicy = config.policy;
        selectedPolicy.actor.movementBurst = reservation.movement_burst();
        auto policy = rw::packPolicy(selectedPolicy);'''))

edit('services/lobby/app/main.cpp',
    ('    config.authority.rooms.battleDurationTicks = setting(',
     '''    config.authority.roomMovementPercent = startupSetting(
        "ARENA_ROOM_MOVEMENT_PERCENT", 0, 100, 0
    );
    config.authority.rooms.battleDurationTicks = setting('''))

edit('tools/runtime/RunServices.py',
    ('              "ARENA_BATTLE_TICKS": 1000000,',
     '              "ARENA_ROOM_MOVEMENT_PERCENT": 100,\n              "ARENA_BATTLE_TICKS": 1000000,'),
    ('NUMERIC_MINIMUMS = {"ARENA_ROOM_COMPUTE_THREADS": 2,',
     'NUMERIC_MINIMUMS = {"ARENA_ROOM_COMPUTE_THREADS": 2,\n                    "ARENA_ROOM_MOVEMENT_PERCENT": 0,'))
