from pathlib import Path
import hashlib,json,subprocess,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
base=root/'.cache/day35-observability/due-cohort-collector'
test=base/'DueCohortCollectorTest.candidate.cpp'
text=test.read_text()
extra=r'''
void differentOriginsAndNonGridBoundaries()
{
    H histogram;
    std::array<std::uint64_t,C::bitmapWords> bits{};
    const auto now=C::Clock::now();
    const auto start=now+1s+7ms,end=start+100ms;
    const std::array<I,2> identities{I{1,1},I{2,1}};
    const std::array<Time,2> first{now-1s+13ms,now-1s+37ms};
    C cohort(instance,identities,bits,histogram,now);
    for(std::size_t row=0;row<identities.size();++row)
        cohort.observe(instance,{identities[row],1,first[row],first[row],first[row]+1ns});
    check(cohort.arm(start,end));
    const auto before=allocations;
    for(std::size_t row=0;row<identities.size();++row)
    {
        const auto low=*C::before(first[row],start)+1;
        auto emit=[&](std::uint64_t ordinal)
        {
            const auto due=first[row]+std::chrono::nanoseconds(
                (ordinal-1)*C::periodNanos);
            cohort.observe(instance,{identities[row],ordinal,first[row],due,due+1ns});
            return due;
        };
        check(emit(low-1)<start);
        check(emit(low)>=start);
        check(emit(low+1)<end);
        check(emit(low+2)>=end);
    }
    check(allocations==before);
    check(cohort.complete() && cohort.seen()==4);
    check(cohort.p99UpperBoundNanos(0,true)==100'000);
}
void ordinalZeroAndMultiplicationOverflow()
{
    Fixture zero;
    zero.arm();
    auto invalid=zero.event({1,1},zero.low());
    invalid.ordinal=0;
    zero.cohort.observe(instance,invalid);
    check(zero.cohort.errors()&C::DueFormula);
    check(zero.cohort.seen()==0 && zero.histogram.sampleCount==0);
    Fixture overflow;
    overflow.arm();
    auto huge=overflow.event({1,1},overflow.low());
    huge.ordinal=std::numeric_limits<std::uint64_t>::max();
    overflow.cohort.observe(instance,huge);
    check(overflow.cohort.errors()&C::DueFormula);
    check(overflow.cohort.seen()==0 && overflow.histogram.sampleCount==0);
}
void badWindowAndNonemptyHistogram()
{
    Fixture window;
    window.warm();
    check(!window.cohort.arm(window.start,window.end+1ns));
    check(window.cohort.errors()&C::Arm);
    H initial;
    initial.recordLagNanos(1);
    std::array<std::uint64_t,C::bitmapWords> bits{};
    C badInitial(instance,{I{1,1},I{2,1}},bits,initial,C::Clock::now());
    check(badInitial.errors()&C::Configuration);
    Fixture atArm;
    atArm.warm();
    atArm.histogram.recordMissingDue();
    check(!atArm.cohort.arm(atArm.start,atArm.end));
    check(atArm.cohort.errors()&C::Arm);
}
'''
assert 'void differentOriginsAndNonGridBoundaries()' not in text
anchor='} // namespace\nint main()'
assert text.count(anchor)==1
text=text.replace(anchor,extra+'\n'+anchor)
old='    histogramTamperingIsNotProof();\n}'
new='    histogramTamperingIsNotProof();\n    differentOriginsAndNonGridBoundaries();\n    ordinalZeroAndMultiplicationOverflow();\n    badWindowAndNonemptyHistogram();\n}'
assert text.count(old)==1
text=text.replace(old,new)
proc=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
    '--assume-filename='+str(root/'tests/lobby'/test.name)],input=text,text=True,capture_output=True,check=True)
