from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
a=s.index('    void arm()')
s=s[:a]+'''    struct Hint
    {
        std::uint64_t epoch{0};
        bool retire{false}, inflight{false}, finished{false};
        unsigned attempts{0};
        Mono::time_point due{};
    };
    /** @brief Best-effort cache disposal has independent finite RPC loans. */
    void cleanup(const Authority::Snapshot& snapshot)
    {
        using Key=std::pair<RoomIdentity,std::string>;
        std::map<Key,std::pair<std::uint64_t,bool>> desired;
        for(const auto id:snapshot.directory->ids())
        {
            const auto& route=*snapshot.directory->find(id);
            if(route.lifecycle==RoomRouteLifecycle::Retired)
                desired[{id,route.owner}]={route.ownerEpoch,true};
            if(route.handoff)
            {
                const auto& h=*route.handoff;
                if(h.phase==RoomMigrationPhase::Frozen || h.phase==RoomMigrationPhase::Transferred || h.phase==RoomMigrationPhase::Committed)
                    desired[{id,h.source}]={h.sourceEpoch,h.phase==RoomMigrationPhase::Committed};
                if(h.phase==RoomMigrationPhase::Aborted)
                    desired[{id,h.target}]={h.targetEpoch,true};
            }
        }
        std::erase_if(hints,[&](const auto& item){return !desired.contains(item.first) && !item.second.inflight;});
        for(const auto& [key,value]:desired)
        {
            auto& hint=hints[key];
            if(hint.inflight) continue;
            if(hint.epoch!=value.first || hint.retire!=value.second)
                hint=Hint{value.first,value.second};
            if(hint.finished || Mono::now()<hint.due || hintTransports>=16) continue;
            const auto node=RoomClient::nodeOf(key.second);
            const auto live=node?worker(*node):std::nullopt;
            // A restarted process has already invalidated its recovered active caches.
            if(live && *live!=key.second) { hint.finished=true; continue; }
            if(!live) continue;
            pb::HintRequest request;
            request.set_version(1); request.set_worker_id(key.second);
            request.set_owner_epoch(hint.epoch); request.set_directory_revision(snapshot.revision);
            request.set_room_id(key.first.room); request.set_incarnation(key.first.incarnation);
            hint.inflight=true; ++hint.attempts; ++hintTransports;
            const auto expected=std::pair{hint.epoch,hint.retire};
            rpc<pb::CacheReceipt>({},[&](auto cb){
                return hint.retire?hintClient.retire(request,context(),std::move(cb)):hintClient.freeze(request,context(),std::move(cb));
            },[self=shared_from_this(),key,expected](auto result){
                --self->hintTransports;
                const auto found=self->hints.find(key);
                if(found==self->hints.end()) return;
                auto& value=found->second; value.inflight=false;
                if(std::pair{value.epoch,value.retire}!=expected) return;
                value.finished=bool(result) || (!result && (result.error()==arena::rpc::NOT_FOUND || result.error()==arena::rpc::CONFLICT)) || value.attempts>=3;
                value.due=Mono::now()+self->config.probe;
            });
        }
    }
'''+s[a:]
s=s.replace('            flush();\n            arm();','            if(snapshot && snapshot->directory) { JobScope scope(*this,0); cleanup(*snapshot); }\n            flush();\n            arm();')
s=s.replace('    std::size_t transports{0};','    std::map<std::pair<RoomIdentity,std::string>,Hint> hints;\n    std::size_t transports{0},hintTransports{0};')
p.write_text(s)
p=Path('services/room/worker/src/RoomWorker.cpp');s=p.read_text()
s=s.replace('        check(route.has_value(), arena::rpc::NOT_FOUND);\n        check(\n            route->worker_id()', '''        const auto staged=record(true,request.room_id(),request.incarnation());
        if(!route || (retire && staged && staged->owner_epoch()==request.owner_epoch() && route->owner_epoch()<request.owner_epoch()))
        {
            check(retire && staged && staged->owner_epoch()==request.owner_epoch() && staged->worker_id()==workerId,arena::rpc::NOT_FOUND);
            route=staged;
        }
        check(
            route->worker_id()''')
s=s.replace('        if (retire)\n            route->clear_image();\n        durable(\n            job,\n            {{key(false, request.room_id(), request.incarnation()),\n              decoded(wire::serializeMessage(*route))}},\n            response(*job, receipt(*route))\n        );', '''        // Keep epoch/cursor/fingerprint fences while releasing the heavy image.
        route->clear_image();
        std::vector<Journal::Mutation> changes{{key(false,request.room_id(),request.incarnation()),decoded(wire::serializeMessage(*route))}};
        if(staged && staged->worker_id()==workerId && staged->owner_epoch()<=request.owner_epoch())
            changes.push_back({key(true,request.room_id(),request.incarnation()),std::nullopt});
        durable(job,std::move(changes),response(*job,receipt(*route)));''')
p.write_text(s)