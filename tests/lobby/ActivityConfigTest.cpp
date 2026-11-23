#include "lobby/ActivityConfig.h"

#include <atomic>
#include <barrier>
#include <chrono>
#include <limits>
#include <thread>
#include <vector>

#include <gtest/gtest.h>

namespace
{
using namespace service::lobby;
using namespace std::chrono_literals;

constexpr auto opening = std::chrono::sys_seconds(100s);
constexpr auto closing = opening + 10s;

ActivityWindow activity(std::uint64_t units = 1)
{
    return {7, opening, closing, units, 2, units * 2, true};
}

TEST(ActivityConfigTest, InvalidCatalogsLeaveTheActiveVersionIntact)
{
    auto initial = ActivityConfig::prepare(1, 1, {activity()});
    ASSERT_TRUE(initial);
    ActivityPublisher publisher(*initial);
    const auto before = publisher.snapshot();
    using enum ActivityConfigError;
    EXPECT_EQ(
        ActivityConfig::prepare(2, 2, {activity()}),
        std::unexpected(Invalid)
    );
    EXPECT_EQ(
        ActivityConfig::prepare(1, 0, {activity()}),
        std::unexpected(Invalid)
    );
    EXPECT_EQ(
        ActivityConfig::prepare(1, 2, {activity(), activity()}),
        std::unexpected(Invalid)
    );
    const auto excessive = std::vector<ActivityWindow>(
        ActivityConfig::maxActivities + 1,
        activity()
    );
    EXPECT_EQ(
        ActivityConfig::prepare(1, 2, excessive),
        std::unexpected(Invalid)
    );

    auto wrong = activity();
    wrong.end = opening;
    EXPECT_EQ(
        ActivityConfig::prepare(1, 2, {wrong}),
        std::unexpected(Invalid)
    );
    wrong = activity();
    wrong.rewardUnits = std::numeric_limits<std::uint64_t>::max();
    wrong.budget = wrong.rewardUnits;
    EXPECT_EQ(
        ActivityConfig::prepare(1, 2, {wrong}),
        std::unexpected(Invalid)
    );
    EXPECT_EQ(
        publisher.publish(1, nullptr),
        std::unexpected(Invalid)
    );
    EXPECT_EQ(publisher.snapshot(), before);
}

TEST(
    ActivityConfigTest,
    WindowIsHalfOpenAndUsesAdministrativeEnablement
)
{
    auto closed = activity();
    ++closed.id;
    closed.enabled = false;
    auto prepared = ActivityConfig::prepare(
        1,
        5,
        {closed, activity()}
    );
    ASSERT_TRUE(prepared);
    EXPECT_FALSE((*prepared)->active(7, opening - 1s));
    EXPECT_TRUE((*prepared)->active(7, opening));
    EXPECT_TRUE((*prepared)->active(7, closing - 1s));
    EXPECT_FALSE((*prepared)->active(7, closing));
    EXPECT_FALSE((*prepared)->active(8, opening));
    EXPECT_FALSE((*prepared)->active(9, opening));
}

TEST(
    ActivityConfigTest,
    RollbackRestoresContentUnderANewPublicationEpoch
)
{
    auto first = ActivityConfig::prepare(1, 10, {activity(10)});
    auto next = ActivityConfig::prepare(1, 11, {activity(11)});
    ASSERT_TRUE(first && next);
    ActivityPublisher publisher(*first);
    const auto held = publisher.snapshot();

    EXPECT_EQ(
        publisher.publish(0, *next),
        std::unexpected(ActivityConfigError::Conflict)
    );
    const auto published = publisher.publish(1, *next);
    ASSERT_TRUE(published);
    const auto recovered = publisher.rollback((*published)->epoch);
    ASSERT_TRUE(recovered);
    EXPECT_EQ((*published)->epoch, 2u);
    EXPECT_EQ((*recovered)->epoch, 3u);
    EXPECT_EQ((*recovered)->config, *first);
    EXPECT_EQ(publisher.snapshot(), *recovered);
    EXPECT_EQ(held->epoch, 1u);
    EXPECT_EQ(held->config, *first);
    EXPECT_EQ((*published)->config, *next);
    EXPECT_EQ(
        publisher.publish(3, *next),
        std::unexpected(ActivityConfigError::StaleContent)
    );
    EXPECT_EQ(
        publisher.rollback(3),
        std::unexpected(ActivityConfigError::NoRollback)
    );
}

TEST(
    ActivityConfigTest,
    TenThousandReadsPinCoherentSnapshotsDuringUpdates
)
{
    auto initial = ActivityConfig::prepare(1, 1, {activity(1)});
    ASSERT_TRUE(initial);
    ActivityPublisher publisher(*initial);

    constexpr int parallelReaders = 8;
    constexpr int readsPerReader = 1250;
    std::barrier begin(parallelReaders + 1);
    std::atomic<int> incoherent{0}, observed{0};
    std::vector<std::jthread> readers;
    for (int n = 0; n < parallelReaders; ++n)
    {
        readers.emplace_back(
            [&]
            {
                begin.arrive_and_wait();
                std::uint64_t lastEpoch{0};
                for (int i = 0; i < readsPerReader; ++i)
                {
                    auto value = publisher.snapshot();
                    const auto entry = value->config->active(
                        7,
                        opening
                    );
                    if (!entry || value->epoch < lastEpoch ||
                        value->config->version() !=
                            entry->rewardUnits ||
                        entry->budget != 2 * entry->rewardUnits)
                        ++incoherent;
                    lastEpoch = value->epoch;
                    ++observed;
                }
            }
        );
    }
    begin.arrive_and_wait();
    for (std::uint64_t version = 2; version < 52; ++version)
    {
        auto next = ActivityConfig::prepare(
            1,
            version,
            {activity(version)}
        );
        ASSERT_TRUE(next);
        const auto installed = publisher.publish(
            publisher.snapshot()->epoch,
            *next
        );
        ASSERT_TRUE(installed);
        ASSERT_TRUE(publisher.rollback((*installed)->epoch));
    }
    for (auto& reader : readers)
        reader.join();

    EXPECT_EQ(observed.load(), 10000);
    EXPECT_EQ(incoherent.load(), 0);
    EXPECT_EQ(publisher.snapshot()->config, *initial);
}
} // namespace
