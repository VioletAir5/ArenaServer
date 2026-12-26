import concurrent.futures
import shlex
import subprocess
import sys
from pathlib import Path

build, out = map(Path, sys.argv[1:3])
def build_diagnostic(kind):
    if kind == 'normal':
        source_name, stem = 'LobbyServiceTest.cpp', 'arena_lobby_service_tests'
        begin = '    ASSERT_TRUE(\n        h.until([&] { return normalAckStatus(h).warmRooms > 0; }, 8s)\n    );'
        replacement = '''    const auto witnessedWarm = h.until([&] { return normalAckStatus(h).warmRooms > 0; }, 8s);
    const auto diagnostic = h.service->stats();
    const auto observation = normalAckStatus(h);
    std::cerr << "[DEBUG-normal-ack] callbacks=" << callbacks
              << " witness_errors=" << witnessErrors
              << " warm=" << observation.warmRooms
              << " collector_errors=" << observation.collectorErrors
              << " lifecycle_errors=" << observation.lifecycleErrors
              << " due=" << diagnostic.authority.autoDue
              << " admitted=" << diagnostic.authority.autoAdmitted
              << " applied=" << diagnostic.authority.autoApplied
              << " pending=" << diagnostic.authority.pending
              << " wal_pending=" << diagnostic.authority.journal.pending
              << " authority_rejected=" << diagnostic.authority.rejected
              << " authority_observer_failed=" << diagnostic.authority.autoAckObservationFailures
              << " owner_routes=" << h.workers[0]->stats().activeRoutes
              << " worker_dropped=" << h.workers[0]->stats().dropped + h.workers[1]->stats().dropped
              << " co_pending=" << diagnostic.coordinatorPending
              << " revision=" << diagnostic.committedRevision << "\\\\n";
    ASSERT_TRUE(witnessedWarm);'''
    else:
        source_name, stem = 'HotOfferServiceTest.cpp', 'arena_hot_offer_service_tests'
        begin = '''        ASSERT_TRUE(h.until(
            [&] { return terminalCount(hotStatus(h).counts) == 1; },
            8s
        ));'''
        replacement = '''        const auto witnessedTerminal = h.until(
            [&] { return terminalCount(hotStatus(h).counts) == 1; }, 8s);
        const auto diagnostic = h.service->stats();
        const auto hotDiagnostic = hotStatus(h);
        std::cerr << "[DEBUG-hot-ack] hot_id=" << manifest.hot.room
                  << " offers=" << hotDiagnostic.counts.offered
                  << " wal_admitted=" << hotDiagnostic.counts.walAdmitted
                  << " applied=" << hotDiagnostic.counts.applied
                  << " terminal=" << terminalCount(hotDiagnostic.counts)
                  << " callbacks_pending=" << hotDiagnostic.counts.callbacksPending
                  << " captures=" << hotDiagnostic.physicalCaptures
                  << " unresolved=" << hotDiagnostic.unresolved
                  << " due=" << diagnostic.authority.autoDue
                  << " admitted=" << diagnostic.authority.autoAdmitted
                  << " auto_applied=" << diagnostic.authority.autoApplied
                  << " pending=" << diagnostic.authority.pending
                  << " owner_routes=" << h.workers[0]->stats().activeRoutes
                  << " worker_dropped=" << h.workers[0]->stats().dropped + h.workers[1]->stats().dropped
                  << " co_pending=" << diagnostic.coordinatorPending
                  << " revision=" << diagnostic.committedRevision << "\\\\n";
        if (!witnessedTerminal)
        {
            h.stop();
            AtomicJournal reader(h.io.get_executor(), h.config.authority.journal);
            RoomMigration migration(h.config.authority.directoryLimits,
                                    h.config.authority.bootId);
            const auto recovered = migration.load(reader);
            if (recovered)
            {
                const auto* route = (*recovered)->find(manifest.hot);
                if (route)
                {
                    std::cerr << "[PROBE-hot-route] logical=" << route->image.logicalTick
                              << " cursor=" << route->image.cursor
                              << " admitted_tick=" << route->admittedTick
                              << " next_seq=" << route->nextSequence;
                    for (const auto& item : route->inbox)
                        std::cerr << " inbox={" << item.sequence << ","
                                  << static_cast<int>(item.operation.kind)
                                  << "," << item.operation.tick << "}";
                    for (const auto& [key, receipt] : route->receipts)
                        std::cerr << " receipt={" << key << "," << receipt.sequence
                                  << "," << receipt.applied << "}";
                    std::cerr << "\\n";
                }
            }
            reader.stop();
            EXPECT_TRUE(h.until([&] { return reader.stats().closed; }));
        }
        ASSERT_TRUE(witnessedTerminal);'''
        replacement = replacement.replace('                  << " unresolved=" << hotDiagnostic.unresolved\n', '')
    tracked = Path('tests/lobby', source_name).resolve()
    source = out / (kind + '-probe.cpp')
    contents = tracked.read_text()
    assert contents.count(begin) == 1
    body = '#include <iostream>\n' + contents.replace(begin, replacement)
    if not source.is_file() or source.read_text() != body:
        source.write_text(body)
    lines = subprocess.check_output(['ninja', '-t', 'commands', stem], text=True, cwd=build).splitlines()
    compile_args = shlex.split(next(line for line in lines if ' -c ' + str(tracked) in line))
    orig_obj = compile_args[compile_args.index('-o')+1]
    exe, obj = out / (kind + '-probe-tests'), out / (kind + '-probe.o')
    assert '-fsanitize=thread' in compile_args and '-O1' in compile_args
    for flag, value in [('-o', obj), ('-MF', obj.with_suffix('.d')), ('-MT', obj)]:
        compile_args[compile_args.index(flag)+1] = str(value)
    compile_args[compile_args.index(str(tracked))] = str(source)
    compile_args.insert(1, '-I' + str(tracked.parent))
    link = shlex.split(next(line for line in lines if ' -o tests/lobby/' + stem + ' ' in line))[2:]
    link = link[:link.index('&&')]
    link[link.index(orig_obj)] = str(obj)
    link[link.index('-o')+1] = str(exe)
    with (out/(kind+'-probe-build.log')).open('a') as log:
        if not obj.is_file() or obj.stat().st_mtime_ns < source.stat().st_mtime_ns:
            subprocess.run(compile_args, cwd=build, check=True, stdout=log, stderr=subprocess.STDOUT)
        subprocess.run(link, cwd=build, check=True, stdout=log, stderr=subprocess.STDOUT)
    print(exe, flush=True)

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
    tuple(executor.map(build_diagnostic, ('hot',)))