test.write_text(proc.stdout)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
plan=json.loads((base/'plan.json').read_text())
plan['candidates']={name:sha(base/name) for name in ['DueCohortCollector.candidate.h','DueCohortCollectorTest.candidate.cpp']}
plan['api'][2]='MODEL arm(real T0,T1) accepts T0<=original warmupStart+10s for small arithmetic tests; FORMAL RUNNER MUST use T0==original warmupStart+10s exactly, T1==T0+60s. It cannot shorten/extend/reanchor warmup; preparation must finish beforeT0.'
plan['runner_requirements'][1]='FORMAL: capture original real warmupStart once, FIX T0=warmupStart+10s and T1=T0+60s before warmup. Every1000 expected normal identities must have actual warm ACK and collector arm must finish beforeT0. No earlierT0 after quick warmup; no laterT0 after slow warmup.'
plan['runner_requirements'][3]='FORMAL: complete() is accounting only. It can become true up to50ms beforeT1 after the last scheduled due. Continue actual100k offered msg/s hot workload and automatic normal scheduler through REAL T1 even if complete()==true. AfterT1 retain late targetACKs while original workload/drain/deadline policy remains in force; no stop-on-early-complete shortcut.'
plan['runner_requirements'].extend([
'Authority owner strand is private: arm from an onAutoAck warmup callback after all1000 warmed, or while the single IO driver is confirmed fully paused; never call arm/read concurrently from a main/driver thread. Final reads require actual owner callback drain.',
'Collector P99 never replaces independent runtime acceptance. Require original real elapsed/absolute deadlines, hot pacing and offered total, exact1000 expected identities/all due, Authority.failed==false and unchanged business/error contracts.',
'Do not pass a literal true as drain evidence. First assert actual Authority/Co/Worker/Archiver stopped state, all physical loans/callbacks/WAL pending counts zero, all3WAL closed, Store closed and all original FD/PID/resource guards. Only then supply true and the final actual observationFailure counter.',
])
plan['formal_run_gates']={
'T0_exact':'T0 = original real warmupStart + exactly10s; value fixed before warmup, no short warmup or extension',
'T1_exact':'T1 = T0 + exactly60s; all source/domain/scheduler/ACK clocks unchanged',
'hot_duration':'Actual100k offered msg/s must persist throughout the whole real[T0,T1), regardless of bitmap completion; full elapsed duration and pacing/counts independently checked',
'early_complete':'The final target due may occur beforeT1 by<50ms. complete() does not authorize stopping input, scheduler, or ending the measured60s early.',
'late_ACK':'ACK afterT1 still selected by its original due. No dropping tails or deleting denominator. Continue original runtime/drain policy until all expected targets close or original absolute deadlineFAIL.',
'independent_runtime':'Assert Authority.failed false, actual component failures/loan counts/stopped/3WALclosed/Storeclosed/FD/PID guards and original deadlines separately; collector success cannot attest them.',
'percentile':'Only fullbitset + exactsamplecount + observerFailures0 + collectorerrors0 + nohistoverflow/saturation/invalid/missing gives conservative P99 upper bound; <=10ms and all other original hard gates still required.',
}
plan['candidate_test_cases']=[s.replace('four real observe calls','four target observe() calls with synthetic events') for s in plan['candidate_test_cases']]
plan['candidate_test_cases'].extend([
'distinct per-room firstDue phases13ms/37ms with non-grid T0 phase7ms, prewindow and postwindow ACKs excluded, exact2ordinals per room retained',
'ordinal0 and UINT64_MAX ordinal multiplication overflow fail before count/bitmap/histogram updates',
'window length100ms+1ns denied; nonzero histogram denied both at construction and atarm',
])
functions=re.findall(r'^void ([A-Za-z0-9_]+)\(\)\n\{',test.read_text(),re.M)
assert len(functions)==9,functions
plan['standalone_math_functions']=functions
plan['standalone_scope']='Nine unrun standalone math/no-new functions; synthetic future events and fake instance pointer only. No actual Authority bridge,1000room workload, P99,SLO,1.2M-event simulation, compile or execution.'
sources=plan['actual_source_sha256']
actual={p:sha(root/p) for p in sources}
assert sources==actual
plan['last_static_freeze']={'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
'owned_api_SHA_match':True,'no_compile_no_execution':True}
(base/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'path':str(base),'sha256':{p.name:sha(p) for p in [base/'DueCohortCollector.candidate.h',test,base/'plan.json']},
'math_functions':functions,'owned_API_matches':True,'head':plan['last_static_freeze']['head'],
'no_compile_no_test_no_native':True},indent=2))
