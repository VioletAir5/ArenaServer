from pathlib import Path
p=Path('services/lobby/include/lobby/RoomDirectory.h');s=p.read_text().replace('    std::uint64_t revision() const noexcept;','''    std::uint64_t revision() const noexcept;
    /** @brief Last local revision changing owner, lifecycle or handoff facts. */
    std::uint64_t controlRevision() const noexcept { return m_controlRevision; }''').replace('    std::uint64_t m_revision{0};','''    std::uint64_t m_revision{0};
    /// Ephemeral scheduling index rebuilt from the durable revision on load.
    std::uint64_t m_controlRevision{0};''');p.write_text(s)
p=Path('services/lobby/src/RoomMigration.cpp');s=p.read_text().replace('        out->m_revision = out->m_durable->revision;','        out->m_revision = out->m_durable->revision;\n        out->m_controlRevision=out->m_revision;');needle='''        auto replayRecords = base.m_replayRecords;''';assert needle in s;s=s.replace(needle,'''        // Only final control facts invalidate scheduler cache disposal. Tick
        // images, inboxes, receipts and unrelated authority CASes do not.
        for(const auto& command:commands)
        {
            const auto id=std::visit([](const auto& value){return value.room;},command);
            const auto* before=base.find(id);
            const auto* after=next->find(id);
            if(!before || !after || before->identity!=after->identity ||
                before->owner!=after->owner || before->ownerEpoch!=after->ownerEpoch ||
                before->lifecycle!=after->lifecycle || before->handoff!=after->handoff ||
                before->migrationWatermark!=after->migrationWatermark)
            {
                next->m_controlRevision=next->m_revision;
                break;
            }
        }
'''+needle);p.write_text(s)
p=Path('services/lobby/include/lobby/RoomCoordinator.h');s=p.read_text();needle='''        /// Stale or unavailable isolated proposals discarded without''';s=s.replace(needle,'''        /// Disposal intents waiting for qualified worker admission or retry.
        std::size_t cacheHintPending{0};
        /// Physical disposal RPC loans, bounded independently of room data.
        std::size_t cacheHintInflight{0};
        /// Ownership/lifecycle changes that rebuilt cache disposal intents.
        std::uint64_t cacheReconciliations{0};
'''+needle);p.write_text(s)
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text().replace('        counts.walInflight = writing;','        counts.walInflight = writing;\n        counts.cacheHintPending=pendingHints.size();\n        counts.cacheHintInflight=hintTransports;');a=s.index('    struct Hint\n');b=s.index('    void arm()',a)
s=s[:a]+'''    using HintKey=std::pair<RoomIdentity,std::string>;
    struct Hint
    {
        std::uint64_t epoch{0};
        bool retire{false}, inflight{false}, finished{false}, wanted{true};
        unsigned attempts{0};
        Mono::time_point due{};
    };
    /** @brief Rebuilds intents only when published owner control facts change. */
    void reconcileHints(const Authority::Snapshot& snapshot)
    {
        if(hintControlRevision==snapshot.directory->controlRevision()) return;
        std::map<HintKey,std::pair<std::uint64_t,bool>> desired;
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
        for(auto& [key,hint]:hints) hint.wanted=false;
        for(const auto& [key,value]:desired)
        {
            auto& hint=hints[key];hint.wanted=true;
            if(hint.epoch!=value.first || hint.retire!=value.second)
            {
                const bool inflight=hint.inflight;
                hint=Hint{value.first,value.second,inflight};
            }
            if(!hint.finished && !hint.inflight) pendingHints.insert(key);
        }
        for(auto it=hints.begin();it!=hints.end();)
        {
            if(!it->second.wanted)
            {
                pendingHints.erase(it->first);
                if(!it->second.inflight) { it=hints.erase(it);continue; }
            }
            ++it;
        }
        hintControlRevision=snapshot.directory->controlRevision();
        std::lock_guard lock(mutex);++counts.cacheReconciliations;
    }
    /** @brief Dispatches only unfinished intents, with independent finite loans. */
    void cleanup(const Authority::Snapshot& snapshot)
    {
        reconcileHints(snapshot);
        for(auto pending=pendingHints.begin();pending!=pendingHints.end() && hintTransports<16;)
        {
            const auto key=*pending++;
            const auto found=hints.find(key);
            if(found==hints.end()) { pendingHints.erase(key);continue; }
            auto& hint=found->second;
            if(!hint.wanted || hint.finished || hint.inflight) { pendingHints.erase(key);continue; }
            if(Mono::now()<hint.due) continue;
            const auto node=RoomClient::nodeOf(key.second);
            const auto live=node?worker(*node):std::nullopt;
            // A restarted process has already invalidated recovered active caches.
            if(live && *live!=key.second)
            { hint.finished=true;pendingHints.erase(key);continue; }
            if(!live) continue;
            pb::HintRequest request;
            request.set_version(1);request.set_worker_id(key.second);
            request.set_owner_epoch(hint.epoch);request.set_directory_revision(snapshot.revision);
            request.set_room_id(key.first.room);request.set_incarnation(key.first.incarnation);
            pendingHints.erase(key);
            hint.inflight=true;++hint.attempts;++hintTransports;
            const auto expected=std::pair{hint.epoch,hint.retire};
            rpc<pb::CacheReceipt>({},[&](auto cb){
                return hint.retire?hintClient.retire(request,context(),std::move(cb)):hintClient.freeze(request,context(),std::move(cb));
            },[self=shared_from_this(),key,expected](auto result){
                --self->hintTransports;
                const auto found=self->hints.find(key);
                if(found==self->hints.end()) return;
                auto& hint=found->second;hint.inflight=false;
                if(!hint.wanted)
                { self->pendingHints.erase(key);self->hints.erase(found);return; }
                // An old physical loan cannot resolve a newer desired epoch or kind.
                if(std::pair{hint.epoch,hint.retire}!=expected)
                { self->pendingHints.insert(key);return; }
                hint.finished=bool(result) || (!result && (result.error()==arena::rpc::NOT_FOUND || result.error()==arena::rpc::CONFLICT)) || hint.attempts>=3;
                hint.due=Mono::now()+self->config.probe;
                if(!hint.finished) self->pendingHints.insert(key);
            });
        }
    }
'''+s[b:]
s=s.replace('    std::map<std::pair<RoomIdentity, std::string>, Hint> hints;','''    std::map<HintKey,Hint> hints;
    std::set<HintKey> pendingHints;
    std::optional<std::uint64_t> hintControlRevision;''');p.write_text(s)