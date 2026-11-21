/** @file
 * @brief Persists atomic authority mutations before publishing
 * immutable state.
 */
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <filesystem>
#include <functional>
#include <iterator>
#include <map>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <boost/asio/any_io_executor.hpp>

#include "persistence/DurationStats.h"

namespace arena::persistence
{
/** @brief Owns a bounded journal and its single disk writer.
 *
 * Construction performs bounded recovery and takes an exclusive
 * directory lock. commit() and stop() never wait for disk. Accepted
 * completions run serially on the supplied executor, after the batch
 * is synced or definitively rejected. The executor must remain alive
 * and pumping until stats().closed. Destruction requests shutdown and
 * joins the real worker; destroy outside a latency-sensitive owner,
 * or after closed is observed. A callback cannot retain this object.
 *
 * A successful revision acknowledges local fdatasync, not replicated
 * durability. OutcomeUnknown fences further writes; reopen and
 * inspect state to reconcile it.
 */
class AtomicJournal final
{
    struct State;

public:
    struct Config
    {
        /// Explicit directory containing authority.wal and its
        /// exclusive lock.
        std::filesystem::path directory;
        /// Maximum canonical journal size, including checkpoint
        /// frames. Overwritten history is compacted before this bound
        /// is reached.
        std::size_t maxBytes{256 * 1024 * 1024};
        /// Maximum encoded mutation payload; never greater than four
        /// MiB.
        std::size_t maxRecordBytes{4 * 1024 * 1024};
        /// Accepted jobs, including disk work and undelivered
        /// completions.
        std::size_t maxPending{64};
        /// Retained mutation capacities and estimated encoded
        /// buffers.
        std::size_t maxPendingBytes{16 * 1024 * 1024};
        /// Bounds detached key/value copies independently of journal
        /// growth. The transition proof separately retains at most
        /// maxPendingBytes of admitted mutation capacity.
        std::size_t maxStateBytes{32 * 1024 * 1024};
        /// Maximum live keys in a detached state snapshot.
        std::size_t maxKeys{65536};
        /// Last-reader snapshots handed to the existing writer,
        /// including the one currently being destroyed. A full queue
        /// falls back to inline deletion without rejecting a commit.
        std::size_t maxReclaimSnapshots{8};
        /// Conservative retained snapshot/proof charge accepted by
        /// the reclamation queue; external reader loans are separate.
        std::size_t maxReclaimBytes{32 * 1024 * 1024};
        /// Optional exact keys whose unchanged Put bytes may be
        /// omitted by the writer after original capacity preflight.
        /// Empty slots disable filtering. Owned keys are bounded to
        /// 256 bytes, including retained capacity. If every admitted
        /// mutation would be omitted, keep the first configured key
        /// present in that batch as its nonempty durable anchor.
        std::array<std::string, 2> unchangedPutKeys{};
        /// Exact keys eligible for smaller append records that reuse
        /// unchanged bytes from the previous committed values.
        /// Empty slots disable the corresponding key.
        std::array<std::string, 2> splicePutKeys{};
        /// Optional key namespace eligible for the same predecessor
        /// encoding. Empty disables prefix matching.
        std::string splicePutPrefix{};
        /// Records bounded diagnostic durations without changing
        /// admission or durability. Disabled takes no clock readings.
        bool observeTimings{false};
        /// Compress large append records when built with LZ4.
        /// Recovery decodes both formats regardless of this setting.
        bool compressAppendRecords{false};
    };

    struct Mutation
    {
        /// Nonempty binary key, bounded to 256 bytes.
        std::string key;
        /// Missing value deletes the key; present empty value stores
        /// empty bytes.
        std::optional<std::string> value;
    };

    /** @brief Owns a sorted index of immutable journal entries.
     * Separate revisions may share an unchanged key and value without
     * retaining the previous snapshot or any mutable string
     * reference.
     */
    class Values final
    {
    public:
        using value_type = std::pair<const std::string, std::string>;

    private:
        using Row = std::shared_ptr<const value_type>;
        using Rows = std::vector<Row>;

    public:
        class const_iterator
        {
        public:
            using iterator_category = std::forward_iterator_tag;
            using value_type = Values::value_type;
            using difference_type = std::ptrdiff_t;
            using reference = const value_type&;
            using pointer = const value_type*;

