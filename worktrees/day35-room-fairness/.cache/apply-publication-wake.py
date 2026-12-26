from pathlib import Path
import hashlib,json,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
cache=root/'.cache/day35-observability/publication-wake'
cache.mkdir(exist_ok=True)
paths=['services/lobby/include/lobby/LobbyAuthority.h','services/lobby/src/LobbyAuthority.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/LobbyAuthorityTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()=='bcaf78e0161740759d6efeb5f90a2d20fa9ac836'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
sha=lambda x:hashlib.sha256(x).hexdigest()
manifest={'base':'bcaf78e0161740759d6efeb5f90a2d20fa9ac836','before':{}}
for p in paths:
 data=(root/p).read_bytes();manifest['before'][p]=sha(data);target=cache/'before'/p;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
(cache/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
def replace(p,old,new):
 s=(root/p).read_text();assert s.count(old)==1,(p,old[:80],s.count(old));(root/p).write_text(s.replace(old,new))
h=paths[0]
replace(h,'    /** @brief Admits one bounded transaction; synchronous rejection', '''    /** @brief Borrows the sole optional publication wake slot.
     * A ready snapshot causes an immediate catch-up outside the mutex;
     * otherwise recovery notifies when ready. Successful WAL publications
     * notify after their complete proof. The callback may run on the
     * registering thread or owner and must only request nonblocking work.
     * Exceptions cannot undo publication. Capacity preserves an existing
     * subscriber; callers may keep polling and retry later.
     * Cancellation disables only this entry and releases its stored
     * callback. A callback already acquired by a publisher may finish
     * later, so external state requires weak or otherwise safe ownership.
     */
    std::expected<Cancellation, Error>
    subscribePublications(std::function<void()> notify);
    /** @brief Admits one bounded transaction; synchronous rejection''')
p=paths[1]
replace(p,'    struct CaptureSlot\n', '''    /** @brief Owns one optional wake callback independently of its caller. */
    struct Publication
    {
        /// Immutable callable may be acquired by publication before cancel.
        const std::function<void()> notify;
        /// Cancellation is nonblocking and fences only this generation.
        std::atomic<bool> enabled{true};
        explicit Publication(std::function<void()> callback)
            : notify(std::move(callback))
        {
        }
    };
    /** @brief Isolates optional wake failures from already durable state. */
    void notifyPublication(const std::shared_ptr<Publication>& entry) noexcept
    {
        if (!entry || !entry->enabled.load(std::memory_order_acquire))
            return;
        try
        {
            entry->notify();
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            ++counts.callbackFailures;
        }
    }
    /** @brief Acquires the bounded slot before invoking outside the mutex. */
    void notifyPublication() noexcept
    {
        std::shared_ptr<Publication> entry;
        {
            std::lock_guard lock(mutex);
            entry = publication;
        }
        notifyPublication(entry);
    }
    struct CaptureSlot
''')
replace(p,'                    logRoomPublications(batch->roomEvents);','                    self->notifyPublication();\n                    logRoomPublications(batch->roomEvents);')
replace(p,'            counts.ready = !stopping.load();\n        }\n        if (stopping.load())','            counts.ready = !stopping.load();\n        }\n        notifyPublication();\n        if (stopping.load())')
replace(p,'    Stats counts;\n    std::shared_ptr<AtomicJournal> store;','    Stats counts;\n    /// One optional subscriber; cancellation and replacement use entry identity.\n    std::shared_ptr<Publication> publication;\n    std::shared_ptr<AtomicJournal> store;')
replace(p,'std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>\nLobbyAuthority::submit(','''std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::subscribePublications(std::function<void()> notify)
try
{
    if (!notify)
        return std::unexpected(Error::InvalidState);
    const auto state = m_state;
    auto entry = std::make_shared<State::Publication>(std::move(notify));
    Cancellation cancel = [weakState = std::weak_ptr<State>(state),
                           weakEntry = std::weak_ptr<State::Publication>(entry)]() noexcept
    {
        if (const auto current = weakEntry.lock())
        {
            current->enabled.store(false, std::memory_order_release);
            if (const auto owner = weakState.lock())
            {
                std::lock_guard lock(owner->mutex);
                if (owner->publication == current)
                    owner->publication.reset();
            }
            // current keeps arbitrary callback destruction outside the mutex.
        }
    };
    bool catchUp = false;
    {
        std::lock_guard lock(state->mutex);
        if (state->stopping.load() || state->counts.failed)
            return std::unexpected(Error::Unavailable);
        if (state->publication && state->publication->enabled.load())
            return std::unexpected(Error::Capacity);
        state->publication = entry;
        catchUp = state->counts.ready && state->published.load();
    }
    if (catchUp)
        state->notifyPublication(entry);
    return cancel;
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submit(''')
p=paths[2]
replace(p,'    /** @brief Batches ready completions behind one existing owner\n     * wake. */', '''    /** @brief Posts a publication hint without synchronous owner reentry. */
    void publicationWake() noexcept
    {
        std::lock_guard lock(mutex);
        if (stopping.load() || wakePosted.exchange(true))
            return;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    self->wakePosted.store(false);
                    self->pass();
                }
            );
        }
        catch (...)
        {
            // Publication owns no loan here; the existing poll retries work.
            wakePosted.store(false);
        }
    }
    /** @brief Retries the optional slot only from an accepted owner pass. */
    void watchPublications()
    {
        {
            std::lock_guard lock(mutex);
            if (publicationCancellation || stopping.load())
                return;
        }
        auto registered = authority.subscribePublications(
            [weak = weak_from_this()]
            {
                if (const auto state = weak.lock())
                    state->publicationWake();
            }
        );
        if (!registered)
            return; // An occupied slot or allocation failure preserves polling.
        Authority::Cancellation cancel;
        {
            std::lock_guard lock(mutex);
            if (stopping.load())
                cancel = std::move(*registered);
            else
                publicationCancellation = std::move(*registered);
        }
        if (cancel)
            cancel();
    }
    /** @brief Batches ready completions behind one existing owner
     * wake. */''')
replace(p,'            JobScope scope(*this, 0);\n            probeNodes();','            watchPublications();\n            JobScope scope(*this, 0);\n            probeNodes();')
replace(p,'    mutable std::mutex mutex;\n    /// Guards the published statistics', '    mutable std::mutex mutex;\n    /// Protected with stop/post admission; the callable owns no Coordinator.\n    Authority::Cancellation publicationCancellation;\n    /// Guards the published statistics')
replace(p,'    if (state->stopping.exchange(true))\n        return;\n    try\n    {\n        state->client.stop();', '''    Authority::Cancellation cancel;
    {
        std::lock_guard lock(state->mutex);
        if (state->stopping.exchange(true))
            return;
        cancel = std::move(state->publicationCancellation);
    }
    if (cancel)
        cancel();
    try
    {
        state->client.stop();''')
print('APPLIED_3_SOURCE_NO_BUILD')