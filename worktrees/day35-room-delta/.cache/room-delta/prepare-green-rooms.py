from pathlib import Path
root=Path.cwd();green=root/'.cache/room-delta/green';p=green/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text()
# New typed jobs share the existing control queue and physical accounting.
s=s.replace('        std::uint64_t roomSequence{0};\n','        std::uint64_t roomSequence{0};\n        RoomBuilder roomBuilder;\n        RoomBudget roomBudget;\n',1)
s=s.replace('        bool roomTurn{false}, bootstrap{false};\n','        bool roomTurn{false}, bootstrap{false};\n        std::shared_ptr<const AtomicJournal::Snapshot> predecessor;\n        std::vector<AtomicJournal::Mutation> expectedWrites;\n',1)
# Methods below inspect bounded values, never execute the builder before admission.
idx=s.index('    /** @brief Shares the exact queue restoration')
insert='''    static std::size_t encodedRoomBytes(const RoomDelta& delta)
    {
        std::size_t bytes = delta.reply ? delta.reply->ByteSizeLong() : 0;
        const auto add = [&](std::size_t amount)
        {
            if (amount > std::numeric_limits<std::size_t>::max() - bytes)
                throw std::bad_alloc();
            bytes += amount;
        };
        for (const auto& command : delta.commands)
            std::visit([&](const auto& value)
            {
                using T = std::decay_t<decltype(value)>;
                if constexpr (std::is_same_v<T, RoomApply>)
                {
                    add(value.owner.size());
                    add(value.image.checkpoint.size());
                    for (const auto& reply : value.replies)
                        add(reply.response.size());
                    if (value.replay)
                        add(value.replay->bytes.size());
                }
                else if constexpr (std::is_same_v<T, RoomArchivePublish>)
                {
                    if (!value.receipt ||
                        value.group >= value.receipt->pack().groups.size())
                        throw std::invalid_argument("invalid archive group");
                    const auto& pack = value.receipt->pack();
                    add(pack.digest.size());
                    const auto& group = pack.groups[value.group];
                    if (group.previous)
                        add(group.previous->digest.size());
                    for (const auto& record : group.records)
                    {
                        add(record.key.size());
                        add(record.value.size());
                    }
                    if (value.priorHead)
                        add(value.priorHead->reference.digest.size());
                }
                else if constexpr (!std::is_same_v<T, RoomPruneReceipts>)
                    throw std::invalid_argument("not a public room-local command");
            }, command);
        return bytes;
    }
    static void validateDelta(const Job& job, const RoomDelta& delta)
    {
        const auto bytes = encodedRoomBytes(delta);
        if (delta.commands.size() > job.roomBudget.commands ||
            bytes > job.roomBudget.bytes)
            throw std::bad_alloc();
    }
    bool canUseRoomOnly(
        const Snapshot& current, Clock::time_point now, std::int64_t wall
    ) const
    {
        if (maintenanceRequested != maintenanceCommitted ||
            !current.m_domain || !current.core.distributedRooms ||
            !current.core.rooms.actors.empty() ||
            !current.core.rooms.matches.empty() ||
            current.core.queue.metrics.queued ||
            (current.core.queue.lastNow && now < *current.core.queue.lastNow))
            return false;
        for (const auto& entry : current.core.registry.entries)
            if (entry.expiresAt <= wall ||
                (entry.snapshot.graceDeadline && now >= *entry.snapshot.graceDeadline))
                return false;
        for (const auto& entry : current.core.queue.entries)
            if (entry.reclaimFrom && elapsed(now, *entry.reclaimFrom, config.queue.retention))
                return false;
        for (const auto& transport : current.meta.transports())
            if (transport.lease_deadline_nanos() <= nanos(now))
                return false;
        for (const auto& receipt : current.meta.receipts())
            if (receipt.expires_nanos() <= nanos(now))
                return false;
        for (const auto& pending : current.meta.pending_rooms())
            if (pending.deadline_nanos() <= nanos(now))
                return false;
        for (const auto& delivery : current.meta.settlements())
            if (delivery.phase() == arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED &&
                delivery.retention_deadline_nanos() <= nanos(now))
                return false;
        return true;
    }
    std::shared_ptr<Snapshot> freezeRooms(
        const std::shared_ptr<const Snapshot>& source,
        const std::vector<RoomDirectoryCommand>& changes,
        Clock::time_point now,
        std::optional<RoomMigration::Candidate>& directoryCandidate
    )
    {
        auto planned = migration.plan(*source->directory, changes, nanos(now));
        if (!planned)
            throw std::invalid_argument("room-only directory candidate rejected");
        auto result = makeSnapshot(source->m_domain);
        result->revision = source->revision + 1;
        result->directory = source->directory;
        result->roomImages = projectImages(planned->planned(), source.get());
        // Core/meta are the exact validated immutable values. Changed
        // images still pass the complete cross-domain consistency check.
        if (!validMetadata(*result, config, &planned->planned()))
            throw std::invalid_argument("invalid room-only authority metadata");
        directoryCandidate.emplace(std::move(*planned));
        return result;
    }
''';s=s[:idx]+insert+s[idx:]
# The same cutoff routine accepts only values; the full path supplies its
# just-mutated registry and metadata, while a qualified continuation borrows.
a=s.index('    void appendRoomCutoffs(');b=s.index('    void advance(',a);part=s[a:b]
old='''        WorkingState& candidate,
        const RegistryCheckpoint& registry,''';new='''        const std::shared_ptr<const Snapshot>& base,
        const RegistryCheckpoint& registry,
        const arena::lobby_meta::Metadata& meta,
        Clock::time_point now, std::int64_t wall,
        std::vector<RoomDirectoryCommand>& roomChanges,''';assert old in part;part=part.replace(old,new)
