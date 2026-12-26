from pathlib import Path
import difflib,json,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-fairness/authority-scheduler-proposal'
src=(out/'LobbyAuthority.cpp').read_text()
hdr=(out/'LobbyAuthority.h').read_text()
def replace(old,new):
 global src
 assert src.count(old)==1, old[:100]
 src=src.replace(old,new)
replace('        bool atTick;\n    };\n    struct Batch','        bool atTick;\n        std::uint64_t roomSequence{0};\n    };\n    struct ScheduledAdmission\n    {\n        RoomIdentity room;\n        std::uint64_t ordinal, logical;\n        Clock::time_point due;\n    };\n    struct ScheduleCell\n    {\n        std::optional<Clock::time_point> firstDue;\n        std::uint64_t observedDue{0}, admitted{0}, manualTarget{0};\n        std::uint64_t blockedRevision{0};\n        std::optional<ScheduledAdmission> pending;\n    };\n    struct Batch')
replace('        bool bootstrap{false};\n    };','        std::vector<ScheduledAdmission> scheduled;\n        std::optional<RoomIdentity> cutoffAfter;\n        std::uint64_t maintenanceThrough{0};\n        bool roomTurn{false}, bootstrap{false};\n    };')
start=src.index('    void armTick()\n')
end=src.index('    bool tickWork(',start)
src=src[:start]+r'''    static constexpr auto tickPeriod = std::chrono::milliseconds(50);
    static void addCounter(std::uint64_t& value, std::uint64_t amount)
    {
        if (amount > UINT64_MAX - value)
            throw std::overflow_error("authority schedule counter exhausted");
        value += amount;
    }
    static Clock::time_point nextDueAfter(
        Clock::time_point origin, Clock::time_point now
    )
    {
        if (now < origin)
            throw std::overflow_error("authority steady clock regressed");
        const auto periods = (now - origin) / tickPeriod;
        const auto available = (Clock::time_point::max() - origin) /
                               tickPeriod;
        if (periods >= available)
            throw std::overflow_error("authority schedule time exhausted");
        return origin + tickPeriod * (periods + 1);
    }
    static std::uint64_t dueOrdinalAt(
        Clock::time_point first, Clock::time_point now
    )
    {
        if (now < first)
            return 0;
        return static_cast<std::uint64_t>((now - first) / tickPeriod) + 1;
    }
    static Clock::time_point dueAt(
        Clock::time_point first, std::uint64_t ordinal
    )
    {
        const auto available = (Clock::time_point::max() - first) /
                               tickPeriod;
        if (!ordinal || ordinal - 1 >
                            static_cast<std::uint64_t>(available))
            throw std::overflow_error("authority schedule ordinal exhausted");
        return first + tickPeriod * (ordinal - 1);
    }
    static bool pendingTick(const RoomRouteRecord& route)
    {
        return std::any_of(
            route.inbox.begin(), route.inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
    }
    static bool manualPending(const Snapshot& source, RoomIdentity id)
    {
        return std::any_of(
            source.meta.pending_rooms().begin(),
            source.meta.pending_rooms().end(),
            [id](const auto& pending)
            {
                return !pending.match_id() &&
                       pending.room_id() == id.room &&
                       pending.incarnation() == id.incarnation;
            }
        );
    }
    void refreshSchedules(
        const Snapshot& source, Clock::time_point now
    )
    {
        for (auto it = schedules.begin(); it != schedules.end();)
            if (!source.roomImages.contains(it->first) ||
                manualPending(source, it->first))
                it = schedules.erase(it);
            else
                ++it;
        std::uint64_t newlyDue = 0;
        for (const auto& [id, image] : source.roomImages)
        {
            (void)image;
            if (manualPending(source, id))
                continue;
            auto [position, inserted] = schedules.try_emplace(id);
            auto& cell = position->second;
            if (inserted && scheduleOrigin)
                cell.firstDue = nextDueAfter(*scheduleOrigin, now);
            const auto* route = source.directory->find(id);
            if (cell.firstDue && route &&
                route->lifecycle == RoomRouteLifecycle::Active)
            {
                const auto target = dueOrdinalAt(*cell.firstDue, now);
                if (target < cell.observedDue)
                    throw std::overflow_error("authority steady clock regressed");
                addCounter(newlyDue, target - cell.observedDue);
                cell.observedDue = target;
            }
        }
        std::lock_guard lock(mutex);
        addCounter(counts.autoDue, newlyDue);
        counts.pendingAutoDebt = counts.autoDue - counts.autoApplied;
    }
    void signalRound(bool manual)
    {
        addCounter(maintenanceRequested, 1);
        schedulingBlockedRevision = 0;
        {
            std::lock_guard lock(mutex);
            roomDueThrough = lastRoomSequence;
        }
        const auto source = published.load(std::memory_order_acquire);
        if (!source)
            return;
        refreshSchedules(*source, Clock::now());
        for (auto& [id, cell] : schedules)
        {
            cell.blockedRevision = 0;
            if (!manual)
                continue;
            const auto* route = source->directory->find(id);
            if (!route)
                continue;
            // An already durable pending tick satisfies this pulse.
            if (pendingTick(*route))
                continue;
            if (route->admittedTick == UINT64_MAX)
                throw std::overflow_error("authority logical cutoff exhausted");
            cell.manualTarget = std::max(
                cell.manualTarget, route->admittedTick + 1
            );
        }
    }
    bool scheduledRoomWork(const Snapshot& source) const
    {
        if (schedulingBlockedRevision == source.revision)
            return false;
        if (maintenanceRequested != maintenanceCommitted)
            return true;
        for (const auto& [id, cell] : schedules)
        {
            const auto* route = source.directory->find(id);
            if (route && cell.blockedRevision != source.revision &&
                (cell.manualTarget > route->admittedTick ||
                 cell.observedDue > cell.admitted) &&
                !pendingTick(*route))
                return true;
        }
        return false;
    }
    bool completeScheduling(
        const Batch& batch, Clock::time_point acknowledged
    ) noexcept
    {
        for (const auto& admitted : batch.scheduled)
        {
            const auto found = schedules.find(admitted.room);
            if (found == schedules.end() || found->second.pending ||
                found->second.admitted == UINT64_MAX ||
                admitted.ordinal != found->second.admitted + 1)
                return false;
            found->second.admitted = admitted.ordinal;
            found->second.pending = admitted;
        }
        std::uint64_t applied = 0, maximumLag = 0;
        for (auto& [id, cell] : schedules)
        {
            const auto* route = batch.snapshot->directory->find(id);
            if (!route)
                continue;
            if (cell.manualTarget <= route->admittedTick)
                cell.manualTarget = 0;
            if (!cell.pending ||
                route->image.logicalTick < cell.pending->logical)
                continue;
            if (acknowledged < cell.pending->due)
                return false;
            const auto lag = std::chrono::duration_cast<
                std::chrono::nanoseconds>(
                acknowledged - cell.pending->due
            ).count();
            maximumLag = std::max(
                maximumLag, static_cast<std::uint64_t>(lag)
            );
            ++applied;
            cell.pending.reset();
        }
        if (batch.cutoffAfter)
            cutoffAfter = batch.cutoffAfter;
        maintenanceCommitted = std::max(
            maintenanceCommitted, batch.maintenanceThrough
        );
        std::lock_guard lock(mutex);
        if (batch.scheduled.size() > UINT64_MAX - counts.autoAdmitted ||
            applied > UINT64_MAX - counts.autoApplied)
            return false;
        counts.autoAdmitted += batch.scheduled.size();
        counts.autoApplied += applied;
        counts.pendingAutoDebt = counts.autoDue - counts.autoApplied;
        counts.maxAutoAckLagNanos = std::max(
            counts.maxAutoAckLagNanos, maximumLag
        );
        return true;
    }
    void armTick()
    {
        if (!config.autoTicks || stopping.load())
            return;
        const auto now = Clock::now();
        if (!scheduleOrigin)
            scheduleOrigin = now;
        tickTimer.expires_at(nextDueAfter(*scheduleOrigin, now));
        tickTimer.async_wait(
            [self = shared_from_this()](auto error)
            {
                if (error || self->stopping.load())
                    return;
                try
                {
                    self->signalRound(false);
                    self->armTick();
                    self->pump();
                }
                catch (...)
                {
                    self->fail();
                }
            }
        );
    }
''' +src[end:]
replace('    void appendRoomCutoffs(WorkingState& candidate)\n','    void appendRoomCutoffs(\n        WorkingState& candidate,\n        std::vector<ScheduledAdmission>& scheduled,\n        std::optional<RoomIdentity>& after\n    )\n')
replace('''            const bool manualPending = std::any_of(''','''            auto selected = schedules.find(id);
            if (selected == schedules.end())
                continue;
            auto& cell = selected->second;
            const auto* admittedRoute = candidate.base->directory->find(id);
            if (!admittedRoute ||
                cell.blockedRevision == candidate.base->revision ||
                (cell.manualTarget <= admittedRoute->admittedTick &&
                 cell.observedDue <= cell.admitted))
                continue;
            // A non-progressing room waits for a new publication or pulse.
            cell.blockedRevision = candidate.base->revision;
            const bool manualPending = std::any_of(''')
replace('''            cutoffAfter = id;
            if (candidate.roomChanges.size() ==''','''            if (cell.observedDue > cell.admitted)
                scheduled.push_back(
                    {id, cell.admitted + 1, logical,
                     dueAt(*cell.firstDue, cell.admitted + 1)}
                );
            after = id;
            if (candidate.roomChanges.size() ==''')
replace('''        appendRoomCutoffs(candidate);
    }
    std::shared_ptr<Snapshot> freeze(''','''    }
    std::shared_ptr<Snapshot> freeze(''')
replace('''                    logRoomPublications(batch->roomEvents);''','''                    if (!self->completeScheduling(*batch, Clock::now()))
                    {
                        self->failJobs(batch->jobs, Error::OutcomeUnknown);
                        self->fail();
                        return;
                    }
                    logRoomPublications(batch->roomEvents);''')
replace('''                    self->failJobs(batch->jobs, error);
                    if (batch->bootstrap ||''','''                    self->failJobs(batch->jobs, error);
                    if (batch->roomTurn)
                        self->schedulingBlockedRevision =
                            batch->snapshot->revision - 1;
                    if (batch->bootstrap ||''')
replace('''        if (!accepted)
        {
            writing = false;''','''        if (!accepted)
        {
            if (batch->roomTurn)
                schedulingBlockedRevision = batch->snapshot->revision - 1;
            writing = false;''')