            const_iterator() = default;
            reference operator*() const noexcept
            {
                return **m_position;
            }
            pointer operator->() const noexcept
            {
                return m_position->get();
            }
            const_iterator& operator++() noexcept
            {
                ++m_position;
                return *this;
            }
            const_iterator operator++(int) noexcept
            {
                const auto before = *this;
                ++*this;
                return before;
            }
            bool operator==(const const_iterator&) const = default;

        private:
            friend class Values;
            explicit const_iterator(Rows::const_iterator position
            ) noexcept
                : m_position(position)
            {
            }
            Rows::const_iterator m_position{};
        };

        Values() = default;
        explicit Values(std::map<std::string, std::string> entries);
        const_iterator begin() const noexcept;
        const_iterator end() const noexcept;
        const_iterator lower_bound(std::string_view key
        ) const noexcept;
        const_iterator find(std::string_view key) const noexcept;
        bool contains(std::string_view key) const noexcept;
        const std::string& at(std::string_view key) const;
        std::size_t size() const noexcept;
        bool empty() const noexcept;
        bool operator==(const Values& other) const noexcept;
        /** @brief Replaces an entry without exposing mutable shared
         * bytes. */
        void insert_or_assign(std::string key, std::string value);
        std::pair<const_iterator, bool>
        emplace(std::string key, std::string value);
        std::size_t erase(std::string_view key);

        /** @brief Merges a bounded, unique write set into a new
         * sorted index. */
        Values withMutations(std::span<const Mutation> mutations
        ) const;
        /** @brief Reports actual index slots, including unused
         * storage. */
        std::size_t capacity() const noexcept;

    private:
        Rows::const_iterator lower(std::string_view key
        ) const noexcept;
        Rows m_rows;
    };

    struct Snapshot
    {
        /// Strictly increasing revision of one complete durable
        /// mutation batch.
        std::uint64_t revision{0};
        /// Detached index over immutable, potentially shared entries.
        Values values;

        Snapshot() = default;
        Snapshot(
            std::uint64_t initialRevision,
            std::map<std::string, std::string> initialValues
        )
            : revision(initialRevision)
            , values(std::move(initialValues))
        {
        }
        Snapshot(std::uint64_t initialRevision, Values initialValues)
            : revision(initialRevision)
            , values(std::move(initialValues))
        {
        }
        /** @brief Verifies the complete result of one namespace
         * transition.
         * @param[in] base Exact published predecessor, not a copied
         * revision.
         * @param[in] prefix Nonempty binary namespace prefix.
         * @param[in] expected Sorted, unique mutations belonging to
         * the prefix. Unmentioned keys must remain unchanged.
         * Unrelated namespaces and same-value writes are permitted.
         * The identical snapshot verifies only an empty expected
         * batch; recovered views have no predecessor. Checking costs
         * depend on this write set, not retained history.
         */
        bool verifiesNamespaceTransition(
            const Snapshot& base,
            std::string_view prefix,
            std::span<const Mutation> expected
        ) const noexcept;
        /** @brief Verifies the exact published whole-keyspace
         * transition. Unexpected changed puts/deletes in any
         * namespace fail. As with the namespace proof, unchanged
         * writes are permitted and a copied/recovered target cannot
         * borrow another object's proof. The sorted, unique expected
         * set and admitted writes bound the cost; this method does
         * not allocate or scan retained values.
         */
        bool verifiesTransition(
            const Snapshot& base, std::span<const Mutation> expected
        ) const noexcept;

    private:
        friend struct AtomicJournal::State;
        /// Weak provenance never retains an unbounded chain of old
        /// snapshots.
        std::weak_ptr<const Snapshot> m_predecessor;
        /// Copies cannot reuse another published object's transition
        /// proof.
        std::weak_ptr<const Snapshot> m_identity;
        /// Moved before I/O; retained capacity is bounded by
        /// maxPendingBytes.
        std::vector<Mutation> m_writes;
        /// Frozen before publication; zero means preparation did not
        /// finish and deletion must remain inline.
        std::size_t m_reclaimCharge{0};
        /// Intrusive handoff is used only after the last strong
        /// reader has gone. It never retains a shared ownership/proof
        /// chain.
        Snapshot* m_reclaimNext{nullptr};
    };

    enum class Error
    {
        /// The caller's expected revision no longer matches current
        /// durable state.
        Conflict,
        /// A journal, record, state or key bound prevented any write.
        Capacity,
        /// An earlier uncertain write quarantined this writer.
        Unavailable,
        /// A write or sync failed after write admission; disk may
        /// contain the batch.
        OutcomeUnknown
    };

