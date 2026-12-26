exec(open('.cache/normal-check/day56-dash-core-edit.py').read().split("\nedit('services/room/include")[0])

edit('shared/proto/room.proto',
    ('    uint32 movement_credits = 8;\n', '''    uint32 movement_credits = 8;
    uint64 last_dash_tick = 9;
    uint32 dash_uses = 10;
    bool last_dash = 11;
'''),
    ('    uint32 movement_burst = 5;\n', '    uint32 movement_burst = 5;\n    bool dash_enabled = 6;\n'),
    ('    uint32 movement_burst = 6;\n', '    uint32 movement_burst = 6;\n    bool dash_enabled = 7;\n'),
    ('    bool committed = 10;\n', '    bool committed = 10;\n    bool dash = 11;\n'),
    ('    sint32 dy = 4;\n', '    sint32 dy = 4;\n    bool dash = 5;\n'),
    ('    MOVEMENT_LIMIT = 7;\n', '    MOVEMENT_LIMIT = 7;\n    DASH_COOLDOWN = 8;\n    DASH_DEPLETED = 9;\n'))

edit('services/lobby/proto/lobby_state.proto',
    ('    uint32 movement_credits = 8;\n', '''    uint32 movement_credits = 8;
    uint64 last_dash_tick = 9;
    uint32 dash_uses = 10;
    bool last_dash = 11;
'''),
    ('    uint32 movement_burst = 5;\n', '    uint32 movement_burst = 5;\n    bool dash_enabled = 6;\n'),
    ('    uint32 movement_burst = 6;\n', '    uint32 movement_burst = 6;\n    bool dash_enabled = 7;\n'),
    ('    sint32 dy = 4;\n', '    sint32 dy = 4;\n    bool dash = 5;\n'))

edit('shared/proto/envelope.proto',
    ('  ROOM_INPUT_MOVEMENT_LIMIT = 8;\n', '  ROOM_INPUT_MOVEMENT_LIMIT = 8;\n  ROOM_INPUT_DASH_COOLDOWN = 9;\n  ROOM_INPUT_DASH_DEPLETED = 10;\n'),
    ('  uint32 movement_credits = 10;\n', '''  uint32 movement_credits = 10;
  uint64 last_dash_tick = 11;
  uint32 dash_uses = 12;
  bool last_dash = 13;
'''),
    ('  uint32 movement_burst = 8;\n', '  uint32 movement_burst = 8;\n  bool dash_enabled = 9;\n'),
    ('  sint32 dy = 5;\n', '''  sint32 dy = 5;
  // Ability intent only. The server owns eligibility, cost and cooldown.
  bool dash = 6;
'''))

edit('services/room/worker/src/RoomWire.cpp',
    ('    p.set_movement_credits(v.movementCredits);', '''    p.set_movement_credits(v.movementCredits);
    p.set_last_dash_tick(v.lastDashTick);
    p.set_dash_uses(v.dashUses);
    p.set_last_dash(v.lastDash);'''),
    ('        p.movement_credits()', '''        p.movement_credits(),
        p.last_dash_tick(),
        p.dash_uses(),
        p.last_dash()'''),
    ('    a.set_movement_burst(v.actor.movementBurst);', '    a.set_movement_burst(v.actor.movementBurst);\n    a.set_dash_enabled(v.actor.dashEnabled);'),
    ('         a.movement_burst()},', '         a.movement_burst(),\n         a.dash_enabled()},'),
    ('    p.set_movement_burst(v.movementBurst);', '    p.set_movement_burst(v.movementBurst);\n    p.set_dash_enabled(v.dashEnabled);'),
    ('        p.movement_burst()};', '        p.movement_burst(),\n        p.dash_enabled()};'),
    ('    p.set_committed(v.committed);', '    p.set_committed(v.committed);\n    p.set_dash(v.dash);'),
    ('    v.committed = p.committed();', '    v.committed = p.committed();\n    v.dash = p.dash();'),
    ('        v.dy\n    );', '        v.dy,\n        v.dash\n    );'),
    ('                q.set_dy(i.dy);', '                q.set_dy(i.dy);\n                q.set_dash(i.dash);'),
    ('                    {take(i.member()), i.sequence(), i.dx(), i.dy()}', '                    {take(i.member()), i.sequence(), i.dx(), i.dy(), i.dash()}'),
    ('            c->set_movement_burst(v.config.movementBurst);', '            c->set_movement_burst(v.config.movementBurst);\n            c->set_dash_enabled(v.config.dashEnabled);'),
    ('                 p.config().movement_burst()},', '                 p.config().movement_burst(),\n                 p.config().dash_enabled()},'))