part=part.replace('candidate.base','base').replace('candidate.roomChanges','roomChanges').replace('candidate.meta','meta').replace('candidate.now','now').replace('candidate.wallNow','wall');s=s[:a]+part+s[b:]
# One bounded whole-write proof is retained until the real commit callback.
needle='''        const auto accepted = store->commit(
''';insert='''        batch->predecessor = store->snapshot();
        if (batch->predecessor->revision != batch->snapshot->revision - 1)
        {
            writing = false;
            { std::lock_guard lock(mutex); counts.writeInFlight = false; }
            failJobs(batch->jobs, Error::OutcomeUnknown);
            fail();
            return;
        }
        std::size_t proofBytes = 4;
        for (const auto& mutation : mutations)
        {
            const auto bytes = mutation.key.size() +
                (mutation.value ? mutation.value->size() : 0) + 16;
            if (bytes > config.journal.maxRecordBytes ||
                proofBytes > config.journal.maxRecordBytes - bytes)
                throw std::bad_alloc();
            proofBytes += bytes;
        }
        batch->expectedWrites = mutations;
        std::sort(batch->expectedWrites.begin(), batch->expectedWrites.end(),
            [](const auto& a, const auto& b) { return a.key < b.key; });
''';assert s.count(needle)==1;s=s.replace(needle,insert+needle,1)
needle='''                    auto directory = self->migration.publish(
''';insert='''                    const auto durable = self->store->snapshot();
                    if (!durable->verifiesTransition(
                            *batch->predecessor, batch->expectedWrites))
                    {
                        self->failJobs(batch->jobs, Error::OutcomeUnknown);
                        self->fail();
                        return;
                    }
''';assert s.count(needle)==1;s=s.replace(needle,insert+needle,1)
# Release reservation after delivery, exactly when the existing pending
# count stops representing that physical completion.
needle='''        --counts.pending;
        if (job->atTick)''';repl='''        --counts.pending;
        if (job->roomBuilder)
            pendingRoomBytes -= job->roomBudget.bytes;
        if (job->atTick)''';assert needle in s;s=s.replace(needle,repl,1)
