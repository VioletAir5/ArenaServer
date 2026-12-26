from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/architecture/BoundaryContractTest.py')
s=p.read_text()
s=s.replace("'match.save_result','match.get','settlement.get','lobby.execute','lobby.detach','lobby.heartbeat'},", "'match.save_result','match.get','settlement.get','lobby.execute','lobby.detach','lobby.heartbeat',\n        'room.migration.start','room.migration.status','room.create','room.stage','room.activate',\n        'room.execute','room.freeze','room.retire'},",1)
s=s.replace("'match.get','settlement.get','health.ready','lobby.execute','lobby.detach','lobby.heartbeat'},", "'match.get','settlement.get','health.ready','lobby.execute','lobby.detach','lobby.heartbeat',\n           'room.create','room.stage','room.activate','room.execute','room.freeze','room.retire'},",1)
s=s.replace("'lobby/health.ready','lobby/lobby.execute','lobby/lobby.detach','lobby/lobby.heartbeat'},", "'lobby/health.ready','lobby/lobby.execute','lobby/lobby.detach','lobby/lobby.heartbeat',\n              'lobby/room.migration.start','lobby/room.migration.status',\n              'room/health.ready','room/room.create','room/room.stage','room/room.activate',\n              'room/room.execute','room/room.freeze','room/room.retire'},",1)
s=s.replace('current_production_sources_and_thirteen_qualified_rpc_contracts','current_production_sources_and_twenty_two_qualified_rpc_contracts')
anchor="""    report = dict(passed=True, scope='normal source boundary and executable contract acceptance',"""
assert anchor in s
new=r'''    def native_room_change(tree, old, new, file='services/room/worker/src/RoomWorker.cpp'):
        path = tree/file
        value = path.read_text()
        check(old in value, f'native Room fixture no longer matches actual source: {old}')
        path.write_text(value.replace(old, new, 1))

    def room_contract_change(tree, method, **changes):
        path = tree/'services/room/contract.json'
        value = json.loads(path.read_text())
        row = next(item for item in value['methods'] if item['name'] == method)
        row.update(changes)
        text(path, json.dumps(value))

    mutation('native_shared_handler_cannot_parse_into_a_different_output_type',
        lambda tree: native_room_change(tree, 'Message value;', 'pb::StageRequest value;'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_cannot_return_an_unparsed_output',
        lambda tree: native_room_change(tree,
            'job.request.payload(),\n            value', 'job.request.payload(),\n            other'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_fake_parse_helper_is_not_trusted_by_name',
        lambda tree: native_room_change(tree,
            'auto parsed = wire::parseMessage(\n            job.request.payload(),',
            'auto parsed = wire::fakeParseMessage(\n            job.request.payload(),'),
        'contract_registration_dynamic')
    mutation('native_strict_parser_canonical_check_cannot_be_removed',
        lambda tree: native_room_change(tree, 'temporary->SerializeAsString() == bytes', 'true',
            'services/room/worker/src/RoomWire.cpp'), 'contract_registration_dynamic')
    mutation('native_strict_parser_cannot_ignore_unknown_fields',
        lambda tree: native_room_change(tree, 'input.ConsumedEntireMessage() && known(*temporary)',
            'input.ConsumedEntireMessage()', 'services/room/worker/src/RoomWire.cpp'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_binding_cannot_be_mutated',
        lambda tree: native_room_change(tree, 'handlers.emplace("room.create", roomHandler);',
            'roomHandler = [](auto, auto, auto) { return Server::Cancellation{}; };\n'
            '        handlers.emplace("room.create", roomHandler);'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_alias_cannot_escape_the_closed_map',
        lambda tree: native_room_change(tree, 'handlers.emplace("room.create", roomHandler);',
            'auto escapedHandler = roomHandler;\n        handlers.emplace("room.create", roomHandler);'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_requires_a_known_finite_method',
        lambda tree: native_room_change(tree, 'handlers.emplace("room.create", roomHandler);',
            'handlers.emplace("room.unknown", roomHandler);\n        handlers.emplace("room.create", roomHandler);'),
        'contract_registration_dynamic')
    mutation('native_shared_handler_cannot_modify_the_forwarded_request',
        lambda tree: native_room_change(tree, 'return self->admit(',
            'request.set_method("room.create");\n                return self->admit('),
        'contract_registration_dynamic')
    mutation('native_pump_dynamic_method_branch_fails_closed',
        lambda tree: native_room_change(tree, 'method == "room.create"', 'method == dynamicMethod'),
        'contract_registration_dynamic')
    mutation('native_pump_branch_wrong_payload_is_not_hidden_by_other_handlers',
        lambda tree: native_room_change(tree, 'parse<pb::CreateRequest>(*job)', 'parse<pb::StageRequest>(*job)'),
        'contract_registration')
    mutation('native_room_contract_payload_matches_its_specific_dispatch_branch',
        lambda tree: room_contract_change(tree, 'room.create', request='arena.room.StageRequest'),
        'contract_registration')
    mutation('native_room_contract_reply_cannot_use_another_branch_reply',
        lambda tree: room_contract_change(tree, 'room.create', response='arena.room.ExecuteReply'),
        'contract_response')
    mutation('native_worker_response_serializer_must_use_its_message_parameter',
        lambda tree: native_room_change(tree, 'wire::serializeMessage(message)',
            'wire::serializeMessage(pb::HealthReply{})'), 'contract_registration_dynamic')
    mutation('native_worker_receipt_return_type_must_match_returned_value',
        lambda tree: native_room_change(tree, 'pb::CacheReceipt receipt(', 'pb::HealthReply receipt('),
        'contract_registration_dynamic')
    mutation('native_make_unique_listener_must_consume_the_actual_map',
        lambda tree: native_room_change(tree, 'std::move(handlers)', 'Server::Handlers{}'),
        'contract_registration_dynamic')

    def named_handler_decoy(tree):
        path = tree/'services/room/worker/src/RoomWorker.cpp'
        value = path.read_text()
        begin = value.index('        auto roomHandler =')
        brace = value.index('{', begin)
        end = module._balanced_end(module._cpp(value), brace, '{', '}') + 2
        path.write_text(value[:begin] + 'const char* decoy = R"ROOM(' + value[begin:end] + ')ROOM";\n' + value[end:])
    mutation('native_named_handler_inside_a_raw_string_is_not_a_real_binding',
             named_handler_decoy, 'contract_registration_dynamic')
    mutation('native_lobby_strict_parser_must_parse_its_declared_output',
        lambda tree: native_room_change(tree, 'arena::lobby::MigrationRequest typed;',
            'arena::lobby::MigrationStatusRequest typed;', 'services/lobby/app/main.cpp'),
        'contract_registration')
    mutation('native_lobby_fake_strict_parser_is_not_attributed_to_real_helper',
        lambda tree: native_room_change(tree, 'service::room::wire::parseMessage(',
            'service::room::wire::fakeParseMessage(', 'services/lobby/app/main.cpp'),
        'contract_registration')
    mutation('native_make_unique_service_cannot_omit_its_contract',
        lambda tree: text(tree/'services/lobby/app/Uncatalogued.cpp',
            'void bind() { Server::Handlers handlers; '
            'handlers.emplace("lobby.extra", [](auto, auto, auto) {}); '
            'auto server = std::make_unique<Server>(executor, config, std::move(handlers)); }\n'),
        'contract_native_undeclared')

'''
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Updated 22 qualified contracts and added finite-dispatch negative mutations')