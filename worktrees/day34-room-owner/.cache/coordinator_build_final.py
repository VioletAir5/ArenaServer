from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text();old='''        JobKey key{id, std::move(owner), epoch, lane};''';new='''        if(lane==Lane::Control && owner.empty())
        {
            const auto snapshot=authority.snapshot();
            const auto* route=snapshot && snapshot->directory?snapshot->directory->find(id):nullptr;
            if(route) { owner=route->owner; epoch=route->ownerEpoch; }
        }
        JobKey key{id, std::move(owner), epoch, lane};''';assert old in s;s=s.replace(old,new);p.write_text(s)
p=Path('.cache/coordinator_build.py');s=p.read_text().replace("'lanes-green-build-1", "'lanes-green-build-2");s=s.replace("'arena_room_worker_tests','-j2'", "'arena_room_worker_tests','ArenaLobby','ArenaRoom','arena_replay','arena_replay_export','arena_room_fsync_fault','-j2'");p.write_text(s)