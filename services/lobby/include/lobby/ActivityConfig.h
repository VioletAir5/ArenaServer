/** @file
 * @brief Validated activity windows and atomic Lobby publication.
 */
#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <expected>
#include <memory>
#include <mutex>
#include <optional>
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
    std::expected<Snapshot, ActivityConfigError> replace(
        std::uint64_t currentEpoch, const ActivityConfig::Ptr& config
    );

    /// Cross-thread readers acquire a complete immutable publication.
    std::atomic<Snapshot> m_current;
    /// Serializes publication and owns all preceding content
    /// metadata.
    std::mutex m_writer;
    /// The version fence remains monotonic even after a rollback.
    std::uint64_t m_highestVersion{0};
    /// Last active catalog, consumed by rollback.
    ActivityConfig::Ptr m_previous;
};
} // namespace service::lobby