    struct Stats
    {
        struct Timing
        {
            /// Accepted enqueue to writer dequeue, including earlier
            /// disk work and snapshot reclamation on that worker.
            DurationStats workerQueue;
            /// Preparation of successful appends, excluding
            /// checkpoint construction and replacement.
            DurationStats writerPreparation;
            /// Complete append writeAll elapsed for successful
            /// appends, excluding sync.
            DurationStats appendWrite;
            /// Successful append syncFile elapsed, including any
            /// interrupted fdatasync retries; excludes recovery.
            DurationStats appendSync;
            /// Successful checkpoint construction plus replacement,
            /// including file sync, rename and directory sync.
            DurationStats checkpoint;
            /// Before posting to callback entry, excluding callback
            /// execution. Recorded when callback accounting retires.
            DurationStats ownerDelivery;
        };
        /// Fully synced and published batches.
        std::uint64_t committed{0};
        /// Complete checkpoint replacements; logical revision is
        /// unchanged.
        std::uint64_t compactions{0};
        /// Expected-revision failures, with no disk mutation.
        std::uint64_t conflicts{0};
        /// Immediate invalid, full or closed admission rejections.
        std::uint64_t rejected{0};
        /// Uncertain write or sync failures.
        std::uint64_t ioFailures{0};
        /// User callback exceptions, isolated from the owner
        /// executor.
        std::uint64_t callbackFailures{0};
        /// Executor handoff failures; closed remains false if
        /// delivery is lost.
        std::uint64_t deliveryFailures{0};
        /// Accepted jobs still writing, queued or awaiting owner
        /// delivery.
        std::size_t pending{0};
        /// Conservative retained charge for all accepted jobs.
        std::size_t pendingBytes{0};
        /// Last fully acknowledged file prefix, excluding uncertain
        /// writes.
        std::size_t fileBytes{0};
        /// Admission is open and no uncertain write has occurred.
        bool accepting{true};
        /// Subsequent disk mutations are forbidden after uncertainty.
        bool poisoned{false};
        /// The worker has closed all journal, directory and lock
        /// descriptors.
        bool writerStopped{false};
        /// All physical I/O has ended and accepted completions were
        /// delivered.
        bool closed{false};
        /// Queue credit includes snapshots currently being deleted.
        std::size_t reclaimPending{0}, reclaimBytes{0};
        /// Maximum simultaneously charged reclamation credit.
        std::size_t reclaimPeakPending{0}, reclaimPeakBytes{0};
        /// Completed snapshot handoffs on the existing disk writer.
        std::uint64_t reclaimedSnapshots{0};
        /// Off-writer final releases deleted inline because handoff
        /// was full, oversized, unprepared or closed. A snapshot
        /// outliving the whole journal has no remaining counter sink.
        std::uint64_t reclaimFallbacks{0};
        /// Fixed storage; populated only when observeTimings is set.
        Timing timing{};
    };

    using Result = std::expected<std::uint64_t, Error>;
    using Completion = std::function<void(Result)>;

    /** @brief Recovers one validated prefix and starts a private disk
     * worker. */
    AtomicJournal(
        boost::asio::any_io_executor executor, Config config
    );
    ~AtomicJournal() noexcept;
    AtomicJournal(const AtomicJournal&) = delete;
    AtomicJournal& operator=(const AtomicJournal&) = delete;

    /** @brief Returns one immutable durable version from any thread.
     * Readers may outlive this journal. The last release may hand
     * deletion to its bounded writer queue while running; pressure or
     * shutdown preserves inline destruction. Weak proof identities
     * expire at the last strong release, before deferred deletion.
     */
    std::shared_ptr<const Snapshot> snapshot() const noexcept;
    /** @brief Admits one bounded CAS batch without waiting for the
     * writer.
     * @return False rejects immediately and never invokes completion.
     */
    bool commit(
        std::uint64_t expectedRevision,
        std::vector<Mutation> mutations,
        Completion completion
    );
    /** @brief Rejects new jobs and drains accepted work; safe to
     * repeat. */
    void stop() noexcept;
    /** @brief Observes accounting without waiting for disk or the
     * owner loop. */
    Stats stats() const noexcept;

private:
    /// The worker and queued owner deliveries retain state
    /// independently of callers.
    std::shared_ptr<State> m_state;
};
} // namespace arena::persistence