# Replace transact preparation, preserving its later cancel/stop/admit paths.
a=s.index('            auto candidate = working(source, &frozen);',s.index('    void transact('));b=s.index('            auto batch = std::make_shared<Batch>();',a)
new='''            if (frozen.wall < 0 || frozen.wall >
                std::chrono::duration_cast<std::chrono::seconds>(
                    std::chrono::system_clock::duration::max()).count())
                throw std::invalid_argument("invalid authority wall clock");
            const bool roomOnly = std::all_of(jobs.begin(), jobs.end(),
                [](const auto& job) { return bool(job->roomBuilder); }) &&
                canUseRoomOnly(*source, frozen.now, frozen.wall);
            std::unique_ptr<WorkingState> candidate;
            std::vector<RoomDirectoryCommand> roomChanges;
            if (!roomOnly)
                candidate = working(source, &frozen);
            auto& changes = roomOnly ? roomChanges : candidate->roomChanges;
            std::set<RoomIdentity> selectedRooms;
            slots.reserve(jobs.size());
            for (std::size_t index = 0; index < jobs.size(); ++index)
            {
                const auto& job = jobs[index];
                auto slot = std::make_shared<CaptureSlot>();
                if (job->roomBuilder)
                {
                    auto delta = job->roomBuilder(*source, frozen.now, frozen.wall);
                    validateDelta(*job, delta);
                    std::set<RoomIdentity> rooms;
                    for (const auto& command : delta.commands)
                        rooms.insert(std::visit([](const auto& value)
                            { return value.room; }, command));
                    const bool overlap = std::any_of(rooms.begin(), rooms.end(),
                        [&](const auto& id) { return selectedRooms.contains(id); });
                    if (overlap)
                    {
                        // A later builder must observe the first room's ACK.
                        // Put its FIFO suffix back before any candidate state
                        // or scheduling admission has escaped this turn.
                        std::lock_guard lock(mutex);
                        auto prepared = controlJobs;
                        for (auto it = jobs.rbegin();
                             it != std::make_reverse_iterator(jobs.begin() + index); ++it)
                            prepared.push_front(*it);
                        controlJobs.swap(prepared);
                        jobs.resize(index);
                        break;
                    }
                    selectedRooms.insert(rooms.begin(), rooms.end());
                    changes.insert(changes.end(),
                        std::make_move_iterator(delta.commands.begin()),
                        std::make_move_iterator(delta.commands.end()));
                    slot->reply.emplace(std::move(delta.reply));
                }
                else
                    job->mutation(*candidate, [slot](Reply reply)
                    {
                        if (!slot->open) return;
                        if (slot->reply) slot->invalid = true;
                        else slot->reply.emplace(std::move(reply));
                    });
                slots.push_back(std::move(slot));
            }
            std::vector<ScheduledAdmission> scheduled;
            std::vector<RoomIdentity> blocked;
            std::optional<RoomIdentity> after;
            if (tick)
            {
                scheduled.reserve(config.directoryLimits.maxCommands);
                blocked.reserve(schedules.size());
                if (maintenance)
                    advance(*candidate);
            }
            std::optional<RegistryCheckpoint> capturedRegistry;
            if (!roomOnly)
                capturedRegistry = candidate->online->checkpoint();
            const auto& registry = roomOnly ? source->core.registry : *capturedRegistry;
            if (tick)
            {
                appendRoomCutoffs(source, registry,
                    roomOnly ? source->meta : candidate->meta,
                    frozen.now, frozen.wall, changes, scheduled, blocked, after);
                if (!maintenance && jobs.empty() && changes.empty())
                {
                    for (const auto id : blocked)
                        if (auto found = schedules.find(id); found != schedules.end())
                            found->second.blockedRevision = source->revision;
                    resume();
                    return;
                }
            }
            if (!roomOnly)
                reconcileTransports(*candidate, registry);
            for (const auto& slot : slots)
                if (!slot->reply || slot->invalid ||
                    (slot->reply->has_value() &&
                     slot->reply->value().ByteSizeLong() > authorityCodecMaxBytes))
                    throw std::invalid_argument("mutation did not capture exactly one bounded reply");
            std::optional<RoomMigration::Candidate> roomDirectoryCandidate;
            std::shared_ptr<Snapshot> next;
            std::vector<AtomicJournal::Mutation> mutations;
            if (roomOnly)
            {
                next = freezeRooms(source, changes, frozen.now, roomDirectoryCandidate);
                mutations = roomDirectoryCandidate->mutations();
                if (mutations.empty())
                    mutations.push_back({std::string(coreKey), source->m_domain->encodedCore});
            }
            else
            {
                auto frozenView = freeze(*candidate, std::move(*capturedRegistry),
                    source->revision + 1, source.get());
                mutations = encode(frozenView, candidate.get());
                next = std::move(frozenView.snapshot);
            }
''';s=s[:a]+new+s[b:]
old='''            batch->directoryCandidate = std::move(
                candidate->m_aux->directoryCandidate
            );''';new='''            batch->directoryCandidate = roomOnly
                ? std::move(roomDirectoryCandidate)
                : std::move(candidate->m_aux->directoryCandidate);''';assert old in s;s=s.replace(old,new,1)
