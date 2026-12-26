// CACHE MIRROR: actual five Histogram unit cases; not independently built.
#include "lobby/AckLatencyHistogram.h"
#include "lobby/LobbyAuthority.h"
#include <limits>
#include <numeric>
#include <gtest/gtest.h>
using service::lobby::AckLatencyHistogram;
using Authority = service::lobby::LobbyAuthority;

TEST(AckLatencyHistogramTest, EveryFiniteBoundaryIsRightClosed)
{
    static_assert(sizeof(AckLatencyHistogram) == 992);
    static_assert(sizeof(Authority::AutoAckObservation) == 48);
    for (std::size_t index = 0;
         index < AckLatencyHistogram::bucketCount;
         ++index)
    {
        const auto upper = *AckLatencyHistogram::upperBoundNanos(index
        );
        EXPECT_EQ(AckLatencyHistogram::bucketIndex(upper), index);
        if (index + 1 < AckLatencyHistogram::bucketCount)
            EXPECT_EQ(
                AckLatencyHistogram::bucketIndex(upper + 1),
                index + 1
            );
        else
            EXPECT_FALSE(AckLatencyHistogram::bucketIndex(upper + 1));
    }
    EXPECT_EQ(AckLatencyHistogram::bucketIndex(0), 0);
    EXPECT_FALSE(AckLatencyHistogram::upperBoundNanos(116));
    AckLatencyHistogram histogram;
    for (auto lag :
         {0ULL, 100'000ULL, 100'001ULL, 10'000'000ULL, 10'000'001ULL})
        histogram.recordLagNanos(lag);
    EXPECT_EQ(histogram.buckets[0], 2);
    EXPECT_EQ(histogram.buckets[1], 1);
    EXPECT_EQ(histogram.buckets[99], 1);
    EXPECT_EQ(histogram.buckets[100], 1);
    EXPECT_EQ(histogram.over10ms, 1);
    EXPECT_EQ(histogram.sampleCount, 5);
    EXPECT_EQ(histogram.totalAckCount, 5);
    EXPECT_EQ(histogram.totalLagNanos, 20'200'002);
}

TEST(
    AckLatencyHistogramTest,
    OverflowRemainsCountedAndInvalidatesPercentile
)
{
    AckLatencyHistogram histogram;
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos);
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos + 1);
    EXPECT_EQ(histogram.buckets.back(), 1);
    EXPECT_EQ(histogram.sampleCount, 2);
    EXPECT_EQ(histogram.totalAckCount, 2);
    EXPECT_EQ(histogram.over10ms, 2);
    EXPECT_EQ(histogram.overflow, 1);
    EXPECT_EQ(
        std::accumulate(
            histogram.buckets.begin(),
            histogram.buckets.end(),
            std::uint64_t{0}
        ) + histogram.overflow,
        histogram.sampleCount
    );
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, MissingAndInvalidNeverBecomeFastSamples)
{
    AckLatencyHistogram histogram;
    histogram.recordLagNanos(0);
    histogram.recordMissingDue();
    histogram.recordInvalidLag();
    EXPECT_EQ(histogram.totalAckCount, 3);
    EXPECT_EQ(histogram.sampleCount, 1);
    EXPECT_EQ(histogram.missingDue, 1);
    EXPECT_EQ(histogram.invalidLag, 1);
    EXPECT_EQ(histogram.buckets.front(), 1);
    EXPECT_EQ(
        histogram.totalAckCount,
        histogram.sampleCount + histogram.missingDue +
            histogram.invalidLag
    );
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, SaturatingCountersNeverWrap)
{
    AckLatencyHistogram histogram;
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    histogram.buckets.front() = max;
    histogram.totalAckCount = max;
    histogram.sampleCount = max;
    histogram.over10ms = max;
    histogram.overflow = max;
    histogram.totalLagNanos = max;
    histogram.missingDue = max;
    histogram.invalidLag = max;
    histogram.recordLagNanos(1);
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos + 1);
    histogram.recordMissingDue();
    histogram.recordInvalidLag();
    EXPECT_EQ(histogram.saturationMask, 255);
    EXPECT_EQ(histogram.totalAckCount, max);
    EXPECT_EQ(histogram.sampleCount, max);
    EXPECT_EQ(histogram.totalLagNanos, max);
    EXPECT_EQ(histogram.buckets.front(), max);
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, ExactP99RankReturnsOnlyAnUpperBound)
{
    AckLatencyHistogram single;
    EXPECT_FALSE(single.p99UpperBoundNanos());
    single.recordLagNanos(0);
    EXPECT_EQ(single.p99UpperBoundNanos(), 100'000);
    for (const std::uint64_t count : {99, 100, 101})
    {
        AckLatencyHistogram histogram;
        for (std::uint64_t index = 1; index < count; ++index)
            histogram.recordLagNanos(10'000'000);
        histogram.recordLagNanos(10'000'001);
        EXPECT_EQ(
            histogram.p99UpperBoundNanos(),
            count == 99 ? 20'000'000 : 10'000'000
        );
    }
    AckLatencyHistogram inconsistent;
    inconsistent.recordLagNanos(1);
    ++inconsistent.buckets.front();
    EXPECT_FALSE(inconsistent.p99UpperBoundNanos());
}

