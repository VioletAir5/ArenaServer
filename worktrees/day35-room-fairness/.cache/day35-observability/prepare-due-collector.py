from pathlib import Path
import json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/due-cohort-collector'
out.mkdir(parents=True,exist_ok=True)
header=r'''/** @file
 * @brief CACHE-ONLY due-cohort collector candidate; not built or applied.
 */
#pragma once
#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>
#include <type_traits>
#include "lobby/AckLatencyHistogram.h"
#include "lobby/LobbyAuthority.h"

namespace arena::benchmark
{
/** @brief Tracks one fixed normal-room due cohort on the Authority owner.
 *
 * Setup/arm/final inspection and observe() must be serialized on the same
 * owner, or inspected only after its complete physical drain. This value
 * owns no Authority, lock, thread or allocation. The caller's bitmap and
 * histogram, and this collector, outlive every observer callback. Never
 * replace/restart the bound Authority during this benchmark.
 *
 * The production instantiation is <1000,1200>: 60s at 20Hz. Smaller
 * instantiations exist only for arithmetic unit candidates.
 */
template<std::size_t RoomCount=1000,std::size_t OrdinalsPerRoom=1200>
class DueCohortCollector
{
public:
    using Authority=service::lobby::LobbyAuthority;
    using Clock=Authority::Clock;
    using Time=Clock::time_point;
    using Identity=service::lobby::RoomIdentity;
    using Observation=Authority::AutoAckObservation;
    using Histogram=service::lobby::AckLatencyHistogram;
    static_assert(RoomCount>0 && OrdinalsPerRoom>0);
    static_assert(RoomCount<=std::numeric_limits<std::size_t>::max()/OrdinalsPerRoom);
    static constexpr std::uint64_t periodNanos=50'000'000;
    static constexpr std::size_t expected=RoomCount*OrdinalsPerRoom;
    static_assert(expected<=std::numeric_limits<std::uint64_t>::max()-63);
    static constexpr std::size_t bitmapWords=(expected+63)/64;
    static_assert(OrdinalsPerRoom<=
                  std::numeric_limits<std::int64_t>::max()/periodNanos);
    static_assert(std::is_same_v<Clock::duration,std::chrono::nanoseconds>);
    static_assert(std::is_same_v<Clock::duration::rep,std::int64_t>);

    enum Error:std::uint64_t
    {
        Configuration=1, Instance=2, UnknownRoom=4, Generation=8,
        DueFormula=16, InvalidLag=32, DuplicateOrReordered=64,
        CapacityOrArithmetic=128, Warmup=256, Arm=512,
        HistogramInvalid=1024
    };

    /** @brief Seals the exact expected identities and external storage.
     * @param[in] instance Exact live Authority address, never replaced.
     * @param[in] rooms All normal identities; no room may be removed later.
     * @param[in] bitmap Caller-owned words, exactly bitmapWords long.
     * @param[in] histogram Exclusive caller-owned zero histogram.
     * @param[in] warmupStart Original real contract warmup start; never reset.
     * @param[in] excludedHot Optional sole hot identity, excluded explicitly.
     */
    DueCohortCollector(const Authority* instance,
                      std::array<Identity,RoomCount> rooms,
                      std::span<std::uint64_t> bitmap,Histogram& histogram,
                      Time warmupStart,
                      std::optional<Identity> excludedHot=std::nullopt) noexcept
        :instance_(instance),bits_(bitmap),histogram_(histogram),
         warmupStart_(warmupStart),hot_(excludedHot)
    {
        if(!instance_ || bits_.size()!=bitmapWords || !emptyHistogram())
            fail(Configuration);
        std::sort(rooms.begin(),rooms.end());
        for(std::size_t i=0;i<RoomCount;++i)
        {
            rows_[i].identity=rooms[i];
            if(!rooms[i].room || !rooms[i].incarnation ||
               (i && rooms[i]==rooms[i-1]) ||
               (hot_ && rooms[i]==*hot_))
                fail(Configuration);
        }
        if(hot_ && (!hot_->room || !hot_->incarnation))
            fail(Configuration);
        std::fill(bits_.begin(),bits_.end(),0);
    }
    DueCohortCollector(const DueCohortCollector&)=delete;
    DueCohortCollector& operator=(const DueCohortCollector&)=delete;

    /** @brief Counts positive ordinals whose due is strictly before time.
     * No signed subtraction or ceil-add may overflow.
     */
    static std::optional<std::uint64_t> before(Time first,Time time) noexcept
    {
        if(time<=first) return 0;
        const auto delta=distance(time,first);
        if(!delta) return std::nullopt;
        const auto q=*delta/periodNanos;
        return q+(*delta%periodNanos!=0);
    }

    /** @brief Arms once, before real T0 and before the original 10s limit.
     * T1-T0 must equal OrdinalsPerRoom*50ms. No business clock changes.
     * Preparation must finish before T0; a late warmup cannot move T0.
     */
    bool arm(Time start,Time end) noexcept
    {
        const auto now=Clock::now();
        const auto elapsed=distance(start,warmupStart_);
        const auto length=distance(end,start);
        if(armed_ || errors_ || warmRooms_!=RoomCount ||
           now>=start || !elapsed || *elapsed>10'000'000'000ULL ||
           !length || *length!=OrdinalsPerRoom*periodNanos ||
           !emptyHistogram())
        { fail(Arm); return false; }
        for(std::size_t i=0;i<RoomCount;++i)
        {
            auto& row=rows_[i];
            const auto lower=before(row.firstDue,start);
            const auto upper=before(row.firstDue,end);
            if(!lower || !upper || row.firstDue>start ||
               *lower==std::numeric_limits<std::uint64_t>::max() ||
               *upper<*lower || *upper-*lower!=OrdinalsPerRoom)
            { fail(CapacityOrArithmetic); return false; }
            row.low=*lower+1;
            row.high=*upper;
            row.offset=i*OrdinalsPerRoom;
            if(row.lastOrdinal>=row.low)
            { fail(Arm); return false; }
        }
        if(Clock::now()>=start) { fail(Arm); return false; }
        start_=start; end_=end; armed_=true;
        return true;
    }

    /** @brief Accepts one borrowed actual canonical ACK without allocating.
     * Lookup uses at most ceil(log2(RoomCount))+1 comparisons. Everything
     * else is fixed arithmetic, one bitmap update and one histogram update.
     * ACK time after T1 remains eligible when its original due is in range.
     */
    void observe(const Authority* source,const Observation& event) noexcept
    {
        if(source!=instance_) { fail(Instance); return; }
        if(hot_ && event.room==*hot_) return;
        auto* row=find(event.room);
        if(!row) { fail(UnknownRoom); return; }
        const auto dueDelta=distance(event.due,event.firstDue);
        if(!event.ordinal || !dueDelta ||
           event.ordinal-1>std::numeric_limits<std::uint64_t>::max()/periodNanos ||
           (event.ordinal-1)*periodNanos!=*dueDelta)
        { fail(DueFormula); return; }
        const auto lag=distance(event.acknowledged,event.due);
        if(!lag) { fail(InvalidLag); return; }
        if(row->warm && row->firstDue!=event.firstDue)
        { fail(Generation); return; }
        if(row->warm && event.ordinal<=row->lastOrdinal)
        { fail(DuplicateOrReordered); return; }
        if(!row->warm)
        {
            if(armed_) { fail(Warmup); return; }
            row->warm=true; row->firstDue=event.firstDue; ++warmRooms_;
        }
        row->lastOrdinal=event.ordinal;
        if(!armed_ || event.due<start_ || event.due>=end_) return;
        if(event.ordinal<row->low || event.ordinal>row->high)
        { fail(CapacityOrArithmetic); return; }
        const auto index=row->offset+event.ordinal-row->low;
        if(index>=expected || index/64>=bits_.size())
        { fail(CapacityOrArithmetic); return; }
        const auto mask=std::uint64_t{1}<<(index%64);
        if(bits_[index/64]&mask) { fail(DuplicateOrReordered); return; }
        bits_[index/64]|=mask; ++seen_;
        histogram_.recordLagNanos(*lag);
        if(histogram_.overflow || histogram_.saturationMask ||
           histogram_.missingDue || histogram_.invalidLag)
            fail(HistogramInvalid);
    }

    std::uint64_t errors() const noexcept { return errors_; }
    std::size_t warmRooms() const noexcept { return warmRooms_; }
    std::size_t seen() const noexcept { return seen_; }
    std::size_t missing() const noexcept { return expected-seen_; }
    bool complete() const noexcept
    { return armed_ && !errors_ && seen_==expected; }

    /** @brief Produces only a conservative P99 bound after physical drain.
     * The caller supplies final production observation-failure count and
     * verifies Authority stopped/callbacks drained; aggregate Stats may be
     * old inside a callback. No partial histogram may produce a percentile.
     */
    std::optional<std::uint64_t> p99UpperBoundNanos(
        std::uint64_t observerFailures,bool authorityStoppedAndDrained
    ) const noexcept
    {
        if(!authorityStoppedAndDrained || observerFailures || !complete() ||
           histogram_.sampleCount!=expected ||
           histogram_.totalAckCount!=expected) return std::nullopt;
        for(std::size_t word=0;word<bits_.size();++word)
        {
            const auto remaining=expected-word*64;
            const auto valid=remaining>=64?~std::uint64_t{0}:
                (std::uint64_t{1}<<remaining)-1;
            if(bits_[word]!=valid) return std::nullopt;
        }
        return histogram_.p99UpperBoundNanos();
    }

private:
    struct Row
    {
        Identity identity{};
        Time firstDue{};
        std::uint64_t lastOrdinal{0},low{0},high{0};
        std::size_t offset{0};
        bool warm{false};
    };
    static std::optional<std::uint64_t> distance(Time later,Time earlier) noexcept
    {
        if(later<earlier) return std::nullopt;
        const auto delta=static_cast<std::uint64_t>(later.time_since_epoch().count())-
                         static_cast<std::uint64_t>(earlier.time_since_epoch().count());
        if(delta>static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()))
            return std::nullopt;
        return delta;
    }
    Row* find(Identity id) noexcept
    {
        auto found=std::lower_bound(rows_.begin(),rows_.end(),id,
            [](const Row& row,Identity value){return row.identity<value;});
        return found!=rows_.end() && found->identity==id?&*found:nullptr;
    }
    bool emptyHistogram() const noexcept
    {
        return !histogram_.totalAckCount && !histogram_.sampleCount &&
            !histogram_.over10ms && !histogram_.overflow &&
            !histogram_.totalLagNanos && !histogram_.missingDue &&
            !histogram_.invalidLag && !histogram_.saturationMask &&
            std::all_of(histogram_.buckets.begin(),histogram_.buckets.end(),
                        [](auto value){return value==0;});
    }
    void fail(Error error) noexcept { errors_|=error; }

    const Authority* instance_;
    std::array<Row,RoomCount> rows_{};
    std::span<std::uint64_t> bits_;
    Histogram& histogram_;
    Time warmupStart_,start_{},end_{};
    std::optional<Identity> hot_;
    std::size_t warmRooms_{0},seen_{0};
    std::uint64_t errors_{0};
    bool armed_{false};
};
using NormalDueCohort=DueCohortCollector<1000,1200>;
} // namespace arena::benchmark
'''
test=r'''/** @file
 * @brief CACHE-ONLY standalone candidate; no build or execution performed.
 * This file owns its allocation counter: do not link into a product/GTest ELF.
 */
#include "DueCohortCollector.candidate.h"
#include <cassert>
#include <cstdlib>
#include <new>
using namespace std::chrono_literals;
namespace
{
std::size_t allocations=0;
}
void* operator new(std::size_t n)
{
    ++allocations;
    if(void* p=std::malloc(n?n:1)) return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n) { return ::operator new(n); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p,std::size_t) noexcept { std::free(p); }
void operator delete[](void* p,std::size_t) noexcept { std::free(p); }
void* operator new(std::size_t n,std::align_val_t alignment)
{
    ++allocations; void* p=nullptr;
    if(posix_memalign(&p,static_cast<std::size_t>(alignment),n?n:1)==0) return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n,std::align_val_t a) { return ::operator new(n,a); }
void operator delete(void* p,std::align_val_t) noexcept { std::free(p); }
void operator delete[](void* p,std::align_val_t) noexcept { std::free(p); }
void operator delete(void* p,std::size_t,std::align_val_t) noexcept { std::free(p); }
void operator delete[](void* p,std::size_t,std::align_val_t) noexcept { std::free(p); }

namespace
{
using C=arena::benchmark::DueCohortCollector<2,2>;
using Time=C::Time;
using I=C::Identity;
using O=C::Observation;
using H=C::Histogram;
const auto* instance=reinterpret_cast<const C::Authority*>(std::uintptr_t{1});
struct Fixture
{
    H histogram{};
    std::array<std::uint64_t,C::bitmapWords> bits{};
    Time now=C::Clock::now(),first=now-1s,start=now+1s,end=start+100ms;
    C cohort{instance,{I{2,1},I{1,1}},bits,histogram,now,I{99,1}};
    O event(I id,std::uint64_t ordinal,std::chrono::nanoseconds lag=1ns)
    {
        auto due=first+std::chrono::nanoseconds((ordinal-1)*C::periodNanos);
        return {id,ordinal,first,due,due+lag};
    }
    void warm()
    {
        cohort.observe(instance,event({1,1},1));
        cohort.observe(instance,event({2,1},1));
        assert(cohort.warmRooms()==2);
    }
    std::uint64_t low() const { return *C::before(first,start)+1; }
    void arm() { warm(); assert(cohort.arm(start,end)); }
    void fill()
    {
        for(auto room:{I{1,1},I{2,1}})
            for(auto ordinal:{low(),low()+1})
                cohort.observe(instance,event(room,ordinal));
    }
};
void halfOpenMathAndOverflow()
{
    const Time zero{};
    assert(C::before(zero,zero)==0);
    assert(C::before(zero,zero+50ms)==1);
    assert(C::before(zero,zero+50ms+1ns)==2);
    assert(*C::before(zero,zero+200ms)-*C::before(zero,zero+100ms)==2);
    assert(!C::before(Time{std::chrono::nanoseconds::min()},
                      Time{std::chrono::nanoseconds::max()}));
    static_assert(arena::benchmark::NormalDueCohort::expected==1'200'000);
    static_assert(arena::benchmark::NormalDueCohort::bitmapWords*8==150'000);
    static_assert(sizeof(H)==992);
}
void completeOnlyAfterLateAck()
{
    Fixture f; f.arm();
    const auto before=allocations;
    f.cohort.observe(instance,f.event({1,1},f.low()));
    f.cohort.observe(instance,f.event({1,1},f.low()+1,200ms));
    f.cohort.observe(instance,f.event({2,1},f.low()));
    assert(f.cohort.missing()==1);
    assert(!f.cohort.p99UpperBoundNanos(0,true));
    f.cohort.observe(instance,f.event({2,1},f.low()+1));
    f.cohort.observe(instance,f.event({1,1},f.low()+2)); // Due==T1 excluded.
    f.cohort.observe(instance,f.event({99,1},1)); // Explicit hot excluded.
    assert(allocations==before);
    assert(f.cohort.complete() && f.histogram.sampleCount==4);
    assert(f.histogram.over10ms==1);
    assert(!f.cohort.p99UpperBoundNanos(1,true));
    assert(!f.cohort.p99UpperBoundNanos(0,false));
    assert(f.cohort.p99UpperBoundNanos(0,true)==320'000'000);
}
void duplicateCannotReplaceMissing()
{
    Fixture f; f.arm(); auto e=f.event({1,1},f.low());
    f.cohort.observe(instance,e); f.cohort.observe(instance,e);
    assert(f.cohort.seen()==1 && f.cohort.missing()==3);
    assert(f.cohort.errors()&C::DuplicateOrReordered);
    assert(!f.cohort.p99UpperBoundNanos(0,true));
}
void unknownGenerationFormulaAndLag()
{
    Fixture unknown; unknown.arm();
    unknown.cohort.observe(instance,unknown.event({5,1},unknown.low()));
    assert(unknown.cohort.errors()&C::UnknownRoom);
    Fixture generation; generation.arm();
    auto changed=generation.event({1,1},generation.low());
    changed.firstDue+=50ms; changed.due+=50ms; changed.acknowledged+=50ms;
    generation.cohort.observe(instance,changed);
    assert(generation.cohort.errors()&C::Generation);
    Fixture formula; formula.arm();
    auto bad=formula.event({1,1},formula.low()); bad.due+=1ns; bad.acknowledged+=1ns;
    formula.cohort.observe(instance,bad);
    assert(formula.cohort.errors()&C::DueFormula);
    Fixture lag; lag.arm();
    auto negative=lag.event({1,1},lag.low()); negative.acknowledged=negative.due-1ns;
    lag.cohort.observe(instance,negative);
    assert(lag.cohort.errors()&C::InvalidLag);
    Fixture overflow; overflow.arm();
    overflow.cohort.observe(instance,overflow.event({1,1},overflow.low(),
        std::chrono::nanoseconds(H::finiteMaxNanos+1)));
    assert(overflow.cohort.seen()==1);
    assert(overflow.histogram.overflow==1 &&
           (overflow.cohort.errors()&C::HistogramInvalid));
}
void armFailsClosedWithoutMovingContract()
{
    Fixture missing; missing.cohort.observe(instance,missing.event({1,1},1));
    assert(!missing.cohort.arm(missing.start,missing.end));
    Fixture late; late.warm(); assert(!late.cohort.arm(late.now-1ms,late.now+99ms));
    Fixture extend; extend.warm();
    assert(!extend.cohort.arm(extend.now+11s,extend.now+11s+100ms));
    H histogram; std::array<std::uint64_t,0> noBits{};
    C capacity(instance,{I{1,1},I{2,1}},noBits,histogram,C::Clock::now());
    assert(capacity.errors()&C::Configuration);
    Fixture wrongInstance; wrongInstance.arm();
    wrongInstance.cohort.observe(nullptr,wrongInstance.event({1,1},wrongInstance.low()));
    assert(wrongInstance.cohort.errors()&C::Instance);
}
void histogramTamperingIsNotProof()
{
    Fixture f; f.arm(); f.fill(); f.bits[0]&=~std::uint64_t{1};
    assert(!f.cohort.p99UpperBoundNanos(0,true));
    Fixture g; g.arm(); g.fill(); ++g.histogram.sampleCount;
    assert(!g.cohort.p99UpperBoundNanos(0,true));
    Fixture h; h.arm(); h.fill(); h.histogram.saturationMask=H::TotalLag;
    assert(!h.cohort.p99UpperBoundNanos(0,true));
}
}
int main()
{
    halfOpenMathAndOverflow();
    completeOnlyAfterLateAck();
    duplicateCannotReplaceMissing();
    unknownGenerationFormulaAndLag();
    armFailsClosedWithoutMovingContract();
    histogramTamperingIsNotProof();
}
'''
for name,text in [('DueCohortCollector.candidate.h',header),
                  ('DueCohortCollectorTest.candidate.cpp',test)]:
    assumed=root/('tests/lobby/'+name)
    proc=subprocess.run(['/usr/bin/clang-format-14','--style=file:'+'/home/wzt/ArenaServer/.clang-format',
                         '--assume-filename='+str(assumed)],input=text,text=True,
                        capture_output=True,check=True)
    (out/name).write_text(proc.stdout)
