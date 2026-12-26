/** @file @brief CACHE-ONLY proposed tests; not compiled or executed. */
#include "AckLatencyHistogram.candidate.h"
#include <gtest/gtest.h>
#include <numeric>
using H=service::lobby::proposal::AutoAckHistogram;
TEST(AutoAckHistogram, EveryBoundaryIsRightClosed)
{
    for(std::size_t i=0;i<H::bucketCount;++i)
    {
        const auto upper=*H::upperBoundNanos(i);
        EXPECT_EQ(H::bucketIndex(upper),i);
        if(i+1<H::bucketCount) EXPECT_EQ(H::bucketIndex(upper+1),i+1);
        else EXPECT_FALSE(H::bucketIndex(upper+1));
    }
    EXPECT_EQ(H::bucketIndex(0),0);
}
TEST(AutoAckHistogram, ExactNanosecondThresholdNeverRoundsIntoSuccess)
{
    H h;
    for(auto n:{0ULL,100'000ULL,100'001ULL,10'000'000ULL,10'000'001ULL})
        h.recordLagNanos(n);
    EXPECT_EQ(h.buckets[0],2);
    EXPECT_EQ(h.buckets[1],1);
    EXPECT_EQ(h.buckets[99],1);
    EXPECT_EQ(h.buckets[100],1);
    EXPECT_EQ(h.sampleCount,5);
    EXPECT_EQ(h.over10ms,1);
    EXPECT_EQ(h.saturationMask,0);
}
TEST(AutoAckHistogram, OverflowIsNeverDropped)
{
    H h;
    h.recordLagNanos(H::finiteMaxNanos);
    h.recordLagNanos(H::finiteMaxNanos+1);
    EXPECT_EQ(h.buckets.back(),1);
    EXPECT_EQ(h.overflow,1);
    EXPECT_EQ(h.sampleCount,2);
    EXPECT_EQ(h.over10ms,2);
    EXPECT_EQ(std::accumulate(h.buckets.begin(),h.buckets.end(),
                             std::uint64_t{0})+h.overflow,h.sampleCount);
}
TEST(AutoAckHistogram, MissingAndInvalidAreSeparateFailures)
{
    H h;
    h.recordMissingDue();
    h.recordInvalidLag();
    EXPECT_EQ(h.missingDue,1);
    EXPECT_EQ(h.invalidLag,1);
    EXPECT_EQ(h.sampleCount,0);
    EXPECT_EQ(h.buckets.front(),0);
    EXPECT_EQ(h.sampleCount+h.missingDue+h.invalidLag,2);
}
TEST(AutoAckHistogram, EveryOverflowSaturatesAndRaisesStickyFlag)
{
    H h;
    constexpr auto max=std::numeric_limits<std::uint64_t>::max();
    h.buckets[0]=h.sampleCount=h.over10ms=h.overflow=h.totalLagNanos=
        h.missingDue=h.invalidLag=max;
    h.recordLagNanos(1);
    h.recordLagNanos(H::finiteMaxNanos+1);
    h.recordMissingDue();
    h.recordInvalidLag();
    EXPECT_EQ(h.saturationMask,127);
    EXPECT_EQ(h.sampleCount,max);
    EXPECT_EQ(h.totalLagNanos,max);
}