replace('''    catch (...)
    {
        writing = false;
        {
            std::lock_guard lock(mutex);''','''    catch (...)
    {
        if (batch->roomTurn)
            schedulingBlockedRevision = batch->snapshot->revision - 1;
        writing = false;
        {
            std::lock_guard lock(mutex);''')
replace('''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        std::vector<std::shared_ptr<CaptureSlot>> slots;''','''    void transact(std::vector<std::shared_ptr<Job>> jobs, bool tick)
    {
        const auto maintenanceThrough = tick ? maintenanceRequested : 0;
        const bool maintenance = tick &&
                                 maintenanceThrough > maintenanceCommitted;
        std::vector<std::shared_ptr<CaptureSlot>> slots;''')
replace('''            if (tick && jobs.empty() &&
                !tickWork(*source, frozen.now, frozen.wall))
            {
                resume();
                return;
            }''','''            if (maintenance && jobs.empty() &&
                !tickWork(*source, frozen.now, frozen.wall))
            {
                maintenanceCommitted = maintenanceThrough;
                resume();
                return;
            }''')
replace('''            if (tick)
                advance(*candidate);
            reconcileTransports(*candidate);''','''            std::vector<ScheduledAdmission> scheduled;
            std::optional<RoomIdentity> after;
            if (tick)
            {
                scheduled.reserve(config.directoryLimits.maxCommands);
                if (maintenance)
                    advance(*candidate);
                appendRoomCutoffs(*candidate, scheduled, after);
                if (!maintenance && jobs.empty() &&
                    candidate->roomChanges.empty())
                {
                    resume();
                    return;
                }
            }
            reconcileTransports(*candidate);''')
replace('''            batch->snapshot = next;
            batch->roomEvents = roomPublicationEvents(*source, *next);''','''            batch->snapshot = next;
            batch->scheduled = std::move(scheduled);
            batch->cutoffAfter = after;
            batch->maintenanceThrough = maintenanceThrough;
            batch->roomTurn = tick;
            batch->roomEvents = roomPublicationEvents(*source, *next);''')
replace('''                if (tick)
                    tickDue = true;
                resume();''','''                if (tick)
                    for (auto& [id, cell] : schedules)
                    {
                        (void)id;
                        cell.blockedRevision = 0;
                    }
                resume();''')
replace('''        catch (const std::bad_alloc&)
        {
            closeSlots(slots);''','''        catch (const std::overflow_error&)
        {
            closeSlots(slots);
            failJobs(jobs, Error::InvalidState);
            fail();
        }
        catch (const std::bad_alloc&)
        {
            closeSlots(slots);''')
