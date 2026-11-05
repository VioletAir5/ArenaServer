/** @file
 * @brief Validates bounded immutable replay-file chains and consumes
 * their selected history.
 */
#pragma once

#include <expected>
#include <functional>
#include <memory>

#include "lobby/ReplayArchive.h"
#include "lobby/ReplayArchiveStore.h"

namespace service::lobby
{
class ReplayArchiveViewReader;
/** @brief Holds file-chain proofs and exact canonical head bytes,
 * never raw record copies.
 *
 * This is a necessary storage-chain view, not proof that a current
 * room tail or gameplay checksums are valid. inspect()/assemble()
 * check those separately. Retained views own no Store, descriptor or
 * worker thread. Caller budgets externally retained views and
 * complete assembled replay logs independently.
 */
class ReplayArchiveView final
{
    struct Data;

public:
    /** @brief Compares the entire exact head KV set, independently of
     * global revision. */
    bool matches(const AtomicJournal::Snapshot&) const noexcept;
    /** @brief Reports unique packs and selected canonical groups. */
    std::size_t packs() const noexcept;
    std::size_t groups() const noexcept;

private:
    friend class ReplayArchiveViewReader;
    explicit ReplayArchiveView(std::shared_ptr<const Data>);
    /// Immutable metadata, selected group masks and bounded pack
    /// traversal order.
    std::shared_ptr<const Data> m_data;
};
/** @brief Owns one asynchronous startup/offline read operation over a
 * borrowed Store.
 *
 * File work uses the real Store disk owner. No Reader thread or
 * descriptor is created. Accepted operations complete once; I/O
 * completions run serially on the Store completion strand, while
 * no-I/O completion may run inline. Rejected admissions never invoke
 * completion. All callback captures retain private state/jobs, never
 * this wrapper. Keep Store alive through reader shutdown and through
 * its own stopped/closed drain before destroying it.
 *
 * stop() fences new operations and requests logical cancellation. It
 * never abandons an accepted physical Store read. closed means the
 * Reader operation and user callback have ended; Store separately
 * retains its physical delivery loan through its callback tail.
 * Reader destruction only requests stop. Store defaults support the
 * at-most-two physical read loans during sequential handoff; a
 * smaller Store budget may return Capacity and is never bypassed.
 * This reader is not connected to a live Authority owner or default
 * startup.
 */
class ReplayArchiveViewReader final
{
    struct State;

public:
    struct Limits
    {
        /// Canonical head count, independent of live map cardinality.
        std::size_t maxHeads{4096};
        /// Unique reachable immutable packs and memoized group
        /// descriptions.
        std::size_t maxPacks{4096}, maxGroups{262144};
        /// Canonical archived singleton count and exact original
        /// key/value bytes.
        std::uint64_t maxSourceRecords{2000000},
            maxSourceBytes{1024ULL * 1024 * 1024};
        /// Retained metadata capacities; raw Store buffers are
        /// separately charged there.
        std::size_t maxMetadataBytes{64 * 1024 * 1024};
    };
    struct Stats
    {
        /// Actual Store read admissions and metadata cache hits
        /// across operations.
        std::uint64_t reads{0}, cacheHits{0};
        /// Completed operations, rejected admissions and user
        /// callback exceptions.
        std::uint64_t completed{0}, rejected{0}, callbackFailures{0};
        /// One active operation, including its user callback.
        std::size_t pending{0}, metadataBytes{0};
        /// New operations are fenced after stop; closed waits for
        /// real delivery.
        bool accepting{true}, closed{false};
    };
    using Admission = std::expected<void, ReplayArchiveErrorCode>;
    using ViewResult = std::expected<
        std::shared_ptr<const ReplayArchiveView>,
        ReplayArchiveError>;
    using InspectResult = std::
        expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>;
    using AssembleResult = std::
        expected<std::vector<ReplayArchive>, ReplayArchiveError>;
    using ViewCompletion = std::function<void(ViewResult)>;
    using InspectCompletion = std::function<void(InspectResult)>;
    using AssembleCompletion = std::function<void(AssembleResult)>;

    /** @brief Borrows the current read capability; it must outlive
     * all accepted work. */
    ReplayArchiveViewReader(ReplayArchiveStore&, Limits);
    explicit ReplayArchiveViewReader(ReplayArchiveStore&);
    ~ReplayArchiveViewReader() noexcept;
    ReplayArchiveViewReader(const ReplayArchiveViewReader&) = delete;
    ReplayArchiveViewReader&
    operator=(const ReplayArchiveViewReader&) = delete;
    /** @brief Copies bounded head metadata before return; it does not
     * pin this snapshot. */
    Admission
    validate(const AtomicJournal::Snapshot&, ViewCompletion);
    /** @brief Consumes legacy/archive/live history without evaluating
     * room physics. */
    Admission inspect(
        std::shared_ptr<const AtomicJournal::Snapshot>,
        std::shared_ptr<const ReplayArchiveView>,
        ReplayArchiveReadLimits,
        InspectCompletion
    );
    /** @brief Replays all ordered inputs and validates every complete
     * checksum and checkpoint. */
    Admission assemble(
        std::shared_ptr<const AtomicJournal::Snapshot>,
        std::shared_ptr<const ReplayArchiveView>,
        ReplayArchiveReadLimits,
        AssembleCompletion
    );
    /** @brief Requests cancellation while retaining accepted physical
     * read loans. */
    void stop() noexcept;
    /** @brief Observes synchronized Reader accounting, independent of
     * Store accounting. */
    Stats stats() const noexcept;

private:
    /// Accepted callbacks keep state alive independently of wrapper
    /// destruction.
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby