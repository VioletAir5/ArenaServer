#include "../../services/lobby/src/NormalAckObserver.h"

#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <new>
#include <type_traits>

#include <gtest/gtest.h>

namespace
{
using namespace std::chrono_literals;
using namespace service::lobby::detail;
using Authority = service::lobby::LobbyAuthority;
using Identity = service::lobby::RoomIdentity;
using Time = Authority::Clock::time_point;
using Event = Authority::AutoAckObservation;
alignas(Authority) std::array<std::byte, sizeof(Authority)> tokens[2];
thread_local bool watchAllocations = false;
thread_local std::size_t allocationCount = 0;
// Opaque identity tokens are compared only; no Authority is
// constructed or dereferenced. These arithmetic tests do not claim
// durable I/O acceptance.
const Authority* source(std::size_t index = 0)
{
    return reinterpret_cast<const Authority*>(tokens[index].data());
}
Event event(
    Identity id,
    std::uint64_t ordinal,
    Time first,
    std::chrono::nanoseconds lag = 100us
)
{
    const auto due = first + std::chrono::nanoseconds(
                                 (ordinal - 1) * 50'000'000
                             );
    return {id, ordinal, first, due, due + lag};
}
template <std::size_t Count>
void selected(
    FixedNormalAckObserver<1, Count>& observer,
    Time first,
    std::chrono::nanoseconds lag = 100us
)
{
    for (std::uint64_t ordinal = 201; ordinal < 201 + Count;
         ++ordinal)
        observer.observe(
            source(),
            event({1, 1}, ordinal, first, lag)
        );
}
template <std::size_t Count>
Time warm(FixedNormalAckObserver<1, Count>& observer)
{
    const auto begun = observer.begin(source(), {{{1, 1}}}, {999, 1});
    EXPECT_TRUE(begun);
    const auto first = observer.status().warmStart;
    observer.observe(source(), event({1, 1}, 1, first));
    EXPECT_TRUE(observer.arm());
    return first;
}
} // namespace

extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t bytes)
{
    if (watchAllocations)
        ++allocationCount;
    return __real__Znwm(bytes);
}

TEST(NormalAckObserver, ProductionCountAndInlineStorageAreFixed)
{
    static_assert(NormalAckObserver::expected == 1'200'000);
    static_assert(NormalAckObserver::bitmapWords == 18'750);
    static_assert(sizeof(NormalAckObserver) <= 512 * 1024);
    static_assert(!std::is_move_constructible_v<NormalAckObserver>);
    NormalAckObserver observer;
    EXPECT_EQ(observer.status().missing, 1'200'000u);
    EXPECT_FALSE(observer.status().p99UpperNanos);
    EXPECT_FALSE(observer.exportFinal());
}
TEST(
    NormalAckObserver,
    BeginCannotRetimeTheFixedWindowOrReplaceManifest
)
{
    FixedNormalAckObserver<2, 4> observer;
    ASSERT_TRUE(observer.begin(source(), {{{2, 1}, {1, 1}}}, {999, 1})
    );
    const auto original = observer.status();
    EXPECT_EQ(original.start - original.warmStart, 10s);
    EXPECT_EQ(original.end - original.start, 200ms);
    EXPECT_EQ(original.tailDeadline - original.end, 30s);
    EXPECT_FALSE(
        observer.begin(source(1), {{{3, 1}, {4, 1}}}, {998, 1})
    );
    const auto unchanged = observer.status();
    EXPECT_EQ(unchanged.warmStart, original.warmStart);
    EXPECT_EQ(unchanged.start, original.start);
    EXPECT_EQ(unchanged.end, original.end);
    EXPECT_NE(unchanged.lifecycleErrors & observer.RepeatedBegin, 0u);
}
TEST(NormalAckObserver, InvalidManifestCannotBeRepairedByASecondBegin)
{
    const std::array<std::array<Identity, 2>, 3> invalid{
        {{{{1, 1}, {1, 1}}},
         {{{0, 1}, {2, 1}}},
         {{{999, 1}, {2, 1}}}}};
    for (const auto& ids : invalid)
    {
        FixedNormalAckObserver<2, 4> observer;
        EXPECT_FALSE(observer.begin(source(), ids, {999, 1}));
        EXPECT_FALSE(
            observer.begin(source(), {{{1, 1}, {2, 1}}}, {999, 1})
        );
        EXPECT_TRUE(observer.finalize(0, true));
        EXPECT_EQ(observer.status().missing, 8u);
        EXPECT_FALSE(observer.status().p99UpperNanos);
    }
}
TEST(
    NormalAckObserver, OriginalFirstDueAndOrdinalsSelectEveryRoomOnce
)
{
    FixedNormalAckObserver<2, 4> observer;
    ASSERT_TRUE(observer.begin(source(), {{{2, 1}, {1, 1}}}, {999, 1})
    );
    const auto start = observer.status().warmStart;
    const auto firstA = start - 100ms, firstB = start - 125ms;
    observer.observe(source(), event({1, 1}, 3, firstA));
    auto warmedB = event({2, 1}, 3, firstB);
    warmedB.acknowledged = start + 100us;
    observer.observe(source(), warmedB);
    observer.observe(source(), event({999, 1}, 1, start));
    ASSERT_EQ(observer.status().warmRooms, 2u);
    ASSERT_TRUE(observer.arm());
    for (std::uint64_t index = 0; index < 4; ++index)
    {
        observer.observe(
            source(),
            event({1, 1}, 203 + index, firstA)
        );
        observer.observe(
            source(),
            event({2, 1}, 204 + index, firstB)
        );
    }
    EXPECT_EQ(observer.status().seen, 8u);
    EXPECT_FALSE(observer.status().p99UpperNanos);
    ASSERT_TRUE(observer.finalize(0, true));
    const auto output = observer.exportFinal();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->bitmap[0], 255u);
    EXPECT_EQ(output->rows[0].identity, (Identity{1, 1}));
    EXPECT_EQ(output->rows[0].firstDue, firstA);
    EXPECT_EQ(output->rows[0].low, 203u);
    EXPECT_EQ(output->rows[0].high, 206u);
    EXPECT_EQ(output->rows[1].firstDue, firstB);
    EXPECT_EQ(output->rows[1].low, 204u);
    EXPECT_EQ(output->histogram->sampleCount, 8u);
    ASSERT_TRUE(output->status.p99UpperNanos);
    EXPECT_EQ(*output->status.p99UpperNanos, 100'000u);
}
TEST(
    NormalAckObserver, T1IsExclusiveAndSelectedLateAcksRemainEligible
)
{
    FixedNormalAckObserver<1, 4> observer;
    const auto first = warm(observer);
    for (std::uint64_t ordinal = 201; ordinal < 204; ++ordinal)
        observer.observe(source(), event({1, 1}, ordinal, first));
    auto late = event({1, 1}, 204, first);
    late.acknowledged = observer.status().end + 2s;
    observer.observe(source(), late);
    auto excluded = event({1, 1}, 205, first);
    excluded.acknowledged = observer.status().end + 3s;
    observer.observe(source(), excluded);
    ASSERT_TRUE(observer.finalize(0, true));
    EXPECT_EQ(observer.status().seen, 4u);
    ASSERT_TRUE(observer.status().p99UpperNanos);
    EXPECT_EQ(*observer.status().p99UpperNanos, 2'560'000'000u);
}
TEST(
    NormalAckObserver, OnePercentPastTheOriginalTailCannotPassAFastP99
)
{
    FixedNormalAckObserver<1, 100> observer;
    const auto first = warm(observer);
    for (std::uint64_t ordinal = 201; ordinal < 300; ++ordinal)
        observer.observe(
            source(),
            event({1, 1}, ordinal, first, 10ms)
        );
    auto late = event({1, 1}, 300, first);
    late.acknowledged = observer.status().tailDeadline + 1ns;
    observer.observe(source(), late);
    ASSERT_TRUE(observer.finalize(0, true));
    ASSERT_TRUE(observer.exportFinal());
    EXPECT_EQ(observer.status().missing, 0u);
    EXPECT_NE(
        observer.status().lifecycleErrors & observer.TailExceeded,
        0u
    );
    // Histogram rank alone would pass: 99 fast samples out of 100.
    EXPECT_EQ(
        observer.exportFinal()->histogram->p99UpperBoundNanos(),
        10'000'000u
    );
    EXPECT_FALSE(observer.status().p99UpperNanos);
}
TEST(
    NormalAckObserver,
    InvalidIdentityGenerationOrderDueAndLagStaySticky
)
{
    for (unsigned kind = 0; kind < 7; ++kind)
    {
        FixedNormalAckObserver<1, 2> observer;
        ASSERT_TRUE(observer.begin(source(), {{{1, 1}}}, {999, 1}));
        const auto first = observer.status().warmStart;
        observer.observe(source(), event({1, 1}, 1, first));
        auto value = event({1, 1}, 2, first);
        const Authority* identity = source();
        if (kind == 0)
            identity = source(1);
        if (kind == 1)
            value.room = {3, 1};
        if (kind == 2)
            value = event({1, 1}, 2, first + 1ns);
        if (kind == 3)
            value = event({1, 1}, 1, first);
        if (kind == 4)
            value.due += 1ns;
        if (kind == 5)
            value.acknowledged = value.due - 1ns;
        if (kind == 6)
            value.ordinal = 0;
        observer.observe(identity, value);
        EXPECT_NE(observer.status().collectorErrors, 0u) << kind;
        ASSERT_TRUE(observer.finalize(0, true));
        EXPECT_EQ(observer.status().expectedCount, 2u);
        EXPECT_FALSE(observer.status().p99UpperNanos);
    }
}
TEST(
    NormalAckObserver, StopAndPrematureFinalizeRetainTheActualAckTail
)
{
    FixedNormalAckObserver<1, 2> observer;
    const auto first = warm(observer);
    observer.observe(source(), event({1, 1}, 201, first));
    observer.requestStop();
    EXPECT_FALSE(observer.finalize(0, false));
    EXPECT_FALSE(observer.exportFinal());
    EXPECT_EQ(observer.status().missing, 1u);
    observer.observe(source(), event({1, 1}, 202, first));
    ASSERT_TRUE(observer.finalize(0, true));
    EXPECT_EQ(observer.status().missing, 0u);
    EXPECT_TRUE(observer.status().p99UpperNanos);
}
TEST(
    NormalAckObserver,
    MissingLastBitmapBitNeverBecomesAPartialPercentile
)
{
    FixedNormalAckObserver<1, 65> observer;
    const auto first = warm(observer);
    for (std::uint64_t ordinal = 201; ordinal < 265; ++ordinal)
        observer.observe(source(), event({1, 1}, ordinal, first));
    ASSERT_TRUE(observer.finalize(0, true));
    const auto view = observer.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_EQ(view->bitmap.size(), 2u);
    EXPECT_EQ(
        view->bitmap[0],
        std::numeric_limits<std::uint64_t>::max()
    );
    EXPECT_EQ(view->bitmap[1], 0u);
    EXPECT_EQ(view->status.missing, 1u);
    EXPECT_FALSE(view->status.p99UpperNanos);
}
TEST(
    NormalAckObserver,
    RealObservationFailuresAndPostDrainCallbacksInvalidateSuccess
)
{
    for (bool failure : {false, true})
    {
        FixedNormalAckObserver<1, 2> observer;
        const auto first = warm(observer);
        selected(observer, first);
        ASSERT_TRUE(observer.finalize(failure ? 1 : 0, true));
        if (!failure)
        {
            ASSERT_TRUE(observer.status().p99UpperNanos);
            observer.observe(source(), event({1, 1}, 203, first));
            EXPECT_NE(
                observer.status().lifecycleErrors &
                    observer.CallbackAfterDrain,
                0u
            );
        }
        EXPECT_FALSE(observer.status().p99UpperNanos);
        EXPECT_EQ(observer.exportFinal()->histogram->sampleCount, 2u);
    }
}
TEST(NormalAckObserver, FinalizedStorageCannotBeResetOrRearmed)
{
    FixedNormalAckObserver<1, 2> observer;
    const auto first = warm(observer);
    selected(observer, first);
    ASSERT_TRUE(observer.finalize(0, true));
    const auto view = observer.exportFinal();
    ASSERT_TRUE(view);
    EXPECT_TRUE(observer.finalize(0, true));
    EXPECT_FALSE(observer.arm());
    EXPECT_FALSE(observer.begin(source(1), {{{3, 1}}}, {998, 1}));
    EXPECT_EQ(view->bitmap[0], 3u);
    EXPECT_EQ(observer.status().seen, 2u);
    EXPECT_FALSE(observer.status().p99UpperNanos);
}
TEST(
    NormalAckObserver,
    OriginalCollectorRejectsArithmeticLateArmAndSaturation
)
{
    using Core = DueCohortCollector<1, 2>;
    EXPECT_FALSE(Core::before(Time::min(), Time::max()));
    EXPECT_EQ(Core::before(Time{}, Time{} + 1ns), 1u);
    std::array<std::uint64_t, Core::bitmapWords> bits{};
    Core::Histogram histogram;
    const auto first = Authority::Clock::now() - 2s;
    {
        Core late(
            source(),
            {{{1, 1}}},
            bits,
            histogram,
            first,
            Identity{999, 1}
        );
        late.observe(source(), event({1, 1}, 1, first));
        EXPECT_FALSE(late.arm(first + 1s, first + 1100ms));
        EXPECT_NE(late.errors() & Core::Arm, 0u);
    }
    bits.fill(0);
    histogram = {};
    const auto now = Authority::Clock::now();
    Core saturated(
        source(),
        {{{1, 1}}},
        bits,
        histogram,
        now,
        Identity{999, 1}
    );
    saturated.observe(source(), event({1, 1}, 1, now));
    ASSERT_TRUE(saturated.arm(now + 10s, now + 10100ms));
    histogram.totalLagNanos = std::numeric_limits<std::uint64_t>::max(
    );
    saturated.observe(source(), event({1, 1}, 201, now, 1ns));
    EXPECT_NE(saturated.errors() & Core::HistogramInvalid, 0u);
    EXPECT_NE(
        histogram.saturationMask & Core::Histogram::TotalLag,
        0u
    );
    EXPECT_FALSE(saturated.p99UpperBoundNanos(0, true));
}
TEST(
    NormalAckObserver,
    ComponentCallsNeverAllocatePerAckOrDuringFinalization
)
{
    // Confirm that this target's --wrap reaches the intended
    // scalar-new path. This probe does not cover malloc or
    // whole-service leakage.
    using ScalarNew = void* (*)(std::size_t);
    ScalarNew volatile allocate = &::operator new;
    allocationCount = 0;
    watchAllocations = true;
    void* positive = allocate(8);
    watchAllocations = false;
    ::operator delete(positive);
    EXPECT_EQ(allocationCount, 1u);

    FixedNormalAckObserver<1, 2> observer;
    allocationCount = 0;
    watchAllocations = true;
    const bool begun = observer.begin(source(), {{{1, 1}}}, {999, 1});
    const auto first = observer.status().warmStart;
    observer.observe(source(), event({1, 1}, 1, first));
    const bool armed = observer.arm();
    observer.observe(source(), event({1, 1}, 201, first));
    observer.observe(source(), event({1, 1}, 202, first));
    observer.requestStop();
    const bool frozen = observer.finalize(0, true);
    const auto view = observer.exportFinal();
    watchAllocations = false;
    EXPECT_TRUE(begun && armed && frozen && view.has_value());
    EXPECT_EQ(allocationCount, 0u);
}