replace('''        if (tickRequested.exchange(false))
            tickDue = true;
        std::vector<std::shared_ptr<Job>> jobs;''','''        const auto source = published.load(std::memory_order_acquire);
        if (!source)
            return;
        refreshSchedules(*source, Clock::now());
        if (tickRequested.exchange(false))
            signalRound(true);
        const bool roomWork = scheduledRoomWork(*source);
        std::vector<std::shared_ptr<Job>> jobs;''')
replace('''            if (tickDue && (controlJobs.empty() || !lastWasTick))''','''            const bool eligibleJobs =
                !roomJobs.empty() &&
                roomJobs.front()->roomSequence <= roomDueThrough &&
                schedulingBlockedRevision != source->revision;
            if ((roomWork || eligibleJobs) &&
                (controlJobs.empty() || !lastWasTick))''')
replace('''                const auto count = std::min(
                    roomJobs.size(),
                    batchLimit
                );''','''                std::size_t count = 0;
                while (count < roomJobs.size() && count < batchLimit &&
                       roomJobs[count]->roomSequence <= roomDueThrough)
                    ++count;''')
replace('''                tick = true;
                tickDue = false;''','''                tick = true;''')
replace('''    std::optional<RoomIdentity> cutoffAfter;
    std::shared_ptr<const RoomDirectory> initialDirectory;''','''    std::optional<RoomIdentity> cutoffAfter;
    // Rebuilt after recovery: unadmitted old-generation due is not durable.
    std::optional<Clock::time_point> scheduleOrigin;
    std::map<RoomIdentity, ScheduleCell> schedules;
    std::uint64_t maintenanceRequested{0}, maintenanceCommitted{0},
        schedulingBlockedRevision{0};
    std::shared_ptr<const RoomDirectory> initialDirectory;''')
replace('''    std::deque<std::shared_ptr<Job>> controlJobs, roomJobs;
    std::atomic<bool> stopping{false}, tickRequested{false};
    bool writing{false}, wakeQueued{false}, tickDue{false},
        lastWasTick{false};''','''    std::deque<std::shared_ptr<Job>> controlJobs, roomJobs;
    std::uint64_t lastRoomSequence{0}, roomDueThrough{0};
    std::atomic<bool> stopping{false}, tickRequested{false};
    bool writing{false}, wakeQueued{false}, lastWasTick{false};''')
replace('''        (atTick ? state->roomJobs : state->controlJobs)
            .push_back(job);''','''        if (atTick)
        {
            if (state->lastRoomSequence == UINT64_MAX)
                return std::unexpected(Error::Capacity);
            job->roomSequence = state->lastRoomSequence + 1;
        }
        (atTick ? state->roomJobs : state->controlJobs)
            .push_back(job);
        if (atTick)
            state->lastRoomSequence = job->roomSequence;''')
# The sequence need not be rolled back on post failure: a gap carries no job or tick.
hdr=hdr.replace('''        AtomicJournal::Stats journal;
''','''        /// Automatic steady-clock due in this process generation.
        /// Unacknowledged due remains debt, including on shutdown.
        std::uint64_t autoDue{0}, autoAdmitted{0}, autoApplied{0},
            pendingAutoDebt{0}, maxAutoAckLagNanos{0};
        AtomicJournal::Stats journal;
''')
hdr=hdr.replace('''    /** @brief Coalesces one explicit logical cutoff, including in
     * manual tick mode. */''','''    /** @brief Coalesces one logical round over the currently eligible
     * rooms, including in manual mode. Finite WAL batches continue
     * that round; an already pending tick satisfies its room target.
     * An unadmitted pulse is not a durable restart obligation. */''')
(out/'LobbyAuthority-green.cpp').write_text(src)
(out/'LobbyAuthority-green.h').write_text(hdr)
(out/'implementation.patch').write_text(''.join(difflib.unified_diff((out/'LobbyAuthority.cpp').read_text().splitlines(True),src.splitlines(True),fromfile='a/services/lobby/src/LobbyAuthority.cpp',tofile='b/services/lobby/src/LobbyAuthority.cpp'))+''.join(difflib.unified_diff((out/'LobbyAuthority.h').read_text().splitlines(True),hdr.splitlines(True),fromfile='a/services/lobby/include/lobby/LobbyAuthority.h',tofile='b/services/lobby/include/lobby/LobbyAuthority.h')))
print(json.dumps({'cache':str(out),'sourceBytes':len(src),'headerBytes':len(hdr)}))
