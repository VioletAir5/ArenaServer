#include "PhaseTiming.hpp"
extern "C" std::uint64_t day35_archiver_owner_groups_variant_marker() noexcept
{
    return 0xd350a2c000000001ULL;
}
/** @file
 * @brief Serializes durable replay packs and their canonical
 * publication.
 */
#include "lobby/ReplayArchiver.h"

#include <algorithm>
#include <atomic>
#include <limits>
#include <mutex>
#include <optional>
#include <random>
#include <stdexcept>
#include <utility>
#include <vector>

#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>

namespace service::lobby
{
struct ReplayArchiver::State : std::enable_shared_from_this<State>
{
    using Clock = LobbyAuthority::Clock;
    using PubResult = std::
        expected<LobbyAuthority::CommitReply, LobbyAuthority::Error>;
    /** @brief Bridges one physical completion to an owner
     * notification. */
    template <class T> struct Delivery
    {
        /// A fresh timer is registered before each physical
        /// admission.
        boost::asio::steady_timer wakeup;
        /// One producer publishes the value before owner observation.
        std::atomic<bool> ready{false};
        /// Payload storage is read only after acquiring ready.
        std::optional<T> value;
        /// Producer-side result construction failed before ready was
        /// released.
        bool failed{false};
        /// Only the owner consumes each physical notification once.
        bool handled{false};
        /** @brief Prepares an owner-bound, one-use delivery cell. */
        explicit Delivery(boost::asio::any_io_executor owner)
            : wakeup(owner)
        {
        }
        /** @brief Publishes before cancellation; the producer retains
         * this cell. */
        void complete(T result) noexcept
        {
            try
            {
                value.emplace(std::move(result));
            }
            catch (...)
            {
                failed = true;
            }
            ready.store(true, std::memory_order_release);
            boost::system::error_code ignored;
            wakeup.cancel(ignored);
        }
    };
    enum class Phase
    {
        Writing,
        Publishing,
        Backoff
    };
    /** @brief Retains one immutable pack through its publication
     * retries. */
    struct Job
    {
        /// Immutable source/head identities survive only this bounded
        /// pipeline.
        std::vector<RoomIdentity> ids;
        /// Exact prior heads fence source changes before WAL
        /// publication.
        std::vector<std::optional<RoomArchiveHead>> prior;
        /// The Store-origin receipt proves the immutable pack is
        /// durable.
        std::shared_ptr<const ReplayArchiveStore::Receipt> receipt;
        /// Separate cells avoid rearming a timer while its producer
        /// cancels it.
        std::shared_ptr<Delivery<ReplayArchiveStore::WriteResult>>
            write;
        std::shared_ptr<Delivery<PubResult>> publication;
        /// Backoff is registered, canceled and consumed only by the
        /// owner.
        boost::asio::steady_timer retry;
        /// First admission time freezes the total publication retry
        /// budget.
        Clock::time_point created;
        /// Attempts count canonical admission, including synchronous
        /// rejection.
        std::size_t attempts{0};
        /// Phase and cell identity reject old queued notification
        /// handlers.
        Phase phase{Phase::Writing};
        /** @brief Binds retry timing exclusively to the owner. */
        explicit Job(boost::asio::any_io_executor owner)
            : retry(owner)
        {
        }
    };
    /** @brief Binds dependencies without admitting asynchronous work.
     */
    State(
        boost::asio::any_io_executor executor,
        LobbyAuthority& canonical,
        std::shared_ptr<ReplayArchiveStore> disk,
        Config options
    )
        : owner(boost::asio::make_strand(executor))
        , authority(canonical)
        , archive(std::move(disk))
        , config(std::move(options))
        , idle(owner)
    {
    }
    /** @brief Serializes counter updates with external stats readers.
     */
    template <class F> void observe(F&& f)
    {
        std::lock_guard guard(mutex);
        f(counts);
    }
    /** @brief Ends dependency access after the active physical
     * pipeline drains. */
    void closeIfDrained()
    {
        if (stopping.load(std::memory_order_acquire) && !active &&
            !idlePending)
            observe([](auto& s) { s.stopping = s.stopped = true; });
    }
    /** @brief Fences new work while preserving outstanding physical
     * loans. */
    void fail()
    {
        stopping.store(true, std::memory_order_release);
        observe([](auto& s) { s.failed = s.stopping = true; });
    }
    /** @brief Releases the sole pipeline credit and resumes bounded
     * selection. */
    void finish(const std::shared_ptr<Job>& job)
    {
        if (active != job)
            return;
        active.reset();
        observe([](auto& s) { s.pending = s.pendingBytes = 0; });
        if (stopping.load())
            closeIfDrained();
        else
            pump();
    }
    /** @brief Keeps at most one owner scan timer outstanding. */
    void idleFor(std::chrono::milliseconds delay)
    {
        if (idlePending)
            return;
        idle.expires_after(delay);
        idlePending = true;
        try
        {
            idle.async_wait(
                [self = shared_from_this()](auto error)
                {
                    self->idlePending = false;
                    try
                    {
                        if (!error || self->stopping.load())
                            self->pump();
                    }
                    catch (...)
                    {
                        self->fail();
                        self->closeIfDrained();
                    }
                }
            );
        }
        catch (...)
        {
            idlePending = false;
            fail();
            closeIfDrained();
        }
    }
    /** @brief Coalesces cross-thread requests without touching owner
     * timers. */
    void request() noexcept
    {
        if (wakePosted.exchange(true))
            return;
        try
        {
            boost::asio::post(
                owner,
                [self = shared_from_this()]
                {
                    self->wakePosted.store(false);
                    try
                    {
                        self->pump();
                    }
                    catch (...)
                    {
                        self->fail();
                        self->closeIfDrained();
                    }
                }
            );
        }
        catch (...)
        {
            wakePosted.store(false);
            dispatchFailed.store(true, std::memory_order_release);
            stopping.store(true, std::memory_order_release);
            // The existing idle wait or physical completion observes
            // the fence.
        }
    }
    /** @brief Checks selected payload capacities before retaining a
     * pipeline. */
    static std::size_t retained(
        const RoomMigration::ArchiveSelection& selection,
        std::size_t maximum
    )
    {
        std::size_t bytes = sizeof(Job) + 512;
        const auto add = [&](std::size_t n)
        {
            if (bytes > maximum || n > maximum - bytes)
                throw std::bad_alloc();
            bytes += n;
        };
        add(selection.groups.capacity() *
            sizeof(ReplayArchiveStore::Group));
        add(selection.priorHeads.capacity() *
            sizeof(std::optional<RoomArchiveHead>));
        add(selection.groups.size() * sizeof(RoomIdentity));
        for (const auto& prior : selection.priorHeads)
            if (prior)
                add(prior->reference.digest.capacity());
        for (const auto& group : selection.groups)
        {
            if (group.previous)
                add(group.previous->digest.capacity());
            add(group.records.capacity() *
                sizeof(ReplayArchiveStore::Record));
            for (const auto& record : group.records)
            {
                add(record.key.capacity());
                add(record.value.capacity());
            }
        }
        return bytes;
    }
    /** @brief Registers notification before admitting the durable
     * pack write. */
    void write(RoomMigration::ArchiveSelection selected)
    {
        const auto bytes = retained(
            selected,
            config.maxRetainedBytes
        );
        auto job = std::make_shared<Job>(owner);
        job->prior = std::move(selected.priorHeads);
        job->ids.reserve(selected.groups.size());
        for (const auto& group : selected.groups)
            job->ids.push_back({group.room, group.incarnation});
        job->created = config.now();
        auto cell = std::make_shared<
            Delivery<ReplayArchiveStore::WriteResult>>(owner);
        job->write = cell;
        ReplayArchiveStore::WriteCompletion completed =
            [cell](auto result) noexcept
        { cell->complete(std::move(result)); };
        cell->wakeup.expires_at(
            std::chrono::steady_clock::time_point::max()
        );
        cell->wakeup.async_wait(
            [self = shared_from_this(), job, cell](auto)
            { self->writeReady(job, cell); }
        );
        active = job;
        observe(
            [&](auto& s)
            {
                s.pending = 1;
                s.pendingBytes = bytes;
                s.selectedRecords += selected.records;
            }
        );
        try
        {
            auto admitted = archive->write(
                std::move(selected.groups),
                std::move(completed)
            );
            if (!admitted)
                cell->complete(std::unexpected(admitted.error()));
        }
        catch (...)
        {
            cell->complete(
                std::unexpected(ReplayArchiveStore::Error::Capacity)
            );
        }
    }
    /** @brief Consumes the current write once before canonical
     * publication. */
    void writeReady(
        const std::shared_ptr<Job>& job,
        const std::shared_ptr<
            Delivery<ReplayArchiveStore::WriteResult>>& cell
    )
    {
        ::arena::day35_phase::OwnerScope day35OwnerScope{
            ::arena::day35_phase::OwnerGroup::ArchiverOwner};
        if (active != job || job->phase != Phase::Writing ||
            job->write != cell || cell->handled)
            return;
        if (!cell->ready.load(std::memory_order_acquire))
        {
            fail();
            idleFor(std::chrono::milliseconds(5));
            return;
        }
        cell->handled = true;
        try
        {
            if (cell->failed || !cell->value || !*cell->value)
            {
                observe([](auto& s) { ++s.rejected; });
                fail();
                finish(job);
                return;
            }
            job->receipt = std::move(**cell->value);
            observe([](auto& s) { ++s.writtenPacks; });
            if (stopping.load())
            {
                finish(job);
                return;
            }
            publish(job);
        }
        catch (...)
        {
            fail();
            finish(job);
        }
    }
    /** @brief Saturates a positive owner deadline without clock
     * overflow. */
    static Clock::time_point deadline(
        Clock::time_point now, std::chrono::milliseconds duration
    )
    {
        if (now < Clock::time_point{})
            throw std::invalid_argument("negative archive owner clock"
            );
        const auto remaining = Clock::time_point::max() - now;
        return duration >= remaining ? Clock::time_point::max()
                                     : now + duration;
    }
    /** @brief Submits exact matching sources through the sole
     * Authority WAL. */
    void publish(const std::shared_ptr<Job>& job)
    {
        if (stopping.load())
        {
            finish(job);
            return;
        }
        const auto now = config.now();
        if (job->attempts >= config.maxAttempts ||
            now < job->created ||
            now - job->created >= config.maxElapsed)
        {
            fail();
            finish(job);
            return;
        }
        ++job->attempts;
        job->phase = Phase::Publishing;
        std::size_t bytes = 128;
        for (const auto& group : job->receipt->pack().groups)
        {
            bytes += job->receipt->pack().digest.size();
            if (group.previous)
                bytes += group.previous->digest.size() * 2;
            for (const auto& record : group.records)
                bytes += record.key.size() + record.value.size();
        }
        const auto expires = std::min(
            deadline(job->created, config.maxElapsed),
            deadline(now, config.publishTimeout)
        );
        auto cell = std::make_shared<Delivery<PubResult>>(owner);
        job->publication = cell;
        // Prepare every allocating callable before registering the
        // wait.
        LobbyAuthority::RoomBuilder builder =
            [job](const auto& snapshot, auto, auto)
        {
            LobbyAuthority::RoomDelta delta;
            arena::protocol::Envelope reply;
            reply.set_msg_id(arena::protocol::MSG_PONG);
            reply.mutable_pong();
            delta.reply = std::move(reply);
            const auto& groups = job->receipt->pack().groups;
            for (std::size_t i = 0; i < job->ids.size(); ++i)
            {
                const auto id = job->ids[i];
                const auto* route = snapshot.directory->find(id);
                const auto* head = snapshot.directory->archive(id);
                if (!route ||
                    (job->prior[i] ? !head || *head != *job->prior[i]
                                   : head != nullptr) ||
                    groups[i].lastTick >= route->image.tick)
                    continue;
                delta.commands.push_back(RoomArchivePublish{
                    id,
                    job->prior[i],
                    job->receipt,
                    static_cast<std::uint32_t>(i)});
            }
            return delta;
        };
        LobbyAuthority::Completion completed =
            [cell](auto result) noexcept
        { cell->complete(std::move(result)); };
        cell->wakeup.expires_at(
            std::chrono::steady_clock::time_point::max()
        );
        cell->wakeup.async_wait(
            [self = shared_from_this(), job, cell](auto)
            { self->published(job, cell); }
        );
        try
        {
            auto admitted = authority.submitRooms(
                {job->ids.size(), bytes},
                std::move(builder),
                expires,
                std::move(completed)
            );
            if (!admitted)
                cell->complete(std::unexpected(admitted.error()));
        }
        catch (...)
        {
            cell->complete(
                std::unexpected(LobbyAuthority::Error::Capacity)
            );
        }
    }
    /** @brief Counts canonical ACKs or schedules a bounded transient
     * retry. */
    void published(
        const std::shared_ptr<Job>& job,
        const std::shared_ptr<Delivery<PubResult>>& cell
    )
    {
        ::arena::day35_phase::OwnerScope day35OwnerScope{
            ::arena::day35_phase::OwnerGroup::ArchiverOwner};
        if (active != job || job->phase != Phase::Publishing ||
            job->publication != cell || cell->handled)
            return;
        if (!cell->ready.load(std::memory_order_acquire))
        {
            fail();
            idleFor(std::chrono::milliseconds(5));
            return;
        }
        cell->handled = true;
        try
        {
            if (cell->failed || !cell->value)
            {
                fail();
                finish(job);
                return;
            }
            if (!*cell->value)
            {
                const auto error = cell->value->error();
                observe([](auto& s) { ++s.rejected; });
                if (!stopping.load() &&
                    (error == LobbyAuthority::Error::Capacity ||
                     error == LobbyAuthority::Error::Cancelled) &&
                    job->attempts < config.maxAttempts &&
                    config.now() - job->created < config.maxElapsed)
                {
                    retry(job);
                    return;
                }
                if (!stopping.load())
                    fail();
                finish(job);
                return;
            }
            std::size_t applied = 0;
            const auto& committed = cell->value->value().committed;
            const auto& pack = job->receipt->pack();
            for (std::size_t i = 0; i < job->ids.size(); ++i)
            {
                const auto* head = committed->directory->archive(
                    job->ids[i]
                );
                if (head && head->reference.digest == pack.digest &&
                    head->reference.group == i &&
                    head->archivedThrough == pack.groups[i].lastTick)
                    ++applied;
            }
            observe(
                [&](auto& s)
                {
                    s.publishedGroups += applied;
                    s.staleGroups += job->ids.size() - applied;
                }
            );
            finish(job);
        }
        catch (...)
        {
            fail();
            finish(job);
        }
    }
    /** @brief Retains one receipt during finite jittered publication
     * backoff. */
    void retry(const std::shared_ptr<Job>& job)
    {
        job->phase = Phase::Backoff;
        const auto shift = std::min<std::size_t>(
            job->attempts - 1,
            20
        );
        const auto ceiling = std::min<std::int64_t>(
            config.retryMax.count(),
            config.retryBase.count() * (std::int64_t{1} << shift)
        );
        const auto delay = std::chrono::milliseconds(
            std::uniform_int_distribution<std::int64_t>(1, ceiling)(
                random
            )
        );
        observe([](auto& s) { ++s.retries; });
        job->retry.expires_after(delay);
        job->retry.async_wait(
            [self = shared_from_this(), job](auto error)
            {
                ::arena::day35_phase::OwnerScope day35OwnerScope{
                    ::arena::day35_phase::OwnerGroup::ArchiverOwner};
                try
                {
                    if (error || self->stopping.load())
                        self->finish(job);
                    else
                        self->publish(job);
                }
                catch (...)
                {
                    self->fail();
                    self->finish(job);
                }
            }
        );
    }
    /** @brief Advances one active pipeline or one bounded fair room
     * slice. */
    void pump()
    {
        ::arena::day35_phase::OwnerScope day35OwnerScope{
            ::arena::day35_phase::OwnerGroup::ArchiverOwner};
        if (dispatchFailed.load())
            fail();
        if (active)
        {
            const auto job = active;
            if (stopping.load() && job->phase == Phase::Backoff)
            {
                boost::system::error_code ignored;
                job->retry.cancel(ignored);
            }
            else if (job->phase == Phase::Writing && job->write && job->write->ready.load())
                writeReady(job, job->write);
            else if (job->phase == Phase::Publishing && job->publication &&
                     job->publication->ready.load())
                published(job, job->publication);
            return;
        }
        if (stopping.load())
        {
            if (idlePending)
            {
                boost::system::error_code ignored;
                idle.cancel(ignored);
            }
            closeIfDrained();
            return;
        }
        const auto state = authority.stats();
        if (state.failed || state.stopped ||
            archive->stats().poisoned)
        {
            fail();
            closeIfDrained();
            return;
        }
        if (!state.ready)
        {
            idleFor(config.pollInterval);
            return;
        }
        auto budget = config.batch;
        const auto limits = authority.roomBudgetLimits();
        budget.maxGroups = std::min(
            budget.maxGroups,
            limits.commands
        );
        // Leave head/mutation framing room within the existing WAL
        // bound.
        budget.maxWireBytes = std::min(
            budget.maxWireBytes,
            limits.bytes / 2
        );
        if (!budget.maxGroups || budget.maxWireBytes < 48)
        {
            fail();
            closeIfDrained();
            return;
        }
        auto selected = authority.selectArchives(budget, after);
        if (!selected)
        {
            fail();
            closeIfDrained();
            return;
        }
        after = selected->after;
        observe(
            [&](auto& s)
            {
                ++s.scans;
                s.visitedRooms += selected->visitedRooms;
                s.blockedVisits += selected->blockedRooms;
            }
        );
        if (selected->groups.empty())
        {
            idleFor(config.pollInterval);
            return;
        }
        const auto now = config.now();
        if (!firstEligible)
            firstEligible = now;
        if (selected->records < config.minRecords &&
            now - *firstEligible < config.maxDeferral)
        {
            idleFor(config.pollInterval);
            return;
        }
        firstEligible.reset();
        try
        {
            write(std::move(*selected));
        }
        catch (...)
        {
            fail();
            closeIfDrained();
        }
    }
    /// Only this strand mutates jobs, cursors and timer registration.
    boost::asio::strand<boost::asio::any_io_executor> owner;
    /// Borrowed publisher remains alive until stopped is observed.
    LobbyAuthority& authority;
    /// Shared ownership retains file leases through producer
    /// callbacks.
    std::shared_ptr<ReplayArchiveStore> archive;
    /// Immutable capacity and timing policy.
    const Config config;
    /// Owner-only idle scan timer, independent of producer delivery
    /// cells.
    boost::asio::steady_timer idle;
    /// Set while exactly one idle timer handler is outstanding.
    bool idlePending{false};
    /// At most one retained selection, write or manifest publication.
    std::shared_ptr<Job> active;
    /// Fair numeric selection cursor across bounded room slices.
    std::optional<RoomIdentity> after;
    /// Small-prefix age survives empty room slices until an actual
    /// write.
    std::optional<Clock::time_point> firstEligible;
    /// Owner-only jitter generator; this is not a security random
    /// source.
    std::minstd_rand random{
        static_cast<std::uint32_t>(
            std::chrono::steady_clock::now().time_since_epoch().count(
            )
        ) ^
        static_cast<std::uint32_t>(
            reinterpret_cast<std::uintptr_t>(this)
        )};
    /// External callers fence admission without mutating an owner
    /// timer.
    std::atomic<bool> stopping{false}, wakePosted{false},
        dispatchFailed{false};
    /// Protects observed counters; scheduling and jobs use strand
    /// affinity.
    mutable std::mutex mutex;
    /// Physical credits remain visible until accepted work completes.
    Stats counts;
};
ReplayArchiver::ReplayArchiver(
    boost::asio::any_io_executor executor,
    LobbyAuthority& authority,
    std::shared_ptr<ReplayArchiveStore> archive,
    Config config
)
{
    if (!executor || !archive || !config.now || !config.minRecords ||
        config.minRecords > 4096 || !config.maxRetainedBytes ||
        config.maxRetainedBytes > 64 * 1024 * 1024 ||
        !config.maxAttempts || config.maxAttempts > 64 ||
        config.pollInterval.count() <= 0 ||
        config.pollInterval > std::chrono::seconds(1) ||
        config.maxDeferral.count() <= 0 ||
        config.maxDeferral > std::chrono::seconds(10) ||
        config.retryBase.count() <= 0 ||
        config.retryMax < config.retryBase ||
        config.retryMax > std::chrono::seconds(1) ||
        config.publishTimeout.count() <= 0 ||
        config.publishTimeout > std::chrono::seconds(30) ||
        config.maxElapsed < config.publishTimeout ||
        config.maxElapsed > std::chrono::seconds(60) ||
        !config.batch.maxGroups || config.batch.maxGroups > 64 ||
        !config.batch.maxRecords || config.batch.maxRecords > 4096 ||
        config.batch.maxWireBytes < 48 ||
        config.batch.maxWireBytes > 1024 * 1024 ||
        !config.batch.maxRecordsPerRoom ||
        config.batch.maxRecordsPerRoom > 4096 ||
        !config.batch.maxVisitedRooms ||
        config.batch.maxVisitedRooms > 65536)
        throw std::invalid_argument(
            "invalid replay archiver configuration"
        );
    m_state = std::make_shared<State>(
        executor,
        authority,
        std::move(archive),
        std::move(config)
    );
    boost::asio::post(
        m_state->owner,
        [state = m_state]
        {
            try
            {
                state->pump();
            }
            catch (...)
            {
                state->fail();
                state->closeIfDrained();
            }
        }
    );
}
ReplayArchiver::~ReplayArchiver() noexcept
{
    stop();
}
void ReplayArchiver::wake() noexcept
{
    m_state->request();
}
void ReplayArchiver::stop() noexcept
{
    m_state->stopping.store(true, std::memory_order_release);
    m_state->request();
}
ReplayArchiver::Stats ReplayArchiver::stats() const noexcept
{
    std::lock_guard guard(m_state->mutex);
    auto result = m_state->counts;
    result.stopping = m_state->stopping.load();
    result.failed = result.failed || m_state->dispatchFailed.load();
    return result;
}
} // namespace service::lobby
