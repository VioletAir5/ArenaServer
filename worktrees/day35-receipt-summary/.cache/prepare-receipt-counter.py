from pathlib import Path
import hashlib,json,difflib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');c=root/'.cache/day35-observability/receipt-visit-causal';c.mkdir(parents=True,exist_ok=True)
sha=lambda b:hashlib.sha256(b).hexdigest()
co=root/'services/lobby/src/RoomCoordinator.cpp';test=root/'tests/lobby/RoomCoordinatorTest.cpp';base_co=co.read_text();base_test=test.read_text()
expected={'services/lobby/src/RoomCoordinator.cpp':'11ffe40d92f1b73d1e134c2f89865aad3b7dfb98552b0acb19aebcceab371d58','tests/lobby/RoomCoordinatorTest.cpp':'dc3a68861d8f8523a0021cda422a0690950f96a1e8b49910d56fab9ffc2a8c20'}
assert all(sha((root/p).read_bytes())==v for p,v in expected.items())
exports='''extern "C" {
std::atomic<std::uint64_t> day35_receipt_probe_room{0};
std::atomic<std::uint64_t> day35_receipt_probe_incarnation{0};
std::atomic<std::uint64_t> day35_receipt_probe_visits{0};
std::atomic<std::uint64_t> day35_receipt_probe_reuses{0};
}
static_assert(std::atomic<std::uint64_t>::is_always_lock_free);

'''
assert base_co.count('namespace service::lobby\n')==1
enabled=base_co.replace('namespace service::lobby\n',exports+'namespace service::lobby\n',1)
old='''            if (reusable)
                memo = *cached;
            else
'''
new='''            if (reusable)
            {
                if (id.room == day35_receipt_probe_room.load(std::memory_order_relaxed) &&
                    id.incarnation == day35_receipt_probe_incarnation.load(std::memory_order_relaxed))
                    day35_receipt_probe_reuses.fetch_add(1, std::memory_order_relaxed);
                memo = *cached;
            }
            else
'''
assert enabled.count(old)==1;enabled=enabled.replace(old,new,1)
old='''                for (const auto& [key, receipt] : route->receipts)
                {
                    (void)key;
'''
new='''                for (const auto& [key, receipt] : route->receipts)
                {
                    if (id.room == day35_receipt_probe_room.load(std::memory_order_relaxed) &&
                        id.incarnation == day35_receipt_probe_incarnation.load(std::memory_order_relaxed))
                        day35_receipt_probe_visits.fetch_add(1, std::memory_order_relaxed);
                    (void)key;
'''
assert enabled.count(old)==1;enabled=enabled.replace(old,new,1)
declarations='''extern "C" {
extern std::atomic<std::uint64_t> day35_receipt_probe_room;
extern std::atomic<std::uint64_t> day35_receipt_probe_incarnation;
extern std::atomic<std::uint64_t> day35_receipt_probe_visits;
extern std::atomic<std::uint64_t> day35_receipt_probe_reuses;
}

'''
assert base_test.count('namespace\n{\n')==1
instrumented_test=base_test.replace('namespace\n{\n',declarations+'namespace\n{\n',1)
case='UnrelatedWalKeepsReceiptIdentityAndWeakMemoDoesNotRetainIt'
start=instrumented_test.index(case);stop=instrumented_test.index('\nTEST(',start);prefix=instrumented_test[:start];suffix=instrumented_test[stop:];body=instrumented_test[start:stop]
needle='''    const auto revision = s.authority->snapshot()->revision;
    for (unsigned i = 0; i != 3; ++i)
'''
replacement='''    day35_receipt_probe_room.store(id.room, std::memory_order_relaxed);
    day35_receipt_probe_incarnation.store(id.incarnation, std::memory_order_relaxed);
    s.coordinator->wake();
    s.until([] { return false; }, 5ms);
    day35_receipt_probe_visits.store(0, std::memory_order_relaxed);
    day35_receipt_probe_reuses.store(0, std::memory_order_relaxed);
    const auto revision = s.authority->snapshot()->revision;
    for (unsigned i = 0; i != 3; ++i)
'''
assert body.count(needle)==1;body=body.replace(needle,replacement,1)
needle='''    const auto current = s.authority->snapshot()
                             ->directory->weakRecord(id);
'''
replacement='''    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    const auto probeVisits = day35_receipt_probe_visits.load(std::memory_order_relaxed);
    const auto probeReuses = day35_receipt_probe_reuses.load(std::memory_order_relaxed);
    RecordProperty("day35_receipt_probe_room", std::to_string(id.room));
    RecordProperty("day35_receipt_probe_incarnation", std::to_string(id.incarnation));
    RecordProperty("day35_receipt_probe_visits", std::to_string(probeVisits));
    RecordProperty("day35_receipt_probe_reuses", std::to_string(probeReuses));
    EXPECT_GT(probeReuses, 0u);
    EXPECT_EQ(probeVisits, 0u);
    const auto current = s.authority->snapshot()
                             ->directory->weakRecord(id);
'''
assert body.count(needle)==1;body=body.replace(needle,replacement,1);instrumented_test=prefix+body+suffix
# Formatting is tooling only. No compiler, test, or native workload is run.
def format_cpp(text,actual):return subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(actual)],input=text,text=True,capture_output=True,check=True).stdout
enabled=format_cpp(enabled,co);instrumented_test=format_cpp(instrumented_test,test)
needle='const bool reusable = cached &&';assert enabled.count(needle)==1
reference=enabled.replace(needle,'const bool reusable = false && cached &&',1)
assert reference.replace('const bool reusable = false && cached &&',needle,1)==enabled
for name,text in [('RoomCoordinator.enabled.cpp',enabled),('RoomCoordinator.reference.cpp',reference),('RoomCoordinatorTest.observed.cpp',instrumented_test)]: (c/name).write_text(text)
for name,old,new in [('co-instrumentation.diff',base_co,enabled),('test-instrumentation.diff',base_test,instrumented_test),('reference-only.diff',enabled,reference)]: (c/name).write_text(''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='before',tofile='after')))
plan={'status':'CACHE_CANDIDATES_PREPARED_NOT_BUILT_NOT_RUN','root':str(root),'source_guards':expected,'same_source_manifest':str(root/'.cache/receipt-summary-integrated/source-manifest.json'),'parent_evidence':str(root/'.cache/receipt-summary-integrated/normal98-20261105-220843/evidence.json'),'required_parent_state':'RECEIPT98_GREEN','case':'RoomCoordinator.'+case,'counters':{'target':'actual case RoomIdentity room/incarnation, no hardcoded id','hot':'four fixed lock-free uint64 atomics; relaxed loads/fetch_add only; no allocation/log/lock','visits':'each entry of existing actual receipt traversal, before applied filter','reuses':'only selected room in reusable branch'},'interval':'explicit Co wake + real5ms initial pump, reset; three original actual no-op WAL commits; explicit Co wake + real10ms pump; cold read before original expiry/close assertions','reference_difference':'only const bool reusable = false && cached &&; same observed Test object/other libs/actual headers','expected':{'reference':'test exit1, exactly2 new assertion failures; reuses0, visits>0; all original fixture/function/weak-expiry/close assertions pass','enabled':'exit0, reuses>0, visits0; all original assertions pass'},'compile':'derive actual parent verbose g++15 -c commands, fresh3 cache objects, same normal Debug+UBSan flags; preserve relative test privateheader via -iquote originaltests/lobby and Co via -I originalsrc','link':'two cache ELFs, replace only actual CoTest.o and libarena_lobby_room_coordinator.a operands with fresh observed Test.o and variant Co.o, maps must exclude formal Co archive extraction','inheritance':'only after original98 actual compile/source/input/archive/ELF/DSO closure is terminal GREEN and byte-stable; no formal object/archive replacement','scope':'causal receipt traversal proof only; not throughput/P99/formal SLO; no new product/test hook','optional_mixed_expiry':'not included; current minimal proof does not add extra instrumentation or new fixture'}
plan['candidates']={p.name:sha(p.read_bytes()) for p in c.iterdir() if p.suffix in ['.cpp','.diff']}
(c/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({'cache':str(c),'plan_sha':sha((c/'plan.json').read_bytes()),'candidates':plan['candidates']},indent=2))