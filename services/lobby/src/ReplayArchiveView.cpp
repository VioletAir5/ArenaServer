#include "lobby/ReplayArchiveView.h"

#include <atomic>
#include <mutex>
#include <set>
#include <variant>

#include "ReplayArchiveDetail.h"

namespace service::lobby
{
namespace rd = replay_detail;
namespace
{
using Code = ReplayArchiveErrorCode;
using Store = ReplayArchiveStore;
struct HeadEntry
{
    /// Exact canonical head bytes and their bounded decoded fields.
    std::string key, bytes;
    RoomArchiveHead head;
};
struct GroupMeta
{
    /// Physical identity and inclusive range, independent of payload
    /// semantics.
    RoomIdentity identity;
    std::uint64_t first{0}, last{0}, records{0}, sourceBytes{0};
    /// Previous group is traversed only if this group is
    /// canonical-reachable.
    std::optional<Store::Reference> previous;
    /// Zero means every original key/wrapper is canonical; otherwise
    /// first bad tick.
    std::uint64_t invalidTick{0};
};
struct PackMeta
{
    /// Content address and bounded descriptions; raw key/value
    /// vectors are never retained.
    std::string digest;
    std::vector<GroupMeta> groups;
    /// Only canonical-reachable groups may enter replay consumers or
    /// source totals.
    std::uint64_t selected{0};
};
void bound(
    std::size_t current, std::size_t amount, std::size_t maximum
)
{
    if (current > maximum || amount > maximum - current)
        rd::fail(
            Code::Capacity,
            "archive view metadata limit exceeded"
        );
}
ReplayArchiveError failure(Code code, const char* reason)
{
    return {code, reason, {}, {}, {}};
}
ReplayArchiveError storeFailure(Store::Error error)
{
    switch (error)
    {
    case Store::Error::Capacity:
        return failure(
            Code::Capacity,
            "archive Store read budget exceeded"
        );
    case Store::Error::NotFound:
        return failure(
            Code::Io,
            "referenced archive pack is missing"
        );
    case Store::Error::Corrupt:
        return failure(
            Code::Invalid,
            "archive pack failed content validation"
        );
    case Store::Error::Unavailable:
    case Store::Error::OutcomeUnknown:
        return failure(
            Code::Unavailable,
            "archive Store is unavailable"
        );
    case Store::Error::Io:
        return failure(Code::Io, "archive pack could not be read");
    default:
        return failure(Code::Invalid, "invalid archive Store read");
    }
}
bool readLimits(const ReplayArchiveReadLimits& value)
{
    return value.maxSnapshotKeys &&
           value.maxSnapshotKeys <= 1000000 && value.maxTotalTicks &&
           value.maxTotalTicks <= 2000000 && value.maxTotalBytes &&
           value.maxTotalBytes <= 1024ULL * 1024 * 1024 &&
           value.perFile.maxFileBytes && value.perFile.maxTicks &&
           value.perFile.maxMembers &&
           value.perFile.maxInputsPerTick &&
           value.perFile.maxHistoryTicks;
}
} // namespace
struct ReplayArchiveView::Data
{
    /// Unique read capability, not a global revision or a retained
    /// Store wrapper.
    std::shared_ptr<const int> origin;
    /// Preallocated namespace key keeps matches() allocation-free.
    const std::string prefix{rd::archivePrefix};
    /// Sorted exact canonical head KV set copied before the first
    /// file read.
    std::vector<HeadEntry> heads;
    /// One metadata description per unique actual pack read.
    std::vector<PackMeta> packs;
    std::map<std::string, std::size_t> index;
    /// Canonical dependency order; unselected pack groups never add
    /// graph edges.
    std::vector<std::size_t> order;
    /// Conservative retained capacity charge and bounded
    /// memo/reachability counts.
    std::size_t charge{sizeof(Data)}, memoGroups{0},
        selectedGroups{0};
};
struct ReplayArchiveViewReader::State
    : std::enable_shared_from_this<State>
{
    using Data = ReplayArchiveView::Data;
    enum class Mode
    {
        Validate,
        Inspect,
        Assemble
    };
    struct Job
    {
        /// Operation mode and callbacks, retained until one final
        /// delivery returns.
        Mode mode;
        ViewCompletion viewCompletion;
        InspectCompletion inspectCompletion;
        AssembleCompletion assembleCompletion;
        /// Validation copies only heads; consumption retains exactly
        /// one source snapshot.
        std::shared_ptr<Data> building;
        std::shared_ptr<const ReplayArchiveView> view;
        std::shared_ptr<const AtomicJournal::Snapshot> snapshot;
        rd::Input input;
        std::variant<
            std::monostate,
            rd::Accumulator<false>,
            rd::Accumulator<true>>
            consumer;
        /// Backward chain cursor or forward pack-order cursor, never
        /// a raw-record index vector.
        std::size_t headIndex{0}, packIndex{0};
        std::optional<Store::Reference> next;
        std::uint64_t expectedThrough{0}, records{0}, sourceBytes{0};
        /// Completion is entered only by the initial caller or
        /// serialized Store callback chain.
        bool done{false};
        explicit Job(Mode value)
            : mode(value)
        {
        }
    };
    State(Store& value, Limits configured)
        : store(value)
        , limits(configured)
        , origin(std::make_shared<const int>(0))
    {
        if (!limits.maxHeads || limits.maxHeads > 65536 ||
            !limits.maxPacks || limits.maxPacks > 65536 ||
            !limits.maxGroups || limits.maxGroups > 4194304 ||
            !limits.maxSourceRecords ||
            limits.maxSourceRecords > 2000000 ||
            !limits.maxSourceBytes ||
            limits.maxSourceBytes > 16ULL * 1024 * 1024 * 1024 ||
            limits.maxMetadataBytes < sizeof(Data) ||
            limits.maxMetadataBytes > 256ULL * 1024 * 1024)
            throw std::invalid_argument(
                "invalid archive view limits"
            );
    }
    Admission reserve(const std::shared_ptr<Job>& job)
    {
        const auto storage = store.stats();
        std::lock_guard guard(mutex);
        if (!storage.accepting || storage.poisoned ||
            storage.writerStopped ||
            stopping.load(std::memory_order_acquire))
        {
            ++counts.rejected;
            return std::unexpected(Code::Unavailable);
        }
        if (active)
        {
            ++counts.rejected;
            return std::unexpected(Code::Capacity);
        }
        active = job;
        counts.pending = 1;
        return {};
    }
    void updateCharge(const Data& data)
    {
        std::lock_guard guard(mutex);
        counts.metadataBytes = data.charge;
    }
    template <class T>
    void grow(std::vector<T>& values, std::size_t maximum, Data& data)
    {
        if (values.size() >= maximum)
            rd::fail(
                Code::Capacity,
                "archive view collection limit exceeded"
            );
        if (values.size() < values.capacity())
            return;
        const auto capacity = std::min(
            maximum,
            std::max<std::size_t>(1, values.capacity() * 2)
        );
        const auto charge = (capacity - values.capacity()) *
                            sizeof(T);
        bound(data.charge, charge, limits.maxMetadataBytes);
        const auto previous = values.capacity();
        values.reserve(capacity);
        const auto retained = (values.capacity() - previous) *
                              sizeof(T);
        bound(data.charge, retained, limits.maxMetadataBytes);
        data.charge += retained;
    }
    void copyHeads(Job& job, const AtomicJournal::Snapshot& snapshot)
    {
        job.building = std::make_shared<Data>();
        auto& data = *job.building;
        data.origin = origin;
        data.charge += data.prefix.capacity();
        bound(0, data.charge, limits.maxMetadataBytes);
        std::uint64_t records = 0, bytes = 0;
        for (auto it = snapshot.values.lower_bound(
                 std::string(rd::archivePrefix)
             );
             it != snapshot.values.end() &&
             it->first.starts_with(rd::archivePrefix);
             ++it)
        {
            if (stopping.load(std::memory_order_acquire))
                rd::fail(Code::Cancelled, "archive view cancelled");
            auto head = rd::decodeHead(it->first, it->second);
            rd::Key key{
                head.identity.room,
                head.identity.incarnation,
                head.archivedThrough,
                {},
                true
            };
            rd::charge(
                records,
                head.recordCount,
                limits.maxSourceRecords,
                key
            );
            rd::charge(
                bytes,
                head.sourceBytes,
                limits.maxSourceBytes,
                key
            );
            grow(data.heads, limits.maxHeads, data);
            const auto extra = it->first.size() + it->second.size() +
                               head.reference.digest.capacity() + 96;
            bound(data.charge, extra, limits.maxMetadataBytes);
            data.heads.push_back(
                {it->first, it->second, std::move(head)}
            );
            const auto& saved = data.heads.back();
            data.charge += saved.key.capacity() +
                           saved.bytes.capacity() +
                           saved.head.reference.digest.capacity();
            bound(0, data.charge, limits.maxMetadataBytes);
        }
        updateCharge(data);
    }
    void addPack(Data& data, const Store::Pack& pack)
    {
        if (data.index.contains(pack.digest))
            rd::fail(
                Code::Invalid,
                "archive pack was scheduled twice"
            );
        if (pack.groups.empty() || pack.groups.size() > 64 ||
            data.memoGroups > limits.maxGroups ||
            pack.groups.size() > limits.maxGroups - data.memoGroups)
            rd::fail(
                Code::Capacity,
                "archive view memo group limit exceeded"
            );
        grow(data.packs, limits.maxPacks, data);
        std::size_t extra = sizeof(GroupMeta) * pack.groups.size() +
                            pack.digest.size() * 2 + 192;
        for (const auto& group : pack.groups)
            if (group.previous)
                extra += group.previous->digest.size();
        bound(data.charge, extra, limits.maxMetadataBytes);
        PackMeta saved;
        saved.digest = pack.digest;
        saved.groups.reserve(pack.groups.size());
        for (const auto& group : pack.groups)
        {
            GroupMeta meta{
                {group.room, group.incarnation},
                group.firstTick,
                group.lastTick,
                group.records.size(),
                0,
                group.previous,
                0
            };
            for (const auto& record : group.records)
            {
                meta.sourceBytes += record.key.size() +
                                    record.value.size();
                arena::lobby_state::DirectoryReplay wrapper;
                const auto canonical = "room-directory/replay/" +
                                       std::to_string(group.room) +
                                       "/" +
                                       std::to_string(
                                           group.incarnation
                                       ) +
                                       "/" +
                                       std::to_string(record.tick);
                const bool valid = record.key == canonical &&
                                   rd::parseDirectory(
                                       record.value,
                                       wrapper
                                   ) &&
                                   wrapper.version() == 2 &&
                                   wrapper.room_id() == group.room &&
                                   wrapper.incarnation() ==
                                       group.incarnation &&
                                   wrapper.first_tick() ==
                                       record.tick &&
                                   wrapper.last_tick() ==
                                       record.tick &&
                                   !wrapper.payload().empty();
                // Do not fail or consume unselected groups: later
                // canonical reachability decides whether this light
                // validation flag matters.
                if (!valid && !meta.invalidTick)
                    meta.invalidTick = record.tick;
            }
            saved.groups.push_back(std::move(meta));
        }
        const auto index = data.packs.size();
        data.index.emplace(saved.digest, index);
        data.charge += saved.digest.capacity() +
                       saved.groups.capacity() * sizeof(GroupMeta) +
                       saved.digest.capacity() + 128;
        for (const auto& group : saved.groups)
            if (group.previous)
                data.charge += group.previous->digest.capacity();
        data.memoGroups += saved.groups.size();
        data.packs.push_back(std::move(saved));
        bound(0, data.charge, limits.maxMetadataBytes);
        updateCharge(data);
    }
    template <class Result>
    void
    finish(const std::shared_ptr<Job>& job, Result result) noexcept
    {
        if (job->done)
            return;
        job->done = true;
        try
        {
            if constexpr (std::is_same_v<Result, ViewResult>)
                job->viewCompletion(std::move(result));
            else if constexpr (std::is_same_v<Result, InspectResult>)
                job->inspectCompletion(std::move(result));
            else
                job->assembleCompletion(std::move(result));
        }
        catch (...)
        {
            std::lock_guard guard(mutex);
            ++counts.callbackFailures;
        }
        // No wrapper or Store is destroyed here. Its actual callback
        // tail keeps its own physical loan; our private data can now
        // be released.
        job->viewCompletion = {};
        job->inspectCompletion = {};
        job->assembleCompletion = {};
        job->building.reset();
        job->view.reset();
        job->snapshot.reset();
        job->consumer.template emplace<0>();
        job->input = {};
        std::lock_guard guard(mutex);
        active.reset();
        counts.pending = 0;
        counts.metadataBytes = 0;
        ++counts.completed;
    }
    void failJob(
        const std::shared_ptr<Job>& job, ReplayArchiveError error
    ) noexcept
    {
        if (job->mode == Mode::Validate)
            finish(
                job,
                ViewResult(std::unexpected(std::move(error)))
            );
        else if (job->mode == Mode::Inspect)
            finish(
                job,
                InspectResult(std::unexpected(std::move(error)))
            );
        else
            finish(
                job,
                AssembleResult(std::unexpected(std::move(error)))
            );
    }
    template <class Function>
    void protect(
        const std::shared_ptr<Job>& job, Function&& function
    ) noexcept
    {
        try
        {
            if (stopping.load(std::memory_order_acquire))
            {
                failJob(
                    job,
                    failure(Code::Cancelled, "archive view cancelled")
                );
                return;
            }
            function();
        }
        catch (rd::Failure& error)
        {
            failJob(job, std::move(error.error));
        }
        catch (const std::bad_alloc&)
        {
            failJob(
                job,
                ReplayArchiveError{Code::Capacity, {}, {}, {}, {}}
            );
        }
        catch (...)
        {
            failJob(
                job,
                ReplayArchiveError{Code::Invalid, {}, {}, {}, {}}
            );
        }
    }
    void request(
        const std::shared_ptr<Job>& job,
        std::string digest,
        bool validating
    )
    {
        const auto admitted = store.read(
            std::move(digest),
            [self = shared_from_this(),
             job,
             validating](Store::ReadResult result)
            {
                {
                    std::lock_guard guard(self->mutex);
                    ++self->counts.reads;
                }
                self->protect(
                    job,
                    [&]
                    {
                        if (!result)
                        {
                            self->failJob(
                                job,
                                storeFailure(result.error())
                            );
                            return;
                        }
                        if (validating)
                        {
                            self->addPack(*job->building, **result);
                            self->walk(job);
                        }
                        else
                        {
                            self->consumePack(job, **result);
                            ++job->packIndex;
                            self->consumeNext(job);
                        }
                    }
                );
            }
        );
        if (!admitted)
            failJob(job, storeFailure(admitted.error()));
    }
    void beginHead(Job& job)
    {
        const auto& head = job.building->heads[job.headIndex].head;
        job.next = head.reference;
        job.expectedThrough = head.archivedThrough;
        job.records = job.sourceBytes = 0;
    }
    void order(Data& data)
    {
        const auto size = data.packs.size();
        const auto
            scratch = size * (sizeof(std::vector<std::size_t>) +
                              sizeof(std::size_t) * 3) +
                      data.selectedGroups *
                          (sizeof(
                               std::pair<std::size_t, std::size_t>
                           ) +
                           80);
        bound(
            data.charge,
            scratch + size * sizeof(std::size_t),
            limits.maxMetadataBytes
        );
        std::set<std::pair<std::size_t, std::size_t>> edges;
        for (std::size_t current = 0; current < size; ++current)
            for (std::size_t group = 0;
                 group < data.packs[current].groups.size();
                 ++group)
            {
                if (!(data.packs[current].selected &
                      (std::uint64_t{1} << group)))
                    continue;
                const auto& previous = data.packs[current]
                                           .groups[group]
                                           .previous;
                if (!previous)
                    continue;
                const auto found = data.index.find(previous->digest);
                if (found == data.index.end() ||
                    previous->group >=
                        data.packs[found->second].groups.size() ||
                    !(data.packs[found->second].selected &
                      (std::uint64_t{1} << previous->group)))
                    rd::fail(
                        Code::Invalid,
                        "archive predecessor was not selected"
                    );
                if (found->second == current)
                    rd::fail(
                        Code::Invalid,
                        "archive pack dependency cycle"
                    );
                edges.emplace(found->second, current);
            }
        std::vector<std::size_t> degree(size), outgoing(size), ready;
        std::vector<std::vector<std::size_t>> next(size);
        for (const auto& edge : edges)
        {
            ++degree[edge.second];
            ++outgoing[edge.first];
        }
        for (std::size_t index = 0; index < size; ++index)
            next[index].reserve(outgoing[index]);
        for (const auto& edge : edges)
            next[edge.first].push_back(edge.second);
        ready.reserve(size);
        data.order.reserve(size);
        for (std::size_t index = 0; index < size; ++index)
            if (!degree[index])
                ready.push_back(index);
        for (std::size_t cursor = 0; cursor < ready.size(); ++cursor)
        {
            const auto current = ready[cursor];
            data.order.push_back(current);
            for (auto target : next[current])
                if (!--degree[target])
                    ready.push_back(target);
        }
        if (data.order.size() != size)
            rd::fail(Code::Invalid, "archive pack dependency cycle");
        data.charge += data.order.capacity() * sizeof(std::size_t);
        updateCharge(data);
    }
    void walk(const std::shared_ptr<Job>& job)
    {
        auto& data = *job->building;
        while (job->headIndex < data.heads.size())
        {
            if (stopping.load(std::memory_order_acquire))
            {
                failJob(
                    job,
                    failure(Code::Cancelled, "archive view cancelled")
                );
                return;
            }
            const auto found = data.index.find(job->next->digest);
            if (found == data.index.end())
            {
                if (data.packs.size() >= limits.maxPacks)
                    rd::fail(
                        Code::Capacity,
                        "archive view pack limit exceeded"
                    );
                request(job, job->next->digest, true);
                return;
            }
            {
                std::lock_guard guard(mutex);
                ++counts.cacheHits;
            }
            auto& pack = data.packs[found->second];
            if (job->next->group >= pack.groups.size())
                rd::fail(
                    Code::Invalid,
                    "archive reference selects a missing group"
                );
            auto& group = pack.groups[job->next->group];
            const auto& head = data.heads[job->headIndex].head;
            rd::Key key{
                head.identity.room,
                head.identity.incarnation,
                group.first,
                {},
                true
            };
            if (pack.selected &
                (std::uint64_t{1} << job->next->group))
                rd::fail(
                    Code::Invalid,
                    "archive group dependency cycle or reuse",
                    &key
                );
            if (group.identity != head.identity ||
                group.last != job->expectedThrough ||
                group.first <= head.initialTick ||
                group.records != group.last - group.first + 1)
                rd::fail(
                    Code::Invalid,
                    "archive group identity or physical range "
                    "disagrees with head",
                    &key
                );
            if (group.invalidTick)
            {
                key.first = group.invalidTick;
                rd::fail(
                    Code::Invalid,
                    "invalid archived canonical raw record",
                    &key
                );
            }
            if (job->records > head.recordCount ||
                group.records > head.recordCount - job->records ||
                job->sourceBytes > head.sourceBytes ||
                group.sourceBytes >
                    head.sourceBytes - job->sourceBytes)
                rd::fail(
                    Code::Invalid,
                    "archive chain count or raw bytes exceed "
                    "canonical head",
                    &key
                );
            job->records += group.records;
            job->sourceBytes += group.sourceBytes;
            pack.selected |= std::uint64_t{1} << job->next->group;
            ++data.selectedGroups;
            if (group.first == head.initialTick + 1)
            {
                if (group.previous ||
                    job->records != head.recordCount ||
                    job->sourceBytes != head.sourceBytes)
                    rd::fail(
                        Code::Invalid,
                        "archive chain cumulative count or raw bytes "
                        "disagree with head",
                        &key
                    );
                ++job->headIndex;
                if (job->headIndex < data.heads.size())
                    beginHead(*job);
            }
            else
            {
                if (!group.previous)
                    rd::fail(
                        Code::Invalid,
                        "archive chain is truncated",
                        &key
                    );
                job->expectedThrough = group.first - 1;
                job->next = group.previous;
            }
        }
        order(data);
        auto view = std::shared_ptr<const ReplayArchiveView>(
            new ReplayArchiveView(std::move(job->building))
        );
        finish(job, ViewResult(std::move(view)));
    }
    void consumeKey(Job& job, const rd::Key& key)
    {
        if (stopping.load(std::memory_order_acquire))
            rd::fail(Code::Cancelled, "archive view cancelled", &key);
        std::visit(
            [&](auto& accumulator)
            {
                using T = std::decay_t<decltype(accumulator)>;
                if constexpr (!std::is_same_v<T, std::monostate>)
                    accumulator.consume(key);
            },
            job.consumer
        );
    }
    void consumePack(
        const std::shared_ptr<Job>& job, const Store::Pack& pack
    )
    {
        const auto& data = *job->view->m_data;
        const auto& memo = data.packs[data.order[job->packIndex]];
        if (pack.digest != memo.digest ||
            pack.groups.size() != memo.groups.size())
            rd::fail(
                Code::Invalid,
                "archive pack changed after validation"
            );
        for (std::size_t index = 0; index < pack.groups.size();
             ++index)
        {
            if (!(memo.selected & (std::uint64_t{1} << index)))
                continue;
            const auto& group = pack.groups[index];
            const auto& expected = memo.groups[index];
            if (expected.identity !=
                    RoomIdentity{group.room, group.incarnation} ||
                expected.first != group.firstTick ||
                expected.last != group.lastTick ||
                expected.previous != group.previous ||
                expected.records != group.records.size())
                rd::fail(
                    Code::Invalid,
                    "selected archive group changed after validation"
                );
            std::uint64_t bytes = 0;
            for (const auto& record : group.records)
            {
                bytes += record.key.size() + record.value.size();
                consumeKey(
                    *job,
                    rd::parse(record.key, record.value, true)
                );
            }
            if (bytes != expected.sourceBytes)
                rd::fail(
                    Code::Invalid,
                    "selected archive raw byte count changed"
                );
        }
    }
    void consumeNext(const std::shared_ptr<Job>& job)
    {
        if (job->view &&
            job->packIndex < job->view->m_data->order.size())
        {
            const auto& data = *job->view->m_data;
            request(
                job,
                data.packs[data.order[job->packIndex]].digest,
                false
            );
            return;
        }
        for (const auto& key : job->input.keys)
            if (key.directory)
                consumeKey(*job, key);
        if (job->mode == Mode::Inspect)
            finish(
                job,
                InspectResult(
                    std::get<1>(job->consumer).finish().tails
                )
            );
        else
            finish(
                job,
                AssembleResult(
                    std::get<2>(job->consumer).finish().archives
                )
            );
    }
    Admission validate(
        const AtomicJournal::Snapshot& snapshot,
        ViewCompletion completion
    )
    {
        if (!completion)
            return std::unexpected(Code::Invalid);
        auto job = std::make_shared<Job>(Mode::Validate);
        job->viewCompletion = std::move(completion);
        auto admitted = reserve(job);
        if (!admitted)
            return admitted;
        protect(
            job,
            [&]
            {
                copyHeads(*job, snapshot);
                if (!job->building->heads.empty())
                    beginHead(*job);
                walk(job);
            }
        );
        return {};
    }
    template <Mode ModeValue, class Completion>
    Admission consume(
        std::shared_ptr<const AtomicJournal::Snapshot> snapshot,
        std::shared_ptr<const ReplayArchiveView> view,
        ReplayArchiveReadLimits budget,
        Completion completion
    )
    {
        if (!snapshot || !completion || !readLimits(budget))
            return std::unexpected(Code::Invalid);
        const auto head = snapshot->values.lower_bound(
            std::string(rd::archivePrefix)
        );
        const bool hasHeads = head != snapshot->values.end() &&
                              head->first.starts_with(
                                  rd::archivePrefix
                              );
        if ((view && (view->m_data->origin != origin ||
                      !view->matches(*snapshot))) ||
            (hasHeads && !view))
            return std::unexpected(Code::Invalid);
        auto job = std::make_shared<Job>(ModeValue);
        job->snapshot = std::move(snapshot);
        job->view = std::move(view);
        if constexpr (ModeValue == Mode::Inspect)
            job->inspectCompletion = std::move(completion);
        else
            job->assembleCompletion = std::move(completion);
        auto admitted = reserve(job);
        if (!admitted)
            return admitted;
        protect(
            job,
            [&]
            {
                job->input = rd::scan(
                    *job->snapshot,
                    budget.maxSnapshotKeys,
                    hasHeads
                );
                if constexpr (ModeValue == Mode::Inspect)
                    job->consumer.template emplace<1>(
                        std::move(job->input.anchors),
                        budget
                    );
                else
                    job->consumer.template emplace<2>(
                        std::move(job->input.anchors),
                        budget
                    );
                for (const auto& key : job->input.keys)
                    if (!key.directory)
                        consumeKey(*job, key);
                consumeNext(job);
            }
        );
        return {};
    }
    /// Borrowed capability remains alive until Reader and Store
    /// drains complete.
    Store& store;
    const Limits limits;
    const std::shared_ptr<const int> origin;
    /// Only Store callback chain mutates a job; admission/stats use
    /// this mutex.
    mutable std::mutex mutex;
    std::shared_ptr<Job> active;
    Stats counts;
    /// Logical cancellation never cancels or releases a physical
    /// Store read.
    std::atomic<bool> stopping{false};
};
ReplayArchiveView::ReplayArchiveView(std::shared_ptr<const Data> data)
    : m_data(std::move(data))
{
}
bool ReplayArchiveView::matches(
    const AtomicJournal::Snapshot& snapshot
) const noexcept
{
    auto it = snapshot.values.lower_bound(m_data->prefix);
    for (const auto& head : m_data->heads)
    {
        if (it == snapshot.values.end() || it->first != head.key ||
            it->second != head.bytes)
            return false;
        ++it;
    }
    return it == snapshot.values.end() ||
           !it->first.starts_with(rd::archivePrefix);
}
std::size_t ReplayArchiveView::packs() const noexcept
{
    return m_data->packs.size();
}
std::size_t ReplayArchiveView::groups() const noexcept
{
    return m_data->selectedGroups;
}
ReplayArchiveViewReader::ReplayArchiveViewReader(
    Store& store, Limits limits
)
    : m_state(std::make_shared<State>(store, limits))
{
}
ReplayArchiveViewReader::ReplayArchiveViewReader(Store& store)
    : ReplayArchiveViewReader(store, Limits{})
{
}
ReplayArchiveViewReader::~ReplayArchiveViewReader() noexcept
{
    stop();
}
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::validate(
    const AtomicJournal::Snapshot& snapshot, ViewCompletion completion
)
{
    const auto state = m_state;
    try
    {
        return state->validate(snapshot, std::move(completion));
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Code::Capacity);
    }
}
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::inspect(
    std::shared_ptr<const AtomicJournal::Snapshot> snapshot,
    std::shared_ptr<const ReplayArchiveView> view,
    ReplayArchiveReadLimits limits,
    InspectCompletion completion
)
{
    const auto state = m_state;
    try
    {
        return state->template consume<State::Mode::Inspect>(
            std::move(snapshot),
            std::move(view),
            limits,
            std::move(completion)
        );
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Code::Capacity);
    }
}
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::assemble(
    std::shared_ptr<const AtomicJournal::Snapshot> snapshot,
    std::shared_ptr<const ReplayArchiveView> view,
    ReplayArchiveReadLimits limits,
    AssembleCompletion completion
)
{
    const auto state = m_state;
    try
    {
        return state->template consume<State::Mode::Assemble>(
            std::move(snapshot),
            std::move(view),
            limits,
            std::move(completion)
        );
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Code::Capacity);
    }
}
void ReplayArchiveViewReader::stop() noexcept
{
    m_state->stopping.store(true, std::memory_order_release);
    std::lock_guard guard(m_state->mutex);
    m_state->counts.accepting = false;
}
ReplayArchiveViewReader::Stats
ReplayArchiveViewReader::stats() const noexcept
{
    std::lock_guard guard(m_state->mutex);
    auto out = m_state->counts;
    out.closed = m_state->stopping.load(std::memory_order_acquire) &&
                 !out.pending;
    return out;
}
} // namespace service::lobby