from pathlib import Path
p=Path('tests/lobby/CMakeLists.txt');s=p.read_text().replace('arena_lobby_replay_tests PRIVATE arena_lobby_replay GTest::gtest_main','arena_lobby_replay_tests PRIVATE arena_lobby_replay arena_room_runtime GTest::gtest_main').replace('arena_lobby_service_tests PRIVATE arena_lobby_service GTest::gtest_main','arena_lobby_service_tests PRIVATE arena_lobby_service arena_room_worker GTest::gtest_main');p.write_text(s)
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
s=s.replace('''    const auto limits=config.authority.directoryLimits;
    struct AdmissionValue''','''    const auto limits=config.authority.directoryLimits;
    const auto maxRooms=config.authority.rooms.maxRooms;
    struct AdmissionValue''')
s=s.replace('[job, lease, limits, admitted](Work& work, Capture capture)','[job, lease, limits, admitted, maxRooms](Work& work, Capture capture)')
s=s.replace('''                if (!message.room_join_request().room_id())''','''                if (!message.room_join_request().room_id() ||
                    message.room_join_request().room_id()>=(std::uint64_t{1}<<63))''')
s=s.replace('''work.meta.incarnation_high_water()==UINT64_MAX ||
                            work.base->directory->size()''','''work.meta.incarnation_high_water()==UINT64_MAX ||
                            work.base->roomImages.size()+work.legacyRooms.actors.size()+
                                static_cast<std::size_t>(work.meta.pending_rooms_size())>=maxRooms ||
                            work.base->directory->size()''')
p.write_text(s)
p=Path('services/lobby/app/main.cpp');s=p.read_text()
# Explicit serialization keeps contract verification anchored to the actual response type.
s=s.replace('''                    auto bytes=service::room::wire::serializeMessage(*result,4096);
                    if (!bytes) response.set_status(arena::rpc::INTERNAL);
                    else response.set_payload(std::move(*bytes));''','''                    arena::lobby::MigrationReply reply;
                    reply=std::move(*result);
                    if (reply.ByteSizeLong()>4096 || !reply.SerializeToString(response.mutable_payload()))
                    {response.clear_payload();response.set_status(arena::rpc::INTERNAL);}''')
s=s.replace('''                        auto bytes=service::room::wire::serializeMessage(*result,4096);
                        if (!bytes) response.set_status(arena::rpc::INTERNAL);
                        else response.set_payload(std::move(*bytes));''','''                        arena::lobby::MigrationReply reply;
                        reply=std::move(*result);
                        if (reply.ByteSizeLong()>4096 || !reply.SerializeToString(response.mutable_payload()))
                        {response.clear_payload();response.set_status(arena::rpc::INTERNAL);}''')
s=s.replace('''        auto owner = weakControl.lock();
        return owner &&
               (request.method()''','''        auto owner = weakControl.lock();
        const auto serviceOwner=weakService.lock();
        return owner &&
               (request.method()''')
s=s.replace('(weakService.lock() && weakService.lock()->stats().initialized)','(serviceOwner && serviceOwner->stats().initialized)')
p.write_text(s)
print('test link dependencies and admission capacity prechecks fixed')