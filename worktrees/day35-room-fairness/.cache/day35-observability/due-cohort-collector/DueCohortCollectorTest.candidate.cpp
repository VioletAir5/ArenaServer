/** @file
 * @brief CACHE-ONLY standalone candidate; no build or execution
 * performed. This file owns its allocation counter: do not link into
 * a product/GTest ELF.
 */
#include <cstdlib>
#include <new>

#include "DueCohortCollector.candidate.h"
using namespace std::chrono_literals;
namespace
{
std::size_t allocations = 0;
}
void* operator new(std::size_t n)
{
    ++allocations;
    if (void* p = std::malloc(n ? n : 1))
        return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n)
{
    return ::operator new(n);
}
void operator delete(void* p) noexcept
{
    std::free(p);
}
void operator delete[](void* p) noexcept
{
    std::free(p);
}
void operator delete(void* p, std::size_t) noexcept
{
    std::free(p);
}
void operator delete[](void* p, std::size_t) noexcept
{
    std::free(p);
}
void* operator new(std::size_t n, std::align_val_t alignment)
{
    ++allocations;
    void* p = nullptr;
    if (posix_memalign(
            &p,
            static_cast<std::size_t>(alignment),
            n ? n : 1
        ) == 0)
        return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n, std::align_val_t a)
{
    return ::operator new(n, a);
}
void operator delete(void* p, std::align_val_t) noexcept
{
    std::free(p);
}
void operator delete[](void* p, std::align_val_t) noexcept
{
    std::free(p);
}
void operator delete(void* p, std::size_t, std::align_val_t) noexcept
{
    std::free(p);
}
void operator delete[](
    void* p, std::size_t, std::align_val_t
) noexcept
{
    std::free(p);
}

namespace
{
using C = arena::benchmark::DueCohortCollector<2, 2>;
using Time = C::Time;
using I = C::Identity;
using O = C::Observation;
using H = C::Histogram;
void check(bool condition) noexcept
{
    if (!condition)
        std::abort();
}
const auto* instance = reinterpret_cast<const C::Authority*>(
    std::uintptr_t{1}
);
struct Fixture
{
    H histogram{};
    std::array<std::uint64_t, C::bitmapWords> bits{};
    Time now = C::Clock::now(), first = now - 1s, start = now + 1s,
         end = start + 100ms;
    C cohort{
        instance, {I{2, 1}, I{1, 1}}, bits, histogram, now, I{99, 1}};
    O event(
        I id,
        std::uint64_t ordinal,
        std::chrono::nanoseconds lag = 1ns
    )
    {
        auto due = first + std::chrono::nanoseconds(
                               (ordinal - 1) * C::periodNanos
                           );
        return {id, ordinal, first, due, due + lag};
    }
    void warm()
    {
        cohort.observe(instance, event({1, 1}, 1));
        cohort.observe(instance, event({2, 1}, 1));
        check(cohort.warmRooms() == 2);
    }
    std::uint64_t low() const
    {
        return *C::before(first, start) + 1;
    }
    void arm()
    {
        warm();
        check(cohort.arm(start, end));
    }
    void fill()
    {
        for (auto room : {I{1, 1}, I{2, 1}})
            for (auto ordinal : {low(), low() + 1})
                cohort.observe(instance, event(room, ordinal));
    }
};
void halfOpenMathAndOverflow()
{
    const Time zero{};
    check(C::before(zero, zero) == 0);
    check(C::before(zero, zero + 50ms) == 1);
    check(C::before(zero, zero + 50ms + 1ns) == 2);
    check(
        *C::before(zero, zero + 200ms) -
            *C::before(zero, zero + 100ms) ==
        2
    );
    check(!C::before(
        Time{std::chrono::nanoseconds::min()},
        Time{std::chrono::nanoseconds::max()}
    ));
    static_assert(
        arena::benchmark::NormalDueCohort::expected == 1'200'000
    );
    static_assert(
        arena::benchmark::NormalDueCohort::bitmapWords * 8 == 150'000
    );
    static_assert(sizeof(H) == 992);
}
void completeOnlyAfterLateAck()
{
    Fixture f;
    f.arm();
    const auto before = allocations;
    f.cohort.observe(instance, f.event({1, 1}, f.low()));
    f.cohort.observe(instance, f.event({1, 1}, f.low() + 1, 200ms));
    f.cohort.observe(instance, f.event({2, 1}, f.low()));
    check(f.cohort.missing() == 1);
    check(!f.cohort.p99UpperBoundNanos(0, true));
    f.cohort.observe(instance, f.event({2, 1}, f.low() + 1));
    f.cohort.observe(
        instance,
        f.event({1, 1}, f.low() + 2)
    ); // Due==T1 excluded.
    f.cohort.observe(
        instance,
        f.event({99, 1}, 1)
    ); // Explicit hot excluded.
    check(allocations == before);
    check(f.cohort.complete() && f.histogram.sampleCount == 4);
    check(f.histogram.over10ms == 1);
    check(!f.cohort.p99UpperBoundNanos(1, true));
    check(!f.cohort.p99UpperBoundNanos(0, false));
    check(f.cohort.p99UpperBoundNanos(0, true) == 320'000'000);
}
void duplicateCannotReplaceMissing()
{
    Fixture f;
    f.arm();
    auto e = f.event({1, 1}, f.low());
    f.cohort.observe(instance, e);
    f.cohort.observe(instance, e);
    check(f.cohort.seen() == 1 && f.cohort.missing() == 3);
    check(f.cohort.errors() & C::DuplicateOrReordered);
    check(!f.cohort.p99UpperBoundNanos(0, true));
}
void unknownGenerationFormulaAndLag()
{
    Fixture unknown;
    unknown.arm();
    unknown.cohort.observe(
        instance,
        unknown.event({5, 1}, unknown.low())
    );
    check(unknown.cohort.errors() & C::UnknownRoom);
    Fixture generation;
    generation.arm();
    auto changed = generation.event({1, 1}, generation.low());
    changed.firstDue += 50ms;
    changed.due += 50ms;
    changed.acknowledged += 50ms;
    generation.cohort.observe(instance, changed);
    check(generation.cohort.errors() & C::Generation);
    Fixture formula;
    formula.arm();
    auto bad = formula.event({1, 1}, formula.low());
    bad.due += 1ns;
    bad.acknowledged += 1ns;
    formula.cohort.observe(instance, bad);
    check(formula.cohort.errors() & C::DueFormula);
    Fixture lag;
    lag.arm();
    auto negative = lag.event({1, 1}, lag.low());
    negative.acknowledged = negative.due - 1ns;
    lag.cohort.observe(instance, negative);
    check(lag.cohort.errors() & C::InvalidLag);
    Fixture overflow;
    overflow.arm();
    overflow.cohort.observe(
        instance,
        overflow.event(
            {1, 1},
            overflow.low(),
            std::chrono::nanoseconds(H::finiteMaxNanos + 1)
        )
    );
    check(overflow.cohort.seen() == 1);
    check(
        overflow.histogram.overflow == 1 &&
        (overflow.cohort.errors() & C::HistogramInvalid)
    );
}
void armFailsClosedWithoutMovingContract()
{
    Fixture missing;
    missing.cohort.observe(instance, missing.event({1, 1}, 1));
    check(!missing.cohort.arm(missing.start, missing.end));
    Fixture late;
    late.warm();
    check(!late.cohort.arm(late.now - 1ms, late.now + 99ms));
    Fixture extend;
    extend.warm();
    check(
        !extend.cohort.arm(extend.now + 11s, extend.now + 11s + 100ms)
    );
    H histogram;
    std::array<std::uint64_t, 0> noBits{};
    C capacity(
        instance,
        {I{1, 1}, I{2, 1}},
        noBits,
        histogram,
        C::Clock::now()
    );
    check(capacity.errors() & C::Configuration);
    Fixture wrongInstance;
    wrongInstance.arm();
    wrongInstance.cohort.observe(
        nullptr,
        wrongInstance.event({1, 1}, wrongInstance.low())
    );
    check(wrongInstance.cohort.errors() & C::Instance);
}
void histogramTamperingIsNotProof()
{
    Fixture f;
    f.arm();
    f.fill();
    f.bits[0] &= ~std::uint64_t{1};
    check(!f.cohort.p99UpperBoundNanos(0, true));
    Fixture g;
    g.arm();
    g.fill();
    ++g.histogram.sampleCount;
    check(!g.cohort.p99UpperBoundNanos(0, true));
    Fixture h;
    h.arm();
    h.fill();
    h.histogram.saturationMask = H::TotalLag;
    check(!h.cohort.p99UpperBoundNanos(0, true));
}

void differentOriginsAndNonGridBoundaries()
{
    H histogram;
    std::array<std::uint64_t, C::bitmapWords> bits{};
    const auto now = C::Clock::now();
    const auto start = now + 1s + 7ms, end = start + 100ms;
    const std::array<I, 2> identities{I{1, 1}, I{2, 1}};
    const std::array<Time, 2> first{now - 1s + 13ms, now - 1s + 37ms};
    C cohort(instance, identities, bits, histogram, now);
    for (std::size_t row = 0; row < identities.size(); ++row)
        cohort.observe(
            instance,
            {identities[row],
             1,
             first[row],
             first[row],
             first[row] + 1ns}
        );
    check(cohort.arm(start, end));
    const auto before = allocations;
    for (std::size_t row = 0; row < identities.size(); ++row)
    {
        const auto low = *C::before(first[row], start) + 1;
        auto emit = [&](std::uint64_t ordinal)
        {
            const auto due = first[row] +
                             std::chrono::nanoseconds(
                                 (ordinal - 1) * C::periodNanos
                             );
            cohort.observe(
                instance,
                {identities[row], ordinal, first[row], due, due + 1ns}
            );
            return due;
        };
        check(emit(low - 1) < start);
        check(emit(low) >= start);
        check(emit(low + 1) < end);
        check(emit(low + 2) >= end);
    }
    check(allocations == before);
    check(cohort.complete() && cohort.seen() == 4);
    check(cohort.p99UpperBoundNanos(0, true) == 100'000);
}
void ordinalZeroAndMultiplicationOverflow()
{
    Fixture zero;
    zero.arm();
    auto invalid = zero.event({1, 1}, zero.low());
    invalid.ordinal = 0;
    zero.cohort.observe(instance, invalid);
    check(zero.cohort.errors() & C::DueFormula);
    check(zero.cohort.seen() == 0 && zero.histogram.sampleCount == 0);
    Fixture overflow;
    overflow.arm();
    auto huge = overflow.event({1, 1}, overflow.low());
    huge.ordinal = std::numeric_limits<std::uint64_t>::max();
    overflow.cohort.observe(instance, huge);
    check(overflow.cohort.errors() & C::DueFormula);
    check(
        overflow.cohort.seen() == 0 &&
        overflow.histogram.sampleCount == 0
    );
}
void badWindowAndNonemptyHistogram()
{
    Fixture window;
    window.warm();
    check(!window.cohort.arm(window.start, window.end + 1ns));
    check(window.cohort.errors() & C::Arm);
    H initial;
    initial.recordLagNanos(1);
    std::array<std::uint64_t, C::bitmapWords> bits{};
    C badInitial(
        instance,
        {I{1, 1}, I{2, 1}},
        bits,
        initial,
        C::Clock::now()
    );
    check(badInitial.errors() & C::Configuration);
    Fixture atArm;
    atArm.warm();
    atArm.histogram.recordMissingDue();
    check(!atArm.cohort.arm(atArm.start, atArm.end));
    check(atArm.cohort.errors() & C::Arm);
}

} // namespace
int main()
{
    halfOpenMathAndOverflow();
    completeOnlyAfterLateAck();
    duplicateCannotReplaceMissing();
    unknownGenerationFormulaAndLag();
    armFailsClosedWithoutMovingContract();
    histogramTamperingIsNotProof();
    differentOriginsAndNonGridBoundaries();
    ordinalZeroAndMultiplicationOverflow();
    badWindowAndNonemptyHistogram();
}