s=s.replace('            batch->revoked = candidate->m_aux->revoked;','            if (candidate)\n                batch->revoked = candidate->m_aux->revoked;',1)
# Adjacent typed controls form a finite FIFO prefix; a generic job is a
# barrier. No atTick submission can be mistaken for a pure builder.
old='''                jobs.reserve(1);
                jobs.push_back(std::move(controlJobs.front()));
                controlJobs.pop_front();'''
new='''                if (!controlJobs.front()->roomBuilder)
                {
                    jobs.reserve(1);
                    jobs.push_back(std::move(controlJobs.front()));
                    controlJobs.pop_front();
                }
                else
                {
                    std::size_t commands = 0, bytes = 0;
                    const auto limit = std::max<std::size_t>(1,
                        std::min(config.maxPending, config.directoryLimits.maxCommands / 2));
                    jobs.reserve(std::min(limit, controlJobs.size()));
                    while (!controlJobs.empty() && jobs.size() < limit &&
                           controlJobs.front()->roomBuilder)
                    {
                        const auto& budget = controlJobs.front()->roomBudget;
                        if (budget.commands > config.directoryLimits.maxCommands - commands ||
                            budget.bytes > config.journal.maxRecordBytes - bytes)
                            break;
                        commands += budget.commands;
                        bytes += budget.bytes;
                        jobs.push_back(std::move(controlJobs.front()));
                        controlJobs.pop_front();
                    }
                }''';assert old in s;s=s.replace(old,new,1)
# Source-private reservation state has the same mutex owner as pending counts.
needle='    std::deque<std::shared_ptr<Job>> controlJobs, roomJobs;';assert needle in s;s=s.replace(needle,needle+'\n    std::size_t pendingRoomBytes{0};',1)
a=s.index('std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>\nLobbyAuthority::submitRooms(');b=s.index('void LobbyAuthority::requestTick()',a)
new='''std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitRooms(
    RoomBudget budget, RoomBuilder builder,
    Clock::time_point deadline, Completion completion
)
try
{
    if (!builder || !completion || !budget.commands || !budget.bytes)
        return std::unexpected(Error::InvalidState);
    auto state = m_state;
    if (budget.commands > state->config.directoryLimits.maxCommands ||
        budget.bytes > state->config.journal.maxRecordBytes ||
        budget.bytes > state->config.journal.maxPendingBytes)
        return std::unexpected(Error::Capacity);
    auto cancelled = std::make_shared<std::atomic<bool>>(false);
    auto job = std::make_shared<State::Job>();
    job->complete = std::move(completion);
    job->deadline = deadline;
    job->cancelled = cancelled;
    job->atTick = false;
    job->roomBuilder = std::move(builder);
    job->roomBudget = budget;
    Cancellation cancel = [cancelled]
    { cancelled->store(true, std::memory_order_release); };
    {
        std::lock_guard lock(state->mutex);
        if (!state->counts.ready || state->stopping.load())
            return std::unexpected(Error::Unavailable);
        const auto controls = state->counts.pending - state->counts.roomPending;
        if (controls >= state->config.maxPending ||
            budget.bytes > state->config.journal.maxPendingBytes - state->pendingRoomBytes)
        {
            ++state->counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        state->controlJobs.push_back(job);
        ++state->counts.pending;
        state->pendingRoomBytes += budget.bytes;
        try { state->scheduleLocked(); }
        catch (...)
        {
            state->controlJobs.pop_back();
            --state->counts.pending;
            state->pendingRoomBytes -= budget.bytes;
            return std::unexpected(Error::Capacity);
        }
    }
    return cancel;
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
''';s=s[:a]+new+s[b:]
# Explicit iterator/type utilities introduced by the typed value path.
s=s.replace('#include <algorithm>','#include <algorithm>\n#include <iterator>\n#include <type_traits>',1)
p.write_text(s)
print('cache-only GREEN typed preparation, maintenance gate, finite batching and whole-write publication proof prepared')