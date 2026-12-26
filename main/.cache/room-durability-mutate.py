from pathlib import Path
p=Path("services/gateway/include/net/RoomService.h")
s=p.read_text().replace("namespace service::gateway\n{\nstruct RoomServiceConfig","namespace service::gateway\n{\nstruct RoomSettlement;\nstruct RoomServiceConfig")
s=s.replace("    std::shared_ptr<service::room::ReplayRecorder> replays;","""    std::shared_ptr<service::room::ReplayRecorder> replays;
    /// Nonblocking admission of one immutable terminal intent. A true return
    /// transfers retry/spool ownership; completion true means acknowledged PG
    /// commit, while completion false is terminal and must not reset its budget.
    /// False/throw means no ownership and permits bounded owner admission retry.
    std::function<bool(
        const ManagedRoom&, const RoomSettlement&, std::function<void(bool)>)>
        persistSettlement;
    /// Maximum attempts to hand a result to the durable adapter, not RPC retries.
    std::size_t persistenceAdmissionAttempts{8};
    /// Exponential admission backoff, independently bounded from simulation.
    std::chrono::milliseconds persistenceRetryBase{100}, persistenceRetryMax{5000};
    /// Wall time is frozen once per lifecycle fact and never enters checksum.
    std::function<std::chrono::system_clock::time_point()> wallNow{
        std::chrono::system_clock::now
    };""")
s=s.replace("        battlesAborted{0};","""        battlesAborted{0};
    /// Durable admission and acknowledgement counters; memory mode leaves zero.
    std::uint64_t persistenceSubmitted{0}, persistenceRejected{0},
        persistenceFailed{0}, persistenceCommitted{0};
    /// Bounded owner-held terminal intents; blocked means operator action needed.
    std::size_t pendingSettlements{0}, blockedSettlements{0};""")
s=s.replace("/** @brief Immutable in-memory result; no economy or durable storage\n * side effects. */","/** @brief Immutable terminal intent; visible after durable acknowledgement when configured. */")
s=s.replace("    std::vector<service::room::PlayerState> players;\n};","""    std::vector<service::room::PlayerState> players;
    /// Frozen lifecycle timestamps; zero started time means no Playing phase.
    std::uint64_t createdUnixMs{0}, startedUnixMs{0}, finishedUnixMs{0};
    /// Simulation lifecycle facts are excluded from its deterministic hash.
    std::uint64_t startedTick{0}, playedTicks{0};
};""")
s=s.replace("    /// Immutable result, present from Settling until bounded\n    /// retention expires.","    /// Memory mode exposes the frozen intent from Settling; durable mode\n    /// publishes it only after commit acknowledgement and bounded retention.")
p.write_text(s)
p=Path("services/gateway/src/net/RoomService.cpp")
s=p.read_text()
s=s.replace("    struct ManagedMatch\n    {\n        explicit ManagedMatch(ManagedRoom allocation)", """    struct PersistenceAttempt
    {
        /// Callback threads publish one outcome; only owner reads room state.
        std::atomic<int> outcome{0};
    };

    struct ManagedMatch
    {
        explicit ManagedMatch(ManagedRoom allocation, std::uint64_t created)""")
s=s.replace("            : allocation(std::move(allocation))\n            , room", "            : allocation(std::move(allocation))\n            , createdUnixMs(created)\n            , room")
s=s.replace("        ManagedRoom allocation;\n        arena::domain::Room room;","""        ManagedRoom allocation;
        std::uint64_t createdUnixMs, startedUnixMs{0};
        arena::domain::Room room;""")
s=s.replace("        std::optional<ConnectionClock::time_point> expires;\n", """        std::optional<ConnectionClock::time_point> expires;
        std::shared_ptr<PersistenceAttempt> persistence;
        std::optional<ConnectionClock::time_point> retryAt;
        std::size_t admissionAttempts{0};
        bool persistenceAccepted{false}, persistenceBlocked{false};
""",1)
s=s.replace("        if (!online || !config.now || !config.maxRooms ||","""        if (!online || !config.now || !config.wallNow || !config.maxRooms ||
            !config.persistenceAdmissionAttempts ||
            config.persistenceAdmissionAttempts > 32 ||
            config.persistenceRetryBase <= std::chrono::milliseconds::zero() ||
            config.persistenceRetryMax < config.persistenceRetryBase ||
            config.persistenceRetryMax > std::chrono::minutes(1) ||""")
s=s.replace("            match.result\n        };","""            config.persistSettlement && match.phase != RoomPhase::Finished
                ? std::nullopt : match.result
        };""",1)
s=s.replace("                    command.settlementResult.emplace(*match->result);","""                    if (config.persistSettlement &&
                        match->phase != RoomPhase::Finished)
                        command.error = arena::protocol::ERR_UNAVAILABLE;
                    else
                        command.settlementResult.emplace(*match->result);""",1)
s=s.replace("        if (match.phase == RoomPhase::Playing)\n        {\n            transition(\n                match.battle,","""        result.createdUnixMs = match.createdUnixMs;
        result.startedUnixMs = match.startedUnixMs;
        result.finishedUnixMs = std::max(
            {match.createdUnixMs, match.startedUnixMs, wallMillis()});
        result.startedTick = match.startedTick;
        result.playedTicks = match.playedTicks;
        if (!config.persistSettlement && match.phase == RoomPhase::Playing)
        {
            transition(
                match.battle,""",1)
s=s.replace("        else\n            transition(\n                match.battle,\n                arena::domain::Battle::Event::Abort\n            );","""        else if (!config.persistSettlement)
            transition(
                match.battle,
                arena::domain::Battle::Event::Abort
            );""",1)
s=s.replace("        if (reason == SettlementReason::Completed)\n            ++counts.battlesCompleted;\n        else\n            ++counts.battlesAborted;","""        if (!config.persistSettlement)
        {
            if (reason == SettlementReason::Completed)
                ++counts.battlesCompleted;
            else
                ++counts.battlesAborted;
        }""",1)
s=s.replace("        if (!running)\n            return;\n        try\n        {\n            spdlog::info(\n                \"event=room_result", """        if (!running)
            return;
        if (config.persistSettlement)
            progressPersistence(id);
        if (!running)
            return;
        try
        {
            spdlog::info(
                "event=room_result""",1)
needle="""        online->finishMatch(id, match.allocation.matchId);
        if (!running)
            return;
        transition("""
replace="""        if (config.persistSettlement)
            transition(match.battle,
                match.result->reason == SettlementReason::Completed
                    ? arena::domain::Battle::Event::Finish
                    : arena::domain::Battle::Event::Abort);
        online->finishMatch(id, match.allocation.matchId);
        if (!running)
            return;
        transition("""
assert needle in s
s=s.replace(needle,replace,1)
s=s.replace("        match.phase = RoomPhase::Finished;\n        match.expires = expiry;","""        match.phase = RoomPhase::Finished;
        match.expires = expiry;
        if (config.persistSettlement)
        {
            ++counts.persistenceCommitted;
            if (match.result->reason == SettlementReason::Completed)
                ++counts.battlesCompleted;
            else
                ++counts.battlesAborted;
        }""",1)
s=s.replace("        if (match.phase == RoomPhase::Settling)\n            finish(id, match);","""        if (match.phase == RoomPhase::Settling)
        {
            if (config.persistSettlement)
                progressPersistence(id);
            else
                finish(id, match);
            if (!running)
                return;
            if (match.phase == RoomPhase::Settling)
            {
                for (const auto index : commands)
                {
                    auto& command = batch[index];
                    const auto auth = current(command);
                    if (!running)
                        return;
                    if (auth && participant(match, command) &&
                        command.statusComplete && !command.isReady)
                        command.statusResult.emplace(view(id, match));
                    else if (auth && participant(match, command) &&
                             command.snapshotComplete)
                        command.snapshotResult.emplace(actors.at(id)->snapshot());
                    else if (auth)
                        command.error = arena::protocol::ERR_UNAVAILABLE;
                }
                return;
            }
        }""",1)
s=s.replace("                match.phase = RoomPhase::Playing;\n                ++counts.battlesStarted;","""                match.phase = RoomPhase::Playing;
                match.startedUnixMs = std::max(match.createdUnixMs, wallMillis());
                ++counts.battlesStarted;""",1)
s=s.replace("        auto match = std::make_unique<ManagedMatch>(allocation);","""        auto match = std::make_unique<ManagedMatch>(allocation, wallMillis());""",1)
s=s.replace("            accepting = false;\n            running = false;","""            accepting = false;
            persistenceWake = {};
            persistenceWakePending = false;
            running = false;""",1)
s=s.replace("                online->finishMatch(id, match->allocation.matchId);","""                // Unacknowledged durable results retain registry fences until
                // registry shutdown; stop must not impersonate a commit.
                if (!config.persistSettlement || match->phase == RoomPhase::Finished)
                    online->finishMatch(id, match->allocation.matchId);""",1)
s=s.replace("    bool accepting{false};","""    bool accepting{false};
    /// Protected by mutex. At most one owner wake is queued for all acknowledgements.
    std::function<void(ConnectionScheduler::Action)> persistenceWake;
    bool persistenceWakePending{false};""",1)
s=s.replace("    state.accepting = true;\n}","""    state.persistenceWake = state.scheduler.defer;
    state.accepting = true;
}""",1)
p.write_text(s)
