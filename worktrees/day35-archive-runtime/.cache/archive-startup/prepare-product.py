from pathlib import Path
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
s=(r/'services/lobby/src/LobbyAuthority.cpp').read_text()
start=s.index('    void validateReplays(')
a=s.index('        const Snapshot& current\n',start)
s=s[:a]+s[a:].replace('        const Snapshot& current\n','''        const Snapshot& current,
        const std::vector<ReplayArchiveTail>* validated = nullptr
''',1)
a=s.index('        auto archives = inspectReplayArchives(',start);b=s.index('        using Identity =',a)
s=s[:a]+'''        std::optional<std::vector<ReplayArchiveTail>> local;
        if(!validated)
        {
            auto archives=inspectReplayArchives(durable,limits,config.journal.maxKeys);
            if(!archives) throw std::invalid_argument("committed replay archive is invalid");
            local.emplace(std::move(*archives));validated=&*local;
        }
'''+s[b:]
a=s.index('        for (const auto& archive : *archives)',start)
s=s[:a]+s[a:].replace('        for (const auto& archive : *archives)','        for (const auto& archive : *validated)',1)
methods='''    struct Recovery
    {
        using Reader=ReplayArchiveViewReader;
        /// Only the owner changes stage and notification admission. Store
        /// callback writes one result, publishes ready, then only cancels wake.
        bool inspecting{false}, waiting{false}, rejected{false};
        std::atomic<bool> ready{false};
        std::optional<Reader::ViewResult> viewResult;
        std::optional<Reader::InspectResult> inspectResult;
        std::shared_ptr<const ReplayArchiveView> view;
        /// Exact retained source and unexposed candidate through physical drain.
        std::shared_ptr<const AtomicJournal::Snapshot> durable;
        std::shared_ptr<Snapshot> snapshot;
        std::shared_ptr<Reader> reader;
        boost::asio::steady_timer wake;
        Recovery(boost::asio::any_io_executor owner,
                 std::shared_ptr<const AtomicJournal::Snapshot> source,
                 std::shared_ptr<Snapshot> candidate,
                 std::shared_ptr<Reader> consumer)
            :durable(std::move(source)),snapshot(std::move(candidate)),
             reader(std::move(consumer)),wake(owner) {}
    };
    void publishRecovered(std::shared_ptr<Snapshot> snapshot)
    {
        if(stopping.load()) {close();return;}
        armTick();
        published.store(std::move(snapshot),std::memory_order_release);
        {
            std::lock_guard lock(mutex);
            counts.initialized=true;counts.ready=!stopping.load();
        }
        if(stopping.load())close();else pump();
    }
    void armRecovery(const std::shared_ptr<Recovery>& job,bool tail=false)
    {
        if(tail)job->wake.expires_after(std::chrono::milliseconds(5));
        else job->wake.expires_at(std::chrono::steady_clock::time_point::max());
        job->wake.async_wait([self=shared_from_this(),job](auto error){
            job->waiting=false;
            if(self->recovery!=job)return;
            if(error && error!=boost::asio::error::operation_aborted)
            {self->fail();return;}
            self->advanceRecovery(job);
        });
        job->waiting=true;
    }
    void launchRecovery(const std::shared_ptr<Recovery>& job)
    {
        job->ready.store(false,std::memory_order_relaxed);job->rejected=false;
        if(!job->inspecting)
        {
            Recovery::Reader::ViewCompletion completed=[job](auto result) noexcept {
                job->viewResult.emplace(std::move(result));
                job->ready.store(true,std::memory_order_release);
                boost::system::error_code ignored;job->wake.cancel(ignored);
            };
            armRecovery(job);
            try {job->rejected=!job->reader->validate(*job->durable,std::move(completed));}
            catch(...) {job->rejected=true;}
        }
        else
        {
            auto limits=config.archiveReplayLimits;
            limits.maxSnapshotKeys=config.journal.maxKeys;
            limits.perFile.maxMembers=std::min(limits.perFile.maxMembers,
                static_cast<std::uint64_t>(config.rooms.actor.maxMembers));
            limits.perFile.maxInputsPerTick=std::min(limits.perFile.maxInputsPerTick,
                static_cast<std::uint64_t>(config.rooms.actor.maxInputsPerTick));
            limits.perFile.maxHistoryTicks=std::min(limits.perFile.maxHistoryTicks,
                static_cast<std::uint64_t>(config.rooms.actor.historyTicks));
            Recovery::Reader::InspectCompletion completed=[job](auto result) noexcept {
                job->inspectResult.emplace(std::move(result));
                job->ready.store(true,std::memory_order_release);
                boost::system::error_code ignored;job->wake.cancel(ignored);
            };
            armRecovery(job);
            try {job->rejected=!job->reader->inspect(job->durable,job->view,limits,std::move(completed));}
            catch(...) {job->rejected=true;}
        }
        if(job->rejected)
        {
            job->ready.store(true,std::memory_order_release);
            boost::system::error_code ignored;job->wake.cancel(ignored);
        }
    }
    void advanceRecovery(const std::shared_ptr<Recovery>& job) noexcept
    {
        try
        {
            if(!job->ready.load(std::memory_order_acquire))
                throw std::invalid_argument("unexpected archive recovery notification");
            // A different io_context thread may deliver this wake before the
            // Reader callback and Store delivery tail have returned. No new
            // operation may race the Reader's still-busy completion boundary.
            if(job->reader->stats().pending || config.archiveStore->stats().pending)
            {armRecovery(job,true);return;}
            if(stopping.load()) {close();return;}
            if(job->rejected)throw std::invalid_argument("archive recovery admission rejected");
            if(!job->inspecting)
            {
                if(!job->viewResult || !*job->viewResult)
                    throw std::invalid_argument("archive chain recovery failed");
                job->view=std::move(**job->viewResult);job->viewResult.reset();
                job->inspecting=true;launchRecovery(job);return;
            }
            if(!job->inspectResult || !*job->inspectResult)
                throw std::invalid_argument("archive replay recovery failed");
            validateReplays(*job->durable,*job->snapshot,&**job->inspectResult);
            auto candidate=std::move(job->snapshot);
            job->durable.reset();recovery.reset();
            publishRecovered(std::move(candidate));
        }
        catch(...) {fail();}
    }
    void recoverArchives(std::shared_ptr<const AtomicJournal::Snapshot> durable,
                         std::shared_ptr<Snapshot> snapshot)
    {
        if(!config.archiveStore)throw std::invalid_argument("archive Store required for startup");
        auto consumer=std::make_shared<ReplayArchiveViewReader>(*config.archiveStore,config.archiveViewLimits);
        auto job=std::make_shared<Recovery>(owner,std::move(durable),std::move(snapshot),std::move(consumer));
        recovery=job;launchRecovery(job);
    }
    bool recoveryDrained() noexcept
    {
        if(!recovery)return true;
        recovery->reader->stop();
        if(recovery->waiting || recovery->reader->stats().pending ||
           config.archiveStore->stats().pending)return false;
        recovery.reset();return true;
    }
'''
pos=s.index('    void bootstrap()');s=s[:pos]+methods+s[pos:]
a=s.index('            auto validated = working(snapshot);',pos)
b=s.index('\n        }\n        catch (...)',a)
s=s[:a]+'''            auto validated=working(snapshot);
            const auto first=durable->values.lower_bound("room-directory/archive/");
            const bool heads=first!=durable->values.end() && first->first.starts_with("room-directory/archive/");
            if(heads)
            {
                validated.reset();domain.reset();
                recoverArchives(durable,std::move(snapshot));return;
            }
            validateReplays(*durable,*snapshot);
            validated.reset();domain.reset();
            publishRecovered(std::move(snapshot));'''+s[b:]
s=s.replace('''        tickTimer.cancel(ignored);
        if (!store)''','''        tickTimer.cancel(ignored);
        recoveryDrained();
        if (!store)''')
s=s.replace('''        if (store->stats().closed)
''','''        const bool recovered=recoveryDrained();
        if (store->stats().closed && recovered)
''')
s=s.replace('''    RoomMigration migration;
''','''    RoomMigration migration;
    /// Owner owns recovery and its prepared notification; callback retains
    /// only Recovery. Config keeps the shared Store wrapper alive throughout.
    std::shared_ptr<Recovery> recovery;
''')
s=s.replace('''                        { changed = changed || value.room == id; },''','''                        {
                            using T=std::decay_t<decltype(value)>;
                            if constexpr(!std::is_same_v<T,RoomArchivePublish>)
                                changed=changed || value.room==id;
                        },''')
(c/'LobbyAuthority.candidate.cpp').write_text(s)