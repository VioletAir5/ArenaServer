from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
s=s.replace('''        catch (...)
        {
            --transports;
            done(id);
            return;
        }
        if (!admitted)''','''        catch (...)
        {
            // Match an admission rejection so private completion accounting drains.
            admitted=std::unexpected(arena::rpc::INTERNAL);
        }
        if (!admitted)''')
s=s.replace('                transports >= config.client.maxInflight)', '                controlClient.inflight() >= config.client.maxInflight)')
s=s.replace('''                return !snapshot->directory->find(entry.first.room) &&
                       !pending(snapshot->meta, entry.first.room);''','''                const auto* route=snapshot->directory->find(entry.first.room);
                return Mono::now()>=entry.second ||
                    (!route && !pending(snapshot->meta,entry.first.room)) ||
                    (route && entry.first.lane==Lane::Data &&
                     (route->owner!=entry.first.owner || route->ownerEpoch!=entry.first.epoch));''')
p.write_text(s)
p=Path('services/lobby/include/lobby/RoomCoordinator.h');s=p.read_text().replace('''        /// Concurrent room work, including pending RPC and WAL
        /// candidates.''','''        /// Control lane limit; Data permits twice this many physical
        /// loans so a draining old generation cannot block its successor.''');p.write_text(s)
p=Path('tests/room/RoomWorkerTest.cpp');s=p.read_text();start=s.index('TEST(RoomWorker, OldFreezeAndRetireKeepHigherEpochStageProof)');a=s[:start];b=s[start:];b=b.replace('    ASSERT_EQ(h.call("room.freeze", hint).status(), arena::rpc::OK);','    const auto beforeFreeze=h.worker->stats().cacheBytes;\n    ASSERT_EQ(h.call("room.freeze", hint).status(), arena::rpc::OK);\n    EXPECT_LT(h.worker->stats().cacheBytes,beforeFreeze);',1);s=a+b;p.write_text(s)