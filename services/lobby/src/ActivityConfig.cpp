/** @file
 * @brief Validates and publishes immutable activity configuration.
 */
#include "lobby/ActivityConfig.h"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

namespace service::lobby
{
ActivityConfig::ActivityConfig(
    std::uint64_t version, std::vector<ActivityWindow> activities
)
    : m_version(version)
    , m_activities(std::move(activities))
{
}

std::expected<ActivityConfig::Ptr, ActivityConfigError>
ActivityConfig::prepare(
    std::uint32_t schema,
    std::uint64_t version,
    std::vector<ActivityWindow> activities
)
{
    if (schema != supportedSchema || !version ||
        activities.size() > maxActivities)
        return std::unexpected(ActivityConfigError::Invalid);

    std::ranges::sort(activities, {}, &ActivityWindow::id);
    std::uint64_t previous{0};
    for (const auto& activity : activities)
    {
        // Divide first so validation cannot overflow the reward
        // budget.
        if (!activity.id || activity.id == previous ||
            activity.start < std::chrono::sys_seconds{} ||
            activity.start >= activity.end || !activity.rewardUnits ||
            !activity.maxGrants ||
            activity.maxGrants >
                activity.budget / activity.rewardUnits)
            return std::unexpected(ActivityConfigError::Invalid);
        previous = activity.id;
    }
    return Ptr(new ActivityConfig(version, std::move(activities)));
}

std::optional<ActivityWindow> ActivityConfig::active(
    std::uint64_t id, std::chrono::sys_seconds now
) const
{
    const auto activity = std::ranges::lower_bound(
        m_activities,
        id,
        {},
        &ActivityWindow::id
    );
    if (activity == m_activities.end() || activity->id != id ||
        !activity->enabled || now < activity->start ||
        now >= activity->end)
        return std::nullopt;
    return *activity;
}

ActivityPublisher::ActivityPublisher(ActivityConfig::Ptr initial)
{
    if (!initial)
        throw std::invalid_argument(
            "missing initial activity configuration"
        );
    m_highestVersion = initial->version();
    m_current.store(std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{1, std::move(initial)}
    ));
}

ActivityPublisher::Snapshot
ActivityPublisher::snapshot() const noexcept
{
    return m_current.load(std::memory_order_acquire);
}

std::expected<ActivityPublisher::Snapshot, ActivityConfigError>
ActivityPublisher::replace(
    std::uint64_t currentEpoch, const ActivityConfig::Ptr& config
)
{
    if (currentEpoch == std::numeric_limits<std::uint64_t>::max())
        return std::unexpected(ActivityConfigError::Exhausted);
    auto next = std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{currentEpoch + 1, config}
    );
    m_current.store(next, std::memory_order_release);
    return next;
}

std::expected<ActivityPublisher::Snapshot, ActivityConfigError>
ActivityPublisher::publish(
    std::uint64_t expectedEpoch, ActivityConfig::Ptr prepared
)
{
    if (!prepared)
        return std::unexpected(ActivityConfigError::Invalid);
    std::lock_guard lock(m_writer);
    const auto current = snapshot();
    if (current->epoch != expectedEpoch)
        return std::unexpected(ActivityConfigError::Conflict);
    if (prepared->version() <= m_highestVersion)
        return std::unexpected(ActivityConfigError::StaleContent);
    auto published = replace(current->epoch, prepared);
    if (published)
    {
        m_highestVersion = prepared->version();
        m_previous = current->config;
    }
    return published;
}

std::expected<ActivityPublisher::Snapshot, ActivityConfigError>
ActivityPublisher::rollback(std::uint64_t expectedEpoch)
{
    std::lock_guard lock(m_writer);
    const auto current = snapshot();
    if (current->epoch != expectedEpoch)
        return std::unexpected(ActivityConfigError::Conflict);
    if (!m_previous)
        return std::unexpected(ActivityConfigError::NoRollback);
    auto published = replace(current->epoch, m_previous);
    if (published)
        m_previous.reset();
    return published;
}
} // namespace service::lobby
