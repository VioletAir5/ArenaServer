/** @file
 * @brief Stores immutable raw replay packs before canonical WAL
 * pruning.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <expected>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <boost/asio/any_io_executor.hpp>

namespace service::lobby
{
/** @brief Owns one exclusively locked archive directory and disk
 * writer.
 *
 * Admission and stop never wait for disk. Accepted work, including
 * owner delivery, retains its physical memory credit. Keep the
 * completion executor pumping until stats().closed. Destruction stops
 * and joins the actual writer; destroy after closed, or outside
 * latency-sensitive owners. Completions must not capture this
 * wrapper. No canonical WAL keys are removed by this class.
 */
class ReplayArchiveStore final
{
    struct State;
    struct Identity;

public:
    struct Config
    {
        /// Private archive directory; existing files remain charged
        /// as orphans.
        std::filesystem::path directory;
        /// Aggregate existing files, temporary files and reserved
        /// output bytes.
        std::size_t maxBytes{1024ULL * 1024 * 1024};
        /// Aggregate existing files and reserved new files, excluding
        /// the lock.
        std::size_t maxFiles{65536};
        /// Accepted disk jobs plus undelivered owner completions.
        std::size_t maxPending{8};
        /// Retained raw collections, encoded buffers and delivery
        /// storage.
        std::size_t maxPendingBytes{32 * 1024 * 1024};
    };
    struct Reference
    {
        /// Lowercase SHA-256 of the complete canonical body, without
        /// its footer.
        std::string digest;
        /// Index of one room group in the referenced immutable pack.
        std::uint32_t group{0};
        bool operator==(const Reference&) const = default;
    };
    struct Record
    {
        /// Physical singleton tick; adjacent records are strictly
        /// consecutive.
        std::uint64_t tick{0};
        /// Exact original canonical key, including its namespace.
        std::string key;
        /// Exact original canonical value; no inner replay codec is
        /// applied.
        std::string value;
        bool operator==(const Record&) const = default;
    };
    struct Group
    {
        /// Stable room and incarnation identifying this history.
        std::uint64_t room{0}, incarnation{0};
        /// Inclusive consecutive physical singleton range.
        std::uint64_t firstTick{0}, lastTick{0};
        /// Previous immutable group; chain continuity is checked by
        /// the caller.
        std::optional<Reference> previous;
        /// Exact ordered source keys and values, never reconstructed
        /// by hash.
        std::vector<Record> records;
        bool operator==(const Group&) const = default;
    };
    struct Pack
    {
        /// Content address of this validated pack.
        std::string digest;
        /// At most 64 groups and 4096 aggregate records, within one
        /// MiB wire.
        std::vector<Group> groups;
    };
    /** @brief Proves this instance completed file sync, publish and
     * directory sync.
     *
     * A validated read alone never creates a receipt. The private
     * identity prevents receipts from another directory or reopened
     * instance authorizing canonical deletion. Call owns() before
     * using the original exact records.
     */
    class Receipt final
    {
    public:
        /** @brief Exposes the immutable original records and content
         * address. */
        const Pack& pack() const noexcept;

    private:
        friend struct State;
        friend class ReplayArchiveStore;
        Receipt(
            std::shared_ptr<const Identity>,
            std::shared_ptr<const Pack>
        );
        /// Private, unforgeable identity for exactly one open store
        /// instance.
        std::shared_ptr<const Identity> m_identity;
        /// Durable original bytes remain alive while the receipt is
        /// retained.
        std::shared_ptr<const Pack> m_pack;
    };
    enum class Error
    {
        Invalid,
        Capacity,
        Unavailable,
        NotFound,
        Corrupt,
        Io,
        /// A mutating syscall or sync failed; reopen before further
        /// writes.
        OutcomeUnknown
    };
    struct Stats
    {
        /// Successful durable writes, validated reads and rejected
        /// admissions.
        std::uint64_t written{0}, read{0}, rejected{0};
        /// Uncertain I/O, user callback exceptions and failed owner
        /// deliveries.
        std::uint64_t ioFailures{0}, callbackFailures{0},
            deliveryFailures{0};
        /// Physical jobs and their retained memory, through owner
        /// delivery. External receipt/pack references require a
        /// separate caller retention budget.
        std::size_t pending{0}, pendingBytes{0};
        /// All observed pack/temp bytes and file count, including
        /// orphans.
        std::size_t fileBytes{0}, files{0};
        /// Worst-case output reserved before accepted work reaches
        /// disk.
        std::size_t reservedBytes{0}, reservedFiles{0};
        /// Admission state and uncertainty quarantine.
        bool accepting{true}, poisoned{false};
        /// The writer closed descriptors; closed also requires all
        /// deliveries.
        bool writerStopped{false}, closed{false};
    };
    using WriteResult = std::
        expected<std::shared_ptr<const Receipt>, Error>;
    using ReadResult = std::
        expected<std::shared_ptr<const Pack>, Error>;
    using WriteCompletion = std::function<void(WriteResult)>;
    using ReadCompletion = std::function<void(ReadResult)>;

    /** @brief Inventories bounded existing files, locks the directory
     * and starts I/O. */
    ReplayArchiveStore(boost::asio::any_io_executor, Config);
    ~ReplayArchiveStore() noexcept;
    ReplayArchiveStore(const ReplayArchiveStore&) = delete;
    ReplayArchiveStore& operator=(const ReplayArchiveStore&) = delete;
    /** @brief Admits raw records; rejection identifies its reason and
     * invokes no completion. One full output is reserved even for a
     * duplicate; a full directory may reject an identical write with
     * Capacity. */
    std::expected<void, Error>
        write(std::vector<Group>, WriteCompletion);
    /** @brief Reads and validates one bounded immutable pack, without
     * modifying disk. */
    std::expected<void, Error>
    read(std::string digest, ReadCompletion);
    /** @brief Accepts only a durable receipt minted by this exact
     * open instance, until stop requests its admission fence. */
    bool owns(const Receipt&) const noexcept;
    /** @brief Rejects new work and drains accepted physical jobs
     * without blocking. */
    void stop() noexcept;
    /** @brief Returns synchronized accounting without waiting for
     * I/O. */
    Stats stats() const noexcept;

private:
    /// Disk work and prepared owner deliveries independently retain
    /// state.
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby