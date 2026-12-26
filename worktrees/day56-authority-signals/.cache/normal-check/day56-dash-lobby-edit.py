exec(open('.cache/normal-check/day56-dash-core-edit.py').read().split("\nedit('services/room/include")[0])

edit('services/lobby/include/lobby/LobbyAuthority.h',
    ('        std::chrono::milliseconds transportLease{0};\n    };\n    /** @brief Selects the durable receipt',
     '''        std::chrono::milliseconds transportLease{0};
        /// Original dash intent on Input commands.
        bool dash{false};
    };
    /** @brief Selects the durable receipt'''))

edit('services/lobby/src/LobbyService.cpp',
    ('            case wire::ROOM_INPUT_MOVEMENT_LIMIT:\n',
     '''            case wire::ROOM_INPUT_MOVEMENT_LIMIT:
            case wire::ROOM_INPUT_DASH_COOLDOWN:
            case wire::ROOM_INPUT_DASH_DEPLETED:
'''),
    ('        intent.dy = value.dy();', '        intent.dy = value.dy();\n        intent.dash = value.dash();'))

edit('services/lobby/src/RoomIngress.cpp',
    ('        command.dy = ingress.dy;', '        command.dy = ingress.dy;\n        command.dash = ingress.dash;'))

edit('services/lobby/src/AuthorityCodec.cpp',
    ('    w->set_movement_burst(v.movementBurst);\n}\nroom::ActorConfig',
     '    w->set_movement_burst(v.movementBurst);\n    w->set_dash_enabled(v.dashEnabled);\n}\nroom::ActorConfig'),
    ('        w.movement_burst()};\n}\nvoid encode(const room::Member', '        w.movement_burst(),\n        w.dash_enabled()};\n}\nvoid encode(const room::Member'),
    ('    w->set_dy(v.dy);', '    w->set_dy(v.dy);\n    w->set_dash(v.dash);'),
    ('return {decode(w.member(), budget), w.sequence(), w.dx(), w.dy()};',
     'return {decode(w.member(), budget), w.sequence(), w.dx(), w.dy(), w.dash()};'),
    ('    w->set_movement_credits(v.movementCredits);',
     '''    w->set_movement_credits(v.movementCredits);
    w->set_last_dash_tick(v.lastDashTick);
    w->set_dash_uses(v.dashUses);
    w->set_last_dash(v.lastDash);'''),
    ('        w.movement_credits()};',
     '        w.movement_credits(),\n        w.last_dash_tick(),\n        w.dash_uses(),\n        w.last_dash()};'),
    ('    w->set_movement_burst(v.movementBurst);\n    budget.collection',
     '    w->set_movement_burst(v.movementBurst);\n    w->set_dash_enabled(v.dashEnabled);\n    budget.collection'),
    ('        w.movement_burst()};\n    budget.collection',
     '        w.movement_burst(),\n        w.dash_enabled()};\n    budget.collection'),
    ('               a.dy\n', '               a.dy,\n               a.dash\n'),
    ('                   b.dy\n', '                   b.dy,\n                   b.dash\n'))

edit('services/lobby/src/ReplayArchiveDetail.h',
    ('        checkpoint.movementBurst != config.movementBurst ||',
     '''        checkpoint.movementBurst != config.movementBurst ||
        checkpoint.dashEnabled != config.dashEnabled ||
        (config.dashEnabled &&
         config.movementBurst < service::room::ActorConfig::dashDistance) ||'''))

edit('services/lobby/src/Protocol.cpp',
    ('    member.set_movement_credits(player.movementCredits);',
     '''    member.set_movement_credits(player.movementCredits);
    member.set_last_dash_tick(player.lastDashTick);
    member.set_dash_uses(player.dashUses);
    member.set_last_dash(player.lastDash);'''),
    ('            snapshot.movementBurst\n', '            snapshot.movementBurst, snapshot.dashEnabled\n'),
    ('    response.set_movement_burst(snapshot.movementBurst);',
     '    response.set_movement_burst(snapshot.movementBurst);\n    response.set_dash_enabled(snapshot.dashEnabled);'),
    ('        return arena::protocol::ROOM_INPUT_MOVEMENT_LIMIT;',
     '''        return arena::protocol::ROOM_INPUT_MOVEMENT_LIMIT;
    case Status::DashCooldown:
        return arena::protocol::ROOM_INPUT_DASH_COOLDOWN;
    case Status::DashDepleted:
        return arena::protocol::ROOM_INPUT_DASH_DEPLETED;'''))

edit('services/lobby/src/RoomSnapshotSync.cpp',
    ('        player.movement_credits()};',
     '        player.movement_credits(),\n        player.last_dash_tick(),\n        player.dash_uses(),\n        player.last_dash()};'),
    ('            room::RoomActor::checksumVersionFor(state.movement_burst()) ||',
     '            room::RoomActor::checksumVersionFor(state.movement_burst(), state.dash_enabled()) ||'),
    ('        state.movement_burst()};', '        state.movement_burst(),\n        state.dash_enabled()};'),
    ('             player.movement_credits()}', '             player.movement_credits(),\n             player.last_dash_tick(),\n             player.dash_uses(),\n             player.last_dash()}'),
    ('        config.movementBurst = state.movement_burst();', '        config.movementBurst = state.movement_burst();\n        config.dashEnabled = state.dash_enabled();'),
    ('    next.set_movement_burst(base.movement_burst());', '    next.set_movement_burst(base.movement_burst());\n    next.set_dash_enabled(base.dash_enabled());'),
    ('            base.movement_burst() == full.full().movement_burst() &&',
     '            base.movement_burst() == full.full().movement_burst() &&\n            base.dash_enabled() == full.full().dash_enabled() &&'))

edit('services/lobby/include/lobby/RoomInputSignals.h',
    ('        MovementLimit,\n', '        MovementLimit,\n        DashCooldown,\n        DashDepleted,\n'))
edit('services/lobby/src/RoomInputSignals.cpp',
    ('    case wire::ROOM_INPUT_MOVEMENT_LIMIT:', '''    case wire::ROOM_INPUT_DASH_COOLDOWN:
        record(Reason::DashCooldown);
        return;
    case wire::ROOM_INPUT_DASH_DEPLETED:
        record(Reason::DashDepleted);
        return;
    case wire::ROOM_INPUT_MOVEMENT_LIMIT:'''),
    ('std::array<std::string_view, 6>', 'std::array<std::string_view, 8>'),
    ('        "movement_limit"};', '        "movement_limit",\n        "dash_cooldown",\n        "dash_depleted"};'))