sources=['services/lobby/include/lobby/LobbyAuthority.h',
'services/lobby/src/LobbyAuthority.cpp','tests/lobby/LobbyAuthorityTest.cpp',
'services/lobby/include/lobby/AckLatencyHistogram.h']
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
plan={
'status':'CACHE ONLY / UNCOMPILED / UNRUN / no product edits',
'actual_source_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
'actual_source_status':subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).splitlines(),
'actual_source_sha256':{p:sha(root/p) for p in sources},
'candidates':{p.name:sha(p) for p in out.iterdir() if p.suffix in ['.h','.cpp']},
'namespace':{'collector':'arena::benchmark','authority_histogram':'service::lobby',
'clock':'arena::runtime::OwnerClock = std::chrono::steady_clock'},
'api':['construct exact1000 normal identities + optional sole excludedHot; caller span<uint64_t> and exclusive zero AckLatencyHistogram; bind one actual Authority instance and original real warmupStart',
'observe(instance, borrowed AutoAckObservation) owner-only noexcept no allocation/I/O/wait/lock',
'arm(real T0,T1) once after all1000 real warmupACKs; T0<=original warmupStart+10s; preparation complete before T0; exact 60s window; never move T0 because warmup was late',
'p99UpperBoundNanos(final Stats.autoAckObservationFailures, authorityStoppedAndDrained) only after exact target bit completeness and exclusive histogram consistency'],
'parameters':{'normal_rooms':1000,'excluded_hot_max':1,'period_ns':50000000,'window_ns':60000000000,'ordinals_per_room':1200,'expected':1200000,'bitmap_words':18750,'bitmap_bytes':150000,'warmup_ns_max':10000000000},
'memory_formula':{'bitmap':'ceil(R*K/64)*8 =150000B','rows':'R*sizeof(Row); expected LP64 Row72B =>72000B, verify sizeof after authorized compile','histogram':'sizeof(actual AckLatencyHistogram)=992B expected; candidate static_assert only, not newly verified here','collector_fixed':'bitmap external + array rows + external histogram + O(1) references/scalars; no event vector/map per ACK','total':'150000 +1000*sizeof(Row)+992+O(1), not process RSS and not proof of Worker/WAL/replay memory bounds'},
'callback_cost':'binary search <=11 comparisons for1000 fixed sorted rows; checked constant arithmetic; one bit and one actual fixed histogram record. No allocation, insertion, I/O, wait, or mutex. Caller must serialize all access, including arm/read, on owner or after final drain.',
'cohort_rules':['due in [T0,T1), before(t)=0 if t<=firstDue else delta/P+(delta%P!=0); low=before(T0)+1, high=before(T1)',
'bind warmed (live Authority instance,RoomIdentity,firstDue), verify due formula for every nonhot observation; unknown identity/generation change or duplicated/reordered ordinal is sticky failure',
'T1-late ACK kept according to ORIGINAL due; continue unmodified production scheduler and hot load policy until all target bits ACK or ORIGINAL unchanged completion deadline fails',
'one bad or duplicate event never replaces missing ordinals; missing is expected-seen, bitmap independently verified at finalization; no room removal/short window/retire/replay deletion',
'final fail on collector error, missing bit, sampleCount != expected, observerFailure !=0, histogram overflow/invalid/missing/saturation or inconsistent totals; output conservative bucket upper-bound P99 only'],
'lifetime':['collector/bitmap/histogram allocated before callback setup and outlive Authority stopped+all owner callbacks drained; callback does not capture owning Authority shared_ptr',
'capture only pointer/reference to externally retained collector; final read after owner physical drain; no cross-thread unsynchronized collector polls',
'bind actual Authority pointer before first io pump; replacement/restart prohibited externally, pointer comparison does not prove lifetime across address reuse'],
'candidate_test_cases':['half-open math + full-range overflow + static expected bitmap/histogram sizes, no1.2M-event simulation',
'2room x2target complete with due==T0 included/due==T1 excluded and lateACK afterT1 included; one missing denies percentile',
'duplicate plus missing, unknown room, origin change, invalid formula/negative lag/finite histogram overflow',
'original10s deadline/T0 past/incomplete warmup/capacity/wrong instance rejection',
'bitmap and histogram tampering/observer failure/not-drained deny percentile',
'isolated standalone replaceable new/new[]/aligned-new counters compare before/after four real observe calls; uncompiled/unrun. Not linked to existing GTest or product and not a malloc/syscall profiler'],
'no_execution':True,'formal_acceptance':'100k offered msg/s hot +1000normal /original10s warmup +60s due cohort /P99<=10ms NOT RUN or PROVEN',
'gaps':['candidate not compiled/tested; no no-allocation claim proven yet','source four-file WIP SHA must be repinned after Root normal commit and full regression','constructor/std::sort assumed nonallocating std implementation; measured no-new section covers observe only; C/C++ transitive allocation static review + future dedicated test needed','this collector proves cohort accounting only, not SLO, queue bounds, replay retention, RSS, source mapping, or process stop behavior'],
}
(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'out':str(out),'files':plan['candidates'],'sourceSha':plan['actual_source_sha256'],'no_execution':True},indent=2))
