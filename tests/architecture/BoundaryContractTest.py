#!/usr/bin/env python3
"""Exercise architecture boundaries against current sources and isolated violations."""
import argparse
import importlib.util
import json
import re
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository-root', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--linter', type=Path)
    parser.add_argument('--contract', type=Path)
    parser.add_argument('--policy', type=Path)
    parser.add_argument('--shard-index', type=int, default=0,
                        help='zero-based full-source mutation shard index')
    parser.add_argument('--shard-count', type=int, default=1,
                        help='full-source mutation shard count; default runs every case')
    args = parser.parse_args()
    if args.shard_count < 1 or not 0 <= args.shard_index < args.shard_count:
        parser.error('shard count must be positive and index must be within that count')
    root = args.repository_root.resolve()
    linter = args.linter or root/'tools/architecture/boundary_lint.py'
    contract = args.contract or root/'services/storage/contract.json'
    policy = args.policy or root/'tools/architecture/boundary_policy.json'
    spec = importlib.util.spec_from_file_location('arena_boundary', linter)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    cases = []
    full_case_order = []
    started = time.monotonic()

    def check(value, message):
        if not value:
            raise AssertionError(message)

    def text(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding='utf-8')

    def contract_change(tree, edit):
        path = tree/'services/storage/contract.json'
        value = json.loads(path.read_text())
        edit(value)
        text(path, json.dumps(value))

    baseline = module.analyze(root, contract, policy)
    check(baseline['passed'], str(baseline['issues']))
    check(set(baseline['contracts']['declared']) == {
        'account.find','player.get','auth.authenticate','health.ready','match.allocate_ids',
        'match.save_result','match.get','settlement.get','lobby.execute','lobby.detach','lobby.heartbeat',
        'room.migration.start','room.migration.status','room.create','room.stage','room.activate',
        'room.execute','room.freeze','room.retire',
        'lobby.normal_ack.arm','lobby.normal_ack.status','lobby.normal_ack.stop','lobby.hot_offer.status',
        'lobby.activity.status','lobby.activity.approve','lobby.activity.execute'},
        'actual service method contract set changed')
    check(baseline['contracts']['declared'] == baseline['contracts']['registered'],
          'a declared method is missing an actual dispatch registration')
    check(all(not cycles for cycles in baseline['cycles'].values()), 'baseline dependency cycle')
    check({entry['method'] for entry in baseline['contracts']['native_and_python_calls']} ==
          {'account.find','player.get','auth.authenticate','match.allocate_ids','match.save_result',
           'match.get','settlement.get','health.ready','lobby.execute','lobby.detach','lobby.heartbeat',
           'room.create','room.stage','room.activate','room.execute','room.freeze','room.retire'},
          'current native method coverage must follow real source calls')
    check(baseline['contracts']['qualified_declared'] == baseline['contracts']['qualified_registered']
          and set(baseline['contracts']['qualified_declared']) == {
              'storage/health.ready','storage/account.find','storage/player.get','storage/match.allocate_ids',
              'storage/match.save_result','storage/match.get','storage/settlement.get',
              'auth/health.ready','auth/auth.authenticate',
              'lobby/health.ready','lobby/lobby.execute','lobby/lobby.detach','lobby/lobby.heartbeat',
              'lobby/room.migration.start','lobby/room.migration.status',
              'lobby/lobby.normal_ack.arm','lobby/lobby.normal_ack.status',
              'lobby/lobby.normal_ack.stop','lobby/lobby.hot_offer.status',
              'lobby/lobby.activity.status','lobby/lobby.activity.approve','lobby/lobby.activity.execute',
              'room/health.ready','room/room.create','room/room.stage','room/room.activate',
              'room/room.execute','room/room.freeze','room/room.retire'},
          'service-qualified registrations must include every real service health and business handler')
    check({'auth/auth.authenticate','auth/health.ready','storage/health.ready','lobby/health.ready'} <=
          set(baseline['contracts']['qualified_declared']), 'native listener coverage missing')
    messages, _ = module._proto((root/'shared/proto/auth.proto').read_text())
    check(messages['AuthenticateRequest']['proposed_epoch'] == ('uint64', 1)
          and messages['AuthenticateRequest']['credential_kind'] == ('CredentialKind', 2),
          'nested enum must not hide its enclosing message fields')
    cases.append(dict(name='current_production_sources_and_qualified_rpc_contracts', passed=True))
    worker_source = (root/'services/room/worker/src/RoomWorker.cpp').read_text()
    cache_before = module._cpp_function.cache_info()
    original_compute = module._cpp_function(worker_source, 'compute')
    check(module._cpp_function(worker_source, 'compute') == original_compute,
          'an exact source cache hit changed its immutable function evidence')
    changed_source = worker_source.replace('pb::ExecuteReply reply;', 'pb::AlteredReply reply;', 1)
    check(len(changed_source) == len(worker_source) and changed_source != worker_source,
          'lexical cache fixture must change bytes without changing source length')
    changed_compute = module._cpp_function(changed_source, 'compute')
    cache_after = module._cpp_function.cache_info()
    check(changed_compute != original_compute and cache_after.hits > cache_before.hits
          and cache_after.misses > cache_before.misses and cache_after.maxsize == 128,
          'bounded lexical cache must miss when the actual source bytes change')
    sample = ('int live; /* outside */\n'
              'auto raw = R"TAG(/* raw */ // raw function())TAG";\n'
              'const char* quoted = "// literal";')
    cleaned, masked = module._cpp(sample), module._cpp_code(sample)
    check(len(cleaned) == len(sample) == len(masked)
          and 'outside' not in cleaned and '/* raw */' in cleaned
          and 'function()' not in masked and '// literal' not in masked
          and [i for i, c in enumerate(sample) if c == '\n'] ==
              [i for i, c in enumerate(masked) if c == '\n'],
          'cache routing must preserve raw-string/comment masks and offsets')
    large = sample + ' ' * (4096 - len(sample))
    module._cpp(large)
    module._cpp_code(large)
    cpp_before, code_before = module._cpp.cache_info(), module._cpp_code.cache_info()
    for index in range(129):
        fragment = f'int token_{index}; /* small */'
        module._cpp(fragment)
        module._cpp_code(fragment)
    boundary_small = sample + ' ' * (4095 - len(sample))
    module._cpp(boundary_small)
    module._cpp_code(boundary_small)
    check(module._cpp.cache_info() == cpp_before
          and module._cpp_code.cache_info() == code_before,
          'small lexical fragments must bypass the bounded large-source LRU')
    check(module._cpp(large) == cleaned + ' ' * (4096 - len(sample))
          and module._cpp_code(large) == masked + ' ' * (4096 - len(sample))
          and module._cpp.cache_info().hits == cpp_before.hits + 1
          and module._cpp_code.cache_info().hits == code_before.hits + 1,
          'small fragment churn evicted the large source or changed its masks')
    literal_source = 'const char* value = "literal A";'
    literal_source += ' ' * (4096 - len(literal_source))
    literal_changed = literal_source.replace('literal A', 'literal B', 1)
    check(len(literal_changed) == len(literal_source), 'literal identity fixture changed length')
    literal_eval = module.ast.literal_eval
    literal_calls = 0

    def observed_literal_eval(value):
        nonlocal literal_calls
        literal_calls += 1
        return literal_eval(value)

    module.ast.literal_eval = observed_literal_eval
    try:
        first_literals = module._strings(literal_source)
        second_literals = module._strings(literal_source)
        check(next(first_literals) == ('literal A', 1), 'wrong first literal')
        first_calls = literal_calls
        check(first_calls == 1 and next(second_literals) == ('literal A', 1)
              and literal_calls == first_calls,
              'repeated large-source literal scan must reuse immutable lexical facts')
        check(tuple(first_literals) == tuple(second_literals) == (),
              'literal callers must own independent iterators')
        check(tuple(module._strings(literal_changed)) == (('literal B', 1),)
              and literal_calls == first_calls + 1,
              'equal-length changed literal bytes reused stale lexical facts')
    finally:
        module.ast.literal_eval = literal_eval
    check(tuple(module._strings(large)) ==
          (('/* raw */ // raw function()', 2), ('// literal', 3)),
          'literal cache changed raw strings, comments or source line evidence')
    literal_before = module._strings.cache_info()
    for index in range(129):
        tuple(module._strings(f'int short_literal_{index};'))
    check(module._strings.cache_info() == literal_before
          and module._strings.cache_info().maxsize == 128,
          'small literal fragments must bypass the bounded large-source cache')
    cases.append(dict(name='lexical_cache_keeps_exact_source_identity', passed=True,
                      cache_before=cache_before._asdict(), cache_after=cache_after._asdict(),
                      source_cache=module._cpp.cache_info()._asdict(),
                      code_cache=module._cpp_code.cache_info()._asdict()))

    def mutation(name, mutate, code):
        check(name not in full_case_order, f'duplicate full-source mutation name: {name}')
        ordinal = len(full_case_order)
        full_case_order.append(name)
        if ordinal % args.shard_count != args.shard_index:
            return
        with tempfile.TemporaryDirectory(prefix='arena-boundary-') as directory:
            tree = Path(directory)
            for source in ('services', 'shared', 'domain'):
                shutil.copytree(root/source, tree/source,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            shutil.copyfile(root/'CMakeLists.txt', tree/'CMakeLists.txt')
            text(tree/'services/storage/contract.json', contract.read_text(encoding='utf-8-sig'))
            policy_copy = tree/'tools/architecture/boundary_policy.json'
            text(policy_copy, policy.read_text(encoding='utf-8-sig'))
            mutate(tree)
            result = module.analyze(tree)
            codes = {item['code'] for item in result['issues']}
            check(not result['passed'] and code in codes,
                  f'{name}: expected {code}, got {result["issues"]}')
            cases.append(dict(name=name, passed=True, scope='full source analyze', expected_rejection=code,
                              diagnostics=result['issues'], cycles=result['cycles']))

    def room_function_change(tree, function, pattern, replacement):
        path = tree/'services/room/worker/src/RoomWorker.cpp'
        value = path.read_text()
        found = module._cpp_function(module._cpp(value), function)
        check(found, f'Room function fixture is no longer unique: {function}')
        brace = value.index('{', found[2])
        end = module._balanced_end(module._cpp(value), brace, '{', '}')
        body, count = re.subn(pattern, replacement, value[brace + 1:end], count=1)
        check(count == 1, f'Room function fixture no longer matches {function}: {pattern}')
        path.write_text(value[:brace + 1] + body + value[end:])

    def room_shape_mutation(name, mutate, code):
        # These added unit cases exercise the exact native registration seam;
        # the existing full-source cases still prove analyze() integration.
        check(code == 'contract_registration_dynamic', 'wrong Room unit diagnostic category')
        worker_path = 'services/room/worker/src/RoomWorker.cpp'
        wire_path = 'services/room/worker/src/RoomWire.cpp'
        with tempfile.TemporaryDirectory(prefix='arena-room-boundary-') as directory:
            tree = Path(directory)
            originals = {path: (root/path).read_text() for path in (worker_path, wire_path)}
            for path, value in originals.items():
                text(tree/path, value)
            mutate(tree)
            sources = {path: (tree/path).read_text() for path in originals}
            check(sources[worker_path] != originals[worker_path]
                  and sources[wire_path] == originals[wire_path]
                  and module._strict_room_wire(sources),
                  f'{name}: unit must mutate the actual Worker while retaining the real strict codec')
            registered, handlers, problems = module._native_registrations(sources[worker_path], sources)
            check(len(problems) == 7 and all(message ==
                'unsupported native shared-handler dispatch or strict codec dataflow'
                for _, message in problems), f'{name}: wrong finite dispatch diagnostics: {problems}')
            check(set(registered) == {'health.ready'} and set(handlers) == {'health.ready'}
                  and handlers['health.ready'][2] is None,
                  f'{name}: unsupported shared path accepted a business method or a typed health reply')
            cases.append(dict(name=name, passed=True, scope='native registration source unit',
                              expected_rejection=code, diagnostics=problems,
                              registered_methods=sorted(registered), typed_health_reply=False))

    room_shape_mutation('native_control_consumer_must_use_the_job_popped_from_its_queue',
        lambda tree: room_function_change(tree, 'pumpControl',
            r'auto job = std::move\(queue.front\(\)\);', 'auto job = replacementJob;'),
        'contract_registration_dynamic')
    room_shape_mutation('native_execute_admission_requires_its_exact_literal_branch',
        lambda tree: room_function_change(tree, 'admit', '"room.execute"', '"room.stage"'),
        'contract_registration_dynamic')
    room_shape_mutation('native_execute_admission_cannot_use_a_fake_parser',
        lambda tree: room_function_change(tree, 'admit',
            r'wire::parseMessage\(', 'wire::fakeParseMessage('),
        'contract_registration_dynamic')
    room_shape_mutation('native_execute_admission_cannot_parse_into_an_unused_output',
        lambda tree: room_function_change(tree, 'admit',
            r'job->request.payload\(\),\s*request', 'job->request.payload(), unused'),
        'contract_registration_dynamic')
    room_shape_mutation('native_control_lane_cannot_succeed_before_its_typed_handler',
        lambda tree: room_function_change(tree, 'admit',
            r'else\s*self->queue.push_back\(job\);',
            'else self->finish(job, arena::rpc::OK, false);'),
        'contract_registration_dynamic')
    room_shape_mutation('native_mailbox_must_forward_the_admitted_job',
        lambda tree: room_function_change(tree, 'admit',
            r'mailbox.push_back\(job\)', 'mailbox.push_back(replacementJob)'),
        'contract_registration_dynamic')
    room_shape_mutation('native_cpu_dispatch_cannot_substitute_another_job',
        lambda tree: room_function_change(tree, 'pump',
            r'compute\(\s*job,\s*identity\s*\)', 'compute(replacementJob, identity)'),
        'contract_registration_dynamic')
    room_shape_mutation('native_prepared_completion_must_capture_the_dispatched_job',
        lambda tree: room_function_change(tree, 'prepareCompletion',
            r'completeComputation\(job\)', 'completeComputation(replacementJob)'),
        'contract_registration_dynamic')
    room_shape_mutation('native_cpu_parser_cannot_trust_a_helper_name',
        lambda tree: room_function_change(tree, 'compute',
            r'wire::parseMessage\(', 'wire::fakeParseMessage('),
        'contract_registration_dynamic')
    room_shape_mutation('native_cpu_parser_cannot_fill_an_unused_message',
        lambda tree: room_function_change(tree, 'compute',
            r'job->request.payload\(\), request', 'job->request.payload(), unused'),
        'contract_registration_dynamic')
    room_shape_mutation('native_cpu_parser_cannot_ignore_its_failure',
        lambda tree: room_function_change(tree, 'compute',
            r'check\(\s*bool\(wire::parseMessage\(job->request.payload\(\), request\)\s*\)\s*\);',
            '(void)wire::parseMessage(job->request.payload(), request);'),
        'contract_registration_dynamic')
    mutation('native_cpu_reply_must_match_the_execute_contract',
        lambda tree: room_function_change(tree, 'compute',
            r'pb::ExecuteReply reply;', 'pb::HealthReply reply;'),
        'contract_response')
    room_shape_mutation('native_cpu_reply_must_use_the_verified_serializer',
        lambda tree: room_function_change(tree, 'compute',
            r'return response\(\*job, reply\);', 'return fakeResponse(*job, reply);'),
        'contract_registration_dynamic')
    room_shape_mutation('native_completion_cannot_return_another_job_response',
        lambda tree: room_function_change(tree, 'completeComputation',
            r'std::move\(job->computation->response\)', 'std::move(replacementJob->computation->response)'),
        'contract_registration_dynamic')
    room_shape_mutation('native_admitted_frame_cannot_be_aliased_for_mutation',
        lambda tree: room_function_change(tree, 'qualify',
            r'check\(journal->stats\(\).accepting, arena::rpc::UNAVAILABLE\);',
            'check(journal->stats().accepting, arena::rpc::UNAVAILABLE); auto& mutableFrame = job->request;'),
        'contract_registration_dynamic')


    mutation('lobby_includes_room_private_implementation',
        lambda tree: text(tree/'services/lobby/src/Bad.cpp',
                          '#include "../../room/src/RoomActor.cpp"\n'), 'private_implementation')
    mutation('auth_directly_reads_player_table',
        lambda tree: text(tree/'services/auth/Bad.py',
                          'def read(connection):\n    return connection.execute("SELECT player_id FROM arena.player")\n'),
        'sql_boundary')
    mutation('auth_imports_storage_repository',
        lambda tree: text(tree/'services/auth/Bad.py', 'from services.storage.repositories import AccountRepository\n'),
        'import_boundary')
    mutation('auth_imports_database_driver',
        lambda tree: text(tree/'services/auth/Bad.py', 'import psycopg\n'), 'database_driver')
    mutation('auth_reads_unqualified_player_with_split_sql',
        lambda tree: text(tree/'services/auth/Bad.py',
                          'def read(connection):\n    return connection.execute("SELECT player_id " + "FROM player")\n'),
        'sql_boundary')
    mutation('gateway_embeds_sql_in_adjacent_cpp_literals',
        lambda tree: text(tree/'services/gateway/src/net/Bad.cpp',
                          'const char* query = "SELECT player_id " "FROM arena.player";\n'),
        'sql_boundary')
    mutation('storage_orchestrator_builds_sql',
        lambda tree: text(tree/'services/storage/application.py',
                          'def bypass(connection):\n    return connection.execute("SELECT * FROM arena.inventory")\n'),
        'sql_boundary')

    def build_cycle(tree):
        path = tree/'shared/CMakeLists.txt'
        path.write_text(path.read_text()+'\ntarget_link_libraries(arena_shared PRIVATE arena_gateway)\n')
    mutation('cmake_service_dependency_cycle', build_cycle, 'build_cycle')

    def include_cycle(tree):
        text(tree/'services/auth/include/auth/BoundaryA.h', '#include "auth/BoundaryB.h"\n')
        text(tree/'services/auth/include/auth/BoundaryB.h', '#include "auth/BoundaryA.h"\n')
    mutation('public_header_include_cycle', include_cycle, 'include_cycle')
    mutation('dynamic_service_rpc_method_is_not_silently_ignored',
        lambda tree: text(tree/'services/auth/Bad.py',
                          'async def forward(client, method):\n    return await client.call(method)\n'),
        'dynamic_rpc_method')

    def reverse_rpc(tree):
        source = 'services/gateway/cycle_fixture.py'
        text(tree/source,
            'class GatewayService:\n'
            '    def __init__(self):\n'
            '        self.handlers = {}\n'
            '        self.handlers["gateway.echo"] = self._echo\n'
            '    async def _echo(self, payload, context):\n'
            '        return b""\n')
        text(tree/'services/storage/reverse_rpc_fixture.py',
             'async def reverse(client, context):\n'
             '    return await client.call("gateway.echo", context=context)\n')
        value = json.loads((tree/'services/storage/contract.json').read_text())
        value.update(service='gateway', implementation=source, service_class='GatewayService')
        value.pop('physical_sql_owner', None)
        value.pop('data_owners', None)
        value['methods'] = [dict(name='gateway.echo', owner='gateway', logical_owner='gateway',
            callers=['storage'], handler='_echo', request=None, response=None,
            deadline_ms=5000, errors=[], idempotency=dict(kind='read_only', key=None, automatic_retries=0),
            cancellation='cooperative')]
        text(tree/'services/gateway/contract.json', json.dumps(value))
    mutation('two_services_make_synchronous_rpc_cycle', reverse_rpc, 'rpc_cycle')

    mutation('rpc_owner_declaration_missing',
        lambda tree: contract_change(tree, lambda value: value['methods'][1].pop('owner')),
        'contract_fields')
    mutation('rpc_deadline_exceeds_transport',
        lambda tree: contract_change(tree, lambda value: value['methods'][1].update(deadline_ms=5001)),
        'contract_deadline')
    mutation('rpc_unknown_error_enum',
        lambda tree: contract_change(tree, lambda value: value['methods'][1]['errors'].append('SECRET_SQL_ERROR')),
        'contract_errors')
    mutation('non_idempotent_id_allocation_enables_retries',
        lambda tree: contract_change(tree, lambda value: value['methods'][3]['idempotency'].update(automatic_retries=1)),
        'contract_idempotency')
    mutation('declared_request_type_disagrees_with_real_registration',
        lambda tree: contract_change(tree, lambda value: value['methods'][1].update(request='PlayerGetRequest')),
        'contract_registration')
    mutation('declared_reply_disagrees_with_real_handler',
        lambda tree: contract_change(tree, lambda value: value['methods'][1].update(response='PlayerGetReply')),
        'contract_response')
    mutation('registered_api_has_no_contract',
        lambda tree: contract_change(tree, lambda value: value['methods'].pop(1)), 'contract_orphan')
    mutation('new_production_sql_file_outside_storage',
        lambda tree: text(tree/'services/auth/Bad.sql', 'SELECT * FROM arena.player;\n'), 'sql_file_boundary')

    def changed_envelope(tree):
        path = tree/'shared/proto/rpc.proto'
        path.write_text(path.read_text().replace('uint64 deadline_unix_ms = 3;', 'uint64 deadline_unix_ms = 9;'))
    mutation('deadline_wire_tag_is_changed', changed_envelope, 'rpc_envelope')

    mutation('cmake_dynamic_dependency_is_not_silently_omitted',
        lambda tree: text(tree/'services/auth/Dynamic/CMakeLists.txt',
            'target_link_libraries(arena_auth PRIVATE ${HIDDEN_DEPENDENCY})\n'),
        'cmake_dynamic_dependency')
    mutation('ambiguous_public_header_is_not_arbitrarily_resolved',
        lambda tree: text(tree/'services/auth/include/net/ConnectionChannel.h', '#pragma once\n'),
        'ambiguous_project_include')
    mutation('new_table_requires_explicit_logical_owner',
        lambda tree: text(tree/'services/storage/migrations/006_unowned.up.sql',
            'CREATE TABLE arena.unowned_table (id bigint PRIMARY KEY);\n'), 'data_owner')
    mutation('existing_item_table_loses_owner',
        lambda tree: contract_change(tree, lambda value: value['data_owners'].pop('arena.item')),
        'data_owner')
    mutation('invalid_reply_type_is_reported_without_checker_crash',
        lambda tree: contract_change(tree, lambda value: value['methods'][1].update(response=[])),
        'contract_proto')
    def wrapped_registration(tree):
        path = tree/'services/storage/server.py'
        value = path.read_text()
        value = value.replace('        self.handlers = {}',
            '        self.handlers = {}\n'
            '        self.handlers["player.peek"] = self._handler("PlayerGetRequest", self._player)', 1)
        path.write_text(value)
    mutation('new_wrapped_handler_requires_a_contract', wrapped_registration, 'contract_orphan')
    def registry_update(tree):
        path = tree/'services/storage/server.py'
        value = path.read_text().replace('        self.handlers = {}',
            '        self.handlers = {}\n'
            '        self.handlers.update({"player.peek": self._handler("PlayerGetRequest", self._player)})', 1)
        path.write_text(value)
    mutation('unsupported_handler_map_update_fails_closed', registry_update, 'contract_registration_dynamic')
    def mismatched_loop_binding(tree):
        path = tree/'services/storage/server.py'
        value = path.read_text()
        old = 'self.handlers[method] = self._handler(request, handler)'
        check(old in value, 'actual registration syntax changed; review fixture')
        value = value.replace(old,
            'self.handlers[method] = self._handler("PlayerGetRequest", self._player)', 1)
        path.write_text(value)
    mutation('literal_registration_rows_must_match_actual_loop_binding',
             mismatched_loop_binding, 'contract_registration_dynamic')
    def native_source_change(tree, old, new):
        path = tree/'services/auth/app/main.cpp'
        value = path.read_text()
        check(old in value, 'native registration fixture no longer matches actual source')
        path.write_text(value.replace(old, new, 1))

    def auth_contract_change(tree, edit):
        path = tree/'services/auth/contract.json'
        value = json.loads(path.read_text())
        edit(value)
        text(path, json.dumps(value))

    mutation('native_method_must_have_a_contract',
        lambda tree: native_source_change(tree, '"auth.authenticate",', '"auth.extra",'),
        'contract_orphan')
    mutation('native_dynamic_method_cannot_hide_a_registration',
        lambda tree: native_source_change(tree, '"auth.authenticate",', 'methodName,'),
        'contract_registration_dynamic')
    mutation('native_request_type_matches_actual_parser',
        lambda tree: native_source_change(tree, 'arena::auth::AuthenticateRequest credential;',
                                         'arena::storage::PlayerGetRequest credential;'),
        'contract_registration')
    mutation('native_reply_type_matches_actual_serialization',
        lambda tree: auth_contract_change(tree, lambda value: value['methods'][1].update(
            response='arena.storage.PlayerGetReply')), 'contract_response')
    mutation('native_unconsumed_map_is_not_treated_as_a_listener',
        lambda tree: native_source_change(tree, 'std::move(handlers)', 'Server::Handlers{}'),
        'contract_registration_dynamic')
    mutation('native_map_removal_is_rejected',
        lambda tree: native_source_change(tree, '    Server server(',
            '    handlers.erase("auth.authenticate");\n    Server server('),
        'contract_registration_dynamic')
    mutation('native_duplicate_method_is_rejected',
        lambda tree: native_source_change(tree, '    Server server(',
            '    handlers.emplace("health.ready", [](auto, auto, auto) {});\n    Server server('),
        'contract_registration_dynamic')
    mutation('native_service_cannot_omit_its_contract',
        lambda tree: text(tree/'services/lobby/app/Uncatalogued.cpp',
            'void bind() { Server::Handlers handlers; '
            'handlers.emplace("lobby.extra", [](auto, auto, auto) {}); '
            'Server server(executor, config, std::move(handlers)); }\n'),
        'contract_native_undeclared')
    mutation('native_declared_budget_must_match_real_server',
        lambda tree: auth_contract_change(tree, lambda value: value['transport'].update(
            max_timeout_ms=2000)), 'contract_transport')
    mutation('native_explicit_wrong_target_is_not_inferred_away',
        lambda tree: text(tree/'services/lobby/src/BadTarget.cpp',
            'void forward() { arena::rpc::Request wire; wire.set_method("auth.authenticate"); '
            'wire.set_target_service("storage"); }\n'), 'rpc_undeclared')

    def ambiguous_payload(tree):
        text(tree/'shared/proto/ambiguous.proto',
             'syntax = "proto3"; package arena.other; message AuthenticateReply { uint64 id=1; }\n')
        auth_contract_change(tree, lambda value: value['methods'][1].update(response='AuthenticateReply'))
    mutation('ambiguous_short_proto_name_requires_qualification', ambiguous_payload, 'contract_proto')
    mutation('native_protocol_version_tag_is_stable',
        lambda tree: text(tree/'shared/proto/rpc.proto',
            (tree/'shared/proto/rpc.proto').read_text().replace(
                'uint32 protocol_version = 8;', 'uint32 protocol_version = 15;')),
        'rpc_envelope')

    mutation('malformed_native_payload_schema_reports_a_diagnostic',
        lambda tree: text(tree/'shared/proto/auth.proto',
            'syntax = "proto3"; package arena.auth; message AuthenticateRequest { uint64 epoch=1;'),
        'proto_parse')

    def native_registration_decoy(tree):
        path = tree/'services/auth/app/main.cpp'
        value = path.read_text()
        start = value.index('    handlers.emplace(\n        "auth.authenticate",')
        begin = value.index('(', start)
        end = module._balanced_end(module._cpp(value), begin, '(', ')') + 2
        decoy = '    const char* decoy = R"ARENA(' + value[start:end] + ')ARENA";\n'
        path.write_text(value[:start] + decoy + value[end:])
    mutation('raw_string_cannot_replace_an_actual_native_registration',
             native_registration_decoy, 'contract_registration')
    mutation('explicit_dynamic_rpc_target_cannot_be_inferred_away',
        lambda tree: text(tree/'services/lobby/src/BadDynamicTarget.cpp',
            'void forward() { arena::rpc::Request wire; wire.set_method("auth.authenticate"); '
            'wire.set_target_service(runtimeTarget); }\n'), 'dynamic_rpc_target')
    def serialized_reply_decoy(tree):
        path = 'services/auth/DecoyReply.cpp'
        text(tree/path, 'const char* decoy = R"(arena::auth::AuthenticateReply grant; '
                       'grant.SerializeAsString();)";\n')
        auth_contract_change(tree, lambda value: value['methods'][1].update(response_implementation=path))
    mutation('reply_serialization_inside_a_string_is_not_a_handler',
             serialized_reply_decoy, 'contract_response')

    def native_room_change(tree, old, new, file='services/room/worker/src/RoomWorker.cpp'):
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

    mutation('native_strict_helper_early_return_cannot_bypass_a_string_decoy_guard',
        lambda tree: native_room_change(tree, 'const auto parsed = guarded(', 'return {};\n    const auto parsed = guarded(',
            'services/room/worker/src/RoomWire.cpp'), 'contract_registration_dynamic')
    mutation('native_handler_map_alias_cannot_hide_a_dynamic_registration',
        lambda tree: native_room_change(tree, 'handlers.emplace("room.create", roomHandler);',
            'auto& hiddenMap = handlers;\n        handlers.emplace("room.create", roomHandler);'),
        'contract_registration_dynamic')
    mutation('native_make_unique_in_another_scope_is_not_a_real_map_consumer',
        lambda tree: native_room_change(tree, 'std::move(handlers)',
            '([&] { return std::move(handlers); })()'), 'contract_registration_dynamic')

    room_wire = 'services/room/worker/src/RoomWire.cpp'
    operations = 'services/lobby/app/NormalAckOperationsServer.cpp'
    mutation('native_strict_parser_keeps_the_verified_depth_limit',
        lambda tree: native_room_change(tree, 'maxMessageDepth = 16', 'maxMessageDepth = 17', room_wire),
        'contract_registration_dynamic')
    mutation('native_strict_parser_cannot_skip_the_recursive_validator',
        lambda tree: native_room_change(tree, 'return known(message, fields, 0);', 'return true;', room_wire),
        'contract_registration_dynamic')
    mutation('native_cancel_cannot_finish_another_queued_job',
        lambda tree: room_function_change(tree, 'cancelQueuedControl',
            r'queue.erase\(found\);', 'queue.erase(queue.begin());'),
        'contract_registration_dynamic')
    mutation('native_lobby_execute_cannot_forward_to_the_input_only_delegate',
        lambda tree: native_room_change(tree, '        false,\n        std::move(playerHasher)',
            '        true,\n        std::move(playerHasher)', 'services/lobby/src/LobbyRpcHandlers.cpp'),
        'contract_registration_dynamic')
    mutation('native_operations_arm_cannot_route_to_stop',
        lambda tree: native_room_change(tree, 'NormalAckCommand::Arm\n        )',
            'NormalAckCommand::Stop\n        )', operations),
        'contract_registration_dynamic')
    mutation('native_operations_listener_must_bind_on_loopback',
        lambda tree: native_room_change(tree, 'boost::asio::ip::address_v4::loopback()',
            'boost::asio::ip::address_v4::any()', operations),
        'contract_transport')
    mutation('native_operations_listener_needs_its_own_contract',
        lambda tree: (tree/'services/lobby/contract.operations.json').unlink(),
        'contract_native_undeclared')

    assigned = [name for ordinal, name in enumerate(full_case_order)
                if ordinal % args.shard_count == args.shard_index]
    executed = [case['name'] for case in cases if case.get('scope') == 'full source analyze']
    check(executed == assigned, 'executed full-source mutations differ from shard ownership')
    report = dict(passed=True, scope='normal source boundary and executable contract acceptance'
                  + (' shard' if args.shard_count != 1 else ''),
        shard=dict(index=args.shard_index, count=args.shard_count,
                   full_order=full_case_order, assigned=assigned, executed=executed),
        cases=cases, elapsed_seconds=time.monotonic()-started,
        source_inventory=baseline['inventory'], baseline_cycles=baseline['cycles'],
        coverage=dict(full_source_mutations=sum(c.get('scope') == 'full source analyze' for c in cases),
                      full_source_mutations_total=len(full_case_order),
                      native_registration_units=sum(c.get('scope') == 'native registration source unit' for c in cases),
                      full_source_baselines=1, lexical_cache_identity=1),
        baseline_contracts=baseline['contracts'], limitations=baseline['limitations'])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'ArchitectureBoundaryContract: {len(cases)} cases passed '
          f'(shard {args.shard_index + 1}/{args.shard_count}, '
          f'{len(executed)}/{len(full_case_order)} full-source mutations)')


if __name__ == '__main__':
    main()