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
    m_current.store(std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{1, initial, {}, initial->version()}
    ));
}

ActivityPublisher::ActivityPublisher(Snapshot recovered)
    : m_current(std::move(recovered))
{
}

ActivityPublisher::Snapshot
ActivityPublisher::snapshot() const noexcept
{
    return m_current.load(std::memory_order_acquire);
}

ActivityPublisher::Change ActivityPublisher::stagePublish(
    const Snapshot& current,
    std::uint64_t expectedEpoch,
    ActivityConfig::Ptr prepared
)
{
    if (!prepared)
        return std::unexpected(ActivityConfigError::Invalid);
    if (current->epoch != expectedEpoch)
        return std::unexpected(ActivityConfigError::Conflict);
    if (prepared->version() <= current->versionFence)
        return std::unexpected(ActivityConfigError::StaleContent);
    if (current->epoch == std::numeric_limits<std::uint64_t>::max())
        return std::unexpected(ActivityConfigError::Exhausted);
    const auto version = prepared->version();
    return std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{
            current->epoch + 1,
            std::move(prepared),
            current->config,
            version}
    );
}

ActivityPublisher::Change ActivityPublisher::stageRollback(
    const Snapshot& current, std::uint64_t expectedEpoch
)
{
    if (current->epoch != expectedEpoch)
        return std::unexpected(ActivityConfigError::Conflict);
    if (!current->previous)
        return std::unexpected(ActivityConfigError::NoRollback);
    if (current->epoch == std::numeric_limits<std::uint64_t>::max())
        return std::unexpected(ActivityConfigError::Exhausted);
    return std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{
            current->epoch + 1,
            current->previous,
            {},
            current->versionFence}
    );
}

bool ActivityPublisher::install(
    Snapshot expected, Snapshot next
) noexcept
{
    return m_current.compare_exchange_strong(
        expected,
        std::move(next),
        std::memory_order_acq_rel,
        std::memory_order_acquire
    );
}

ActivityPublisher::Change ActivityPublisher::publish(
    std::uint64_t expectedEpoch, ActivityConfig::Ptr prepared
)
{
    const auto current = snapshot();
    auto next = stagePublish(
        current,
        expectedEpoch,
        std::move(prepared)
    );
    if (next && !install(current, *next))
        return std::unexpected(ActivityConfigError::Conflict);
    return next;
}

ActivityPublisher::Change
ActivityPublisher::rollback(std::uint64_t expectedEpoch)
{
    const auto current = snapshot();
    auto next = stageRollback(current, expectedEpoch);
    if (next && !install(current, *next))
        return std::unexpected(ActivityConfigError::Conflict);
    return next;
}
} // namespace service::lobby
