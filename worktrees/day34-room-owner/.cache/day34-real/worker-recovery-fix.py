from pathlib import Path
p=Path('services/room/worker/src/RoomWorker.cpp');s=p.read_text()
needle='''    struct Job
    {'''
assert needle in s;s=s.replace(needle,'''    struct Recovery
    {
        std::map<std::string, std::string> values;
        Numbers numbers;
        std::vector<Journal::Mutation> mutations;
        std::size_t next{0};
    };
    struct Job
    {''',1)
s=s.replace('''                         !record.active() && record.has_image())''','''                         !record.active() &&
                         (record.has_image() || record.worker_id() != workerId))''',1)
s=s.replace('''            else
                check(!stage && !record.active());''','''            else
                check(!record.active());''',1)
needle='''    bool intent() const
    {'''
assert needle in s
s=s.replace(needle,'''    /** @brief Quarantines startup if private cache normalization cannot commit. */
    void recoveryFailed() noexcept
    {
        stopping.store(true);
        server->stop();
        busy = false;
        pump();
    }
    /** @brief Retains old epoch fences while releasing previous-instance images.
     * Each bounded batch must receive its real journal ACK before readiness.
     * A crash between batches leaves valid fences and remaining old images;
     * the next instance validates and resumes normalization.
     */
    void writeRecovery(const std::shared_ptr<Recovery>& recovery) noexcept
    {
        try
        {
            if (stopping.load())
            {
                busy = false;
                pump();
                return;
            }
            if (recovery->next == recovery->mutations.size())
            {
                values.swap(recovery->values);
                {
                    std::lock_guard lock(mutex);
                    numbers = recovery->numbers;
                }
                initialized.store(true, std::memory_order_release);
                busy = false;
                pump();
                return;
            }
            // Image-free records contain only bounded identifiers and fences.
            // 256 records fit both the four-MiB frame and pending-byte bound.
            const auto count = std::min<std::size_t>(256, recovery->mutations.size() - recovery->next);
            std::vector<Journal::Mutation> batch;
            batch.reserve(count);
            for (std::size_t i = 0; i < count; ++i)
                batch.push_back(recovery->mutations[recovery->next + i]);
            recovery->next += count;
            if (!journal->commit(journal->snapshot()->revision, std::move(batch),
                [self = shared_from_this(), recovery](auto result)
                {
                    if (!result)
                        self->recoveryFailed();
                    else
                        self->writeRecovery(recovery);
                }))
                recoveryFailed();
        }
        catch (...)
        {
            recoveryFailed();
        }
    }
    void releaseRecoveredImages() noexcept
    {
        try
        {
            auto recovery = std::make_shared<Recovery>();
            recovery->values = values;
            for (const auto& [name, bytes] : values)
            {
                pb::CacheRecord record;
                check(bool(wire::parseMessage(bytes, record)));
                if (record.worker_id() == workerId || !record.has_image())
                    continue;
                record.clear_image();
                record.set_active(false);
                auto encoded = decoded(wire::serializeMessage(record));
                recovery->values.at(name) = encoded;
                recovery->mutations.push_back({name, std::move(encoded)});
            }
            recovery->numbers = planned(recovery->mutations);
            writeRecovery(recovery);
        }
        catch (...)
        {
            recoveryFailed();
        }
    }
    bool intent() const
    {''',1)
old='''                             existing->image().SerializeAsString() ==
                                 request.image().SerializeAsString();'''
new='''                             existing->fingerprint() == request.image().fingerprint() &&
                             existing->cursor() == request.image().cursor() &&
                             existing->logical_tick() == request.image().logical_tick();'''
assert old in s;s=s.replace(old,new,1)
old='''            check(
                !staged ||
                    staged->owner_epoch() != request.owner_epoch(),
                arena::rpc::CONFLICT
            );'''
new='''            check(
                !staged || staged->owner_epoch() != request.owner_epoch() ||
                    (request.owner_epoch() == 1 && staged->worker_id() == workerId &&
                     staged->transfer_id() == "initial-" + std::to_string(room) + "-" +
                                                  std::to_string(image.actor.incarnation) &&
                     staged->image().SerializeAsString() == request.image().SerializeAsString()),
                arena::rpc::CONFLICT
            );'''
assert old in s;s=s.replace(old,new,1)
s=s.replace('''            if (stopping.load())
                rejected = arena::rpc::UNAVAILABLE;''','''            if (stopping.load() || !initialized.load(std::memory_order_acquire))
                rejected = arena::rpc::UNAVAILABLE;''',1)
needle='''            std::move(handlers)
        );
    }
    Stats observe() const'''
assert needle in s;s=s.replace(needle,'''            std::move(handlers)
        );
        boost::asio::post(strand, [self = shared_from_this()] { self->releaseRecoveredImages(); });
    }
    Stats observe() const''',1)
s=s.replace('''        s.ready = server && !s.stopping && disk.accepting && intent();''','''        s.ready = server && initialized.load(std::memory_order_acquire) &&
                  !s.stopping && disk.accepting && intent();''',1)
s=s.replace('''    std::atomic<bool> stopping{false};''','''    std::atomic<bool> stopping{false}, initialized{false};''',1)
s=s.replace('''    bool busy{false};''','''    bool busy{true};''',1)
p.write_text(s)
p=Path('services/room/worker/include/room/RoomWorker.h');s=p.read_text();s=s.replace(''' * changes worker identity and requires a new-epoch activation.''',''' * changes worker identity and requires a new-epoch activation. Startup first
 * validates the private journal, then durably releases previous-instance images
 * while retaining their epoch fences. Readiness waits for every cleanup ACK.''');s=s.replace('''        /// Durable inactive transfer receipts, including previous
        /// instances.''','''        /// Inactive transfer records, including lightweight epoch fences
        /// retained from previous instances.''');p.write_text(s)