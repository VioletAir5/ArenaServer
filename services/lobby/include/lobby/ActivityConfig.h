/** @file
 * @brief Validated activity windows and atomic Lobby publication.
 */
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <expected>
#include <memory>
#include <optional>
#include <span>
#include <vector>

namespace service::lobby
{
struct ActivityWindow
{
    /// Stable activity identity within a catalog.
    std::uint64_t id{0};
    /// UTC opening and closing times. The closing instant is
    /// excluded.
    std::chrono::sys_seconds start{}, end{};
    /// Reward units per grant, maximum allowed grants and total
    /// budget.
    std::uint64_t rewardUnits{0}, maxGrants{0}, budget{0};
    /// Administrative enablement, independent of the schedule.
    bool enabled{false};
};

enum class ActivityConfigError
{
    Invalid,
    Conflict,
    StaleContent,
    NoRollback,
    Exhausted
};

/** @brief One immutable and semantically validated catalog. */
class ActivityConfig final
{
public:
    using Ptr = std::shared_ptr<const ActivityConfig>;
    static constexpr std::uint32_t supportedSchema = 1;
    static constexpr std::size_t maxActivities = 128;

    /** @brief Validates all activity windows before retaining them.
     * @param[in] schema Exact schema version of the incoming content.
     * @param[in] version Monotonic identity of the authored content.
     * @param[in] activities Complete contents of the proposed
     * catalog.
     */
    static std::expected<Ptr, ActivityConfigError> prepare(
        std::uint32_t schema,
        std::uint64_t version,
        std::vector<ActivityWindow> activities
    );

    /** @brief Returns one active activity at the supplied UTC time.
     */
    std::optional<ActivityWindow>
    active(std::uint64_t id, std::chrono::sys_seconds now) const;
    /** @brief Borrows entries in canonical order for durable
     * encoding. */
    std::span<const ActivityWindow> activities() const noexcept
    {
        return m_activities;
    }
    std::uint64_t version() const noexcept
    {
        return m_version;
    }

private:
    ActivityConfig(
        std::uint64_t version, std::vector<ActivityWindow> activities
    );
    /// Authored content version, retained when this catalog is
    /// restored.
    const std::uint64_t m_version;
    /// Validated activities sorted by ID.
    const std::vector<ActivityWindow> m_activities;
};

struct PublishedActivityConfig
{
    /// Monotonic publication identity, independent of content
    /// version.
    std::uint64_t epoch;
    /// Exact catalog pinned for the lifetime of this publication.
    ActivityConfig::Ptr config;
    /// Previous content retained for one rollback.
    ActivityConfig::Ptr previous{};
    /// Highest authored version accepted, including after a rollback.
    std::uint64_t versionFence{0};
};

/** @brief Atomically publishes complete Lobby activity catalogs.
 * One prior catalog remains available for an explicit rollback.
 */
class ActivityPublisher final
{
public:
    using Snapshot = std::shared_ptr<const PublishedActivityConfig>;

    /** @brief Installs a validated initial catalog at epoch 1. */
    explicit ActivityPublisher(ActivityConfig::Ptr initial);
    /** @brief Pins one whole publication for a caller's decision. */
    Snapshot snapshot() const noexcept;
    /** @brief Installs a prepared catalog against the supplied epoch.
     */
    std::expected<Snapshot, ActivityConfigError> publish(
        std::uint64_t expectedEpoch, ActivityConfig::Ptr prepared
    );
    /** @brief Restores the previous catalog in a new publication. */
    std::expected<Snapshot, ActivityConfigError>
    rollback(std::uint64_t expectedEpoch);

private:
    friend class ActivityAdmin;
    using Change = std::expected<Snapshot, ActivityConfigError>;
    static Change
    stagePublish(const Snapshot&, std::uint64_t, ActivityConfig::Ptr);
    static Change stageRollback(const Snapshot&, std::uint64_t);
    bool install(Snapshot expected, Snapshot next) noexcept;
    explicit ActivityPublisher(Snapshot recovered);

    /// Readers pin a coherent publication while a writer prepares its
    /// replacement.
    std::atomic<Snapshot> m_current;
};
} // namespace service::lobby
