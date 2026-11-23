#include "room/Aoi.h"

#include <algorithm>
#include <array>
#include <limits>
#include <random>
#include <vector>

#include <gtest/gtest.h>

namespace
{
using namespace service::room;

TEST(AoiTest, ExactInclusiveRadiusAcrossNegativeAndPositiveCells)
{
    AoiIndex index(10, 5);
    ASSERT_TRUE(index.insert(4, {-11, 0}));
    ASSERT_TRUE(index.insert(1, {-1, 0}));
    ASSERT_TRUE(index.insert(2, {5, 8}));
    ASSERT_TRUE(index.insert(3, {-9, 8}));

    std::vector<AoiEntity> hits;
    index.query({-1, 0}, 10, hits, 1);
    ASSERT_EQ(hits.size(), 2U);
    EXPECT_EQ(hits[0].identity.id, 2U);
    EXPECT_EQ(hits[1].identity.id, 4U);

    index.query({-11, 0}, 0, hits);
    ASSERT_EQ(hits.size(), 1U);
    EXPECT_EQ(hits.front().identity.id, 4U);
}

TEST(AoiTest, SparseHugeRangeAndSquaredDistanceDoNotOverflow)
{
    constexpr auto low = std::numeric_limits<std::int32_t>::min();
    constexpr auto high = std::numeric_limits<std::int32_t>::max();
    AoiIndex index(1, 3);
    ASSERT_TRUE(index.insert(1, {high, low}));
    ASSERT_TRUE(index.insert(2, {high, high}));
    std::vector<AoiEntity> hits;
    index.query(
        {low, low},
        std::numeric_limits<std::uint32_t>::max(),
        hits
    );
    ASSERT_EQ(hits.size(), 1U);
    EXPECT_EQ(hits.front().identity.id, 1U);
}

TEST(
    AoiTest,
    MovingAndRemovingUpdatesReverseSlotsAndRejectsStaleIdentity
)
{
    AoiIndex index(10, 3);
    const auto first = index.insert(1, {-2, 1});
    const auto second = index.insert(2, {-4, 4});
    const auto third = index.insert(3, {-9, 8});
    ASSERT_TRUE(first && second && third);
    EXPECT_FALSE(index.insert(4, {0, 0}));

    EXPECT_TRUE(index.move(*first, {15, -15}));
    EXPECT_TRUE(index.erase(*third));
    EXPECT_TRUE(index.move(*second, {-15, 22}));
    const auto replacement = index.insert(3, {-9, 8});
    ASSERT_TRUE(replacement);
    EXPECT_NE(*third, *replacement);
    EXPECT_FALSE(index.erase(*third));
    EXPECT_FALSE(index.move(*third, {0, 0}));

    std::vector<AoiEntity> hits;
    index.query({0, 0}, 40, hits);
    ASSERT_EQ(hits.size(), 3u);
    EXPECT_EQ(hits[0].position, (AoiPoint{15, -15}));
    EXPECT_EQ(hits[1].position, (AoiPoint{-15, 22}));
    EXPECT_EQ(hits[2].identity, *replacement);
}

TEST(AoiTest, DiffAndBroadcastRespectObserverAndEntityGenerations)
{
    AoiIndex index(16, 8);
    const auto watcher = index.insert(100, {1, 2});
    const auto peer = index.insert(110, {2, 2});
    ASSERT_TRUE(watcher && peer);

    std::vector<AoiEntity> before, after;
    index.query({1, 2}, 10, before, watcher->id);
    ASSERT_TRUE(index.erase(*peer));
    const auto replacement = index.insert(110, {2, 3});
    ASSERT_TRUE(replacement);
    index.query({1, 2}, 10, after, watcher->id);
    const auto delta = aoiChanges(before, after);
    ASSERT_EQ(delta.size(), 2u);
    EXPECT_EQ(delta[0], (AoiChange{AoiChangeKind::Leave, before[0]}));
    EXPECT_EQ(delta[1], (AoiChange{AoiChangeKind::Enter, after[0]}));

    constexpr auto bytes = AoiOutbox::accountedBytes;
    AoiOutbox limit(3, 2 * bytes, 2);
    EXPECT_TRUE(limit.append(*watcher, delta));
    EXPECT_FALSE(limit.append(*watcher, delta));
    EXPECT_FALSE(limit.append(*replacement, delta));
    ASSERT_TRUE(index.erase(*watcher));
    const auto newWatcher = index.insert(100, {1, 2});
    ASSERT_TRUE(newWatcher);
    EXPECT_TRUE(limit.drain(index).empty());
    EXPECT_TRUE(limit.append(*newWatcher, delta));
    EXPECT_EQ(limit.drain(index).size(), 2u);

    AoiOutbox partial(10, 10 * bytes, 1);
    EXPECT_FALSE(partial.append(*newWatcher, delta));
    EXPECT_TRUE(partial.drain(index).empty());
    const auto firstChange = std::span(delta).first(1);
    EXPECT_TRUE(partial.append(*newWatcher, firstChange));
    EXPECT_FALSE(partial.append(*newWatcher, firstChange));
    EXPECT_EQ(partial.drain(index).size(), 1u);
}

TEST(AoiTest, TenThousandEntitiesWithTenPercentMovingMatchFullScan)
{
    constexpr std::size_t count = 10000;
    AoiIndex index(40, count);
    std::mt19937 random(5219);
    std::uniform_int_distribution coordinate(-2400, 2400);
    std::vector<AoiEntity> entities;
    for (std::size_t i = 0; i < count; ++i)
    {
        const AoiPoint point{coordinate(random), coordinate(random)};
        const auto identity = index.insert(i + 1, point);
        ASSERT_TRUE(identity);
        entities.push_back({*identity, point});
    }
    for (std::size_t i = 0; i < count; i += 10)
    {
        auto& entity = entities[i];
        entity.position.x += 90;
        entity.position.y -= 80;
        ASSERT_TRUE(index.move(entity.identity, entity.position));
    }

    std::vector<AoiEntity> expected, got;
    constexpr auto radius = 65;
    for (const auto& observer : entities)
    {
        expected.clear();
        for (const auto& entity : entities)
        {
            if (entity.identity.id == observer.identity.id)
                continue;
            const auto dx = observer.position.x - entity.position.x;
            const auto dy = observer.position.y - entity.position.y;
            if (dx * dx + dy * dy <= radius * radius)
                expected.push_back(entity);
        }
        index.query(
            observer.position,
            radius,
            got,
            observer.identity.id
        );
        ASSERT_EQ(got, expected) << observer.identity.id;
    }
}
} // namespace
