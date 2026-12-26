from pathlib import Path
import subprocess,hashlib,json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-running-index'
source=r'''/** @file
 * @brief Isolated CACHE-ONLY allocation-failure candidate, unbuilt and unrun.
 * The replacement allocator is excluded from all product and GTest binaries.
 */
#include "RoomJobIndex.h"
#include <chrono>
#include <cstdlib>
#include <map>
#include <new>
#include <optional>
namespace
{
thread_local std::ptrdiff_t failAfter=-1;
thread_local std::size_t attempts=0;
void check(bool condition) noexcept { if(!condition) std::abort(); }
struct FailScope
{
    explicit FailScope(std::ptrdiff_t count) { failAfter=count; attempts=0; }
    ~FailScope() { failAfter=-1; }
};
}
void* operator new(std::size_t bytes)
{
    if(failAfter>=0)
    {
        ++attempts;
        if(failAfter--==0)
        {
            failAfter=-1;
            throw std::bad_alloc();
        }
    }
    if(void* memory=std::malloc(bytes?bytes:1)) return memory;
    throw std::bad_alloc();
}
void* operator new[](std::size_t n) { return ::operator new(n); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete(void* p,std::size_t) noexcept { std::free(p); }
void operator delete[](void* p,std::size_t) noexcept { std::free(p); }

namespace
{
using Index=service::lobby::detail::RoomJobIndex;
using Key=Index::Key;
using Lane=Index::Lane;
using Room=service::lobby::RoomIdentity;
void failureRollsBackBothIndexes(Lane lane,std::ptrdiff_t allocation)
{
    Index jobs;
    const Room room{7,1};
    const Key previous{room,std::string(64,'a'),1,Lane::Data};
    check(jobs.insert(1,previous));
    Key candidate{room,std::string(64,'b'),2,lane};
    const Key expected=candidate;
    bool failed=false;
    {
        FailScope scope(allocation);
        try { check(jobs.insert(2,std::move(candidate))); }
        catch(const std::bad_alloc&) { failed=true; }
    }
    check(failed && attempts==static_cast<std::size_t>(allocation+1));
    check(jobs.size()==1 && jobs.find(1) && !jobs.find(2));
    check(jobs.contains(previous) && !jobs.contains(expected));
    check(jobs.size(Lane::Data)==1 && jobs.size(Lane::Control)==0);
    check(jobs.insert(2,expected));
    std::optional<Key> returned;
    {
        FailScope scope(0);
        returned=jobs.release(1,room);
    }
    check(attempts==0 && returned && *returned==previous);
    check(jobs.contains(expected) && !jobs.contains(previous));
    check(jobs.release(2,room).has_value());
    check(jobs.empty() && jobs.size(Lane::Data)==0 && jobs.size(Lane::Control)==0);
}
void retryAllocationCannotReclaimAReleasedLoan()
{
    Index jobs;
    const Room room{8,2};
    Key key{room,std::string(64,'x'),4,Lane::Data};
    check(jobs.insert(1,std::move(key)));
    std::optional<Key> completed;
    {
        FailScope scope(0);
        completed=jobs.release(1,room);
    }
    check(attempts==0 && completed && jobs.empty());
    std::map<Key,std::chrono::steady_clock::time_point> retry;
    bool failed=false;
    {
        FailScope scope(0);
        try { retry.insert_or_assign(std::move(*completed),std::chrono::steady_clock::now()); }
        catch(const std::bad_alloc&) { failed=true; }
    }
    check(failed && attempts==1 && jobs.empty() && retry.empty());
    check(jobs.size(Lane::Data)==0 && jobs.size(Lane::Control)==0);
}
}
int main()
{
    for(auto lane:{Lane::Data,Lane::Control})
        for(std::ptrdiff_t allocation:{0,1})
            failureRollsBackBothIndexes(lane,allocation);
    retryAllocationCannotReclaimAReleasedLoan();
}
'''
p=out/'RoomJobIndexAllocationTest.candidate.cpp'
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
'--assume-filename='+str(root/'tests/lobby'/p.name)],input=source,text=True,capture_output=True,check=True).stdout
p.write_text(formatted)
manifest=json.loads((out/'source-manifest.json').read_text())
expected=manifest['files']
actual={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in expected}
assert expected==actual
plan={'status':'CACHEONLY CANDIDATE / UNCOMPILED / UNRUN; source3files unchanged',
'candidate':str(p),'candidate_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
'actual_sources':actual,'compile_requirement':'Root grants short CPU window; g++15 normalactual flags + private srcinclude + actualnormal public/generated includes; standalone noGTest/productlibs needed; UBSan enabled if usingnormal target flags. Do not edit source or override product.a/object.',
'cases':['Data mapnode first allocation failure rollback','Data pointer-secondary node second allocation failure rollback',
'Control mapnode first allocation failure rollback','Control room-secondary second allocation failure rollback',
'Exacttoken release under allocationfailarmed makes0new attempts; late old generation does not remove new job',
'After realhelper release, standardretrymap insertion fails and physicaltoken/secondary entries remainreturned'],
'expected_proof':'Each first/second failed admission hits exactly1/2 allocatorattempts; existing job survives; failed token/key absent; subsequent same job admit succeeds; release uses0new; both lane sizes end0.',
'boundary':'Isolated allocator TU only. It executes actualprivate RoomJobIndex helper and analogous std::mapretry sequence, not RoomCoordinator::State::done fault injection. Production done catches bad_alloc after actualindex release; source-reviewed but exactCo callbackOOM not dynamicallyinjected here.',
'remaining_out_of_scope':'Existing posteligible/preRPC exception before responsibility transfer mayretain running token; Root expresslyexcluded from index-onlyslice.',
'no_compile_no_native':True}
(out/'allocation-candidate-plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({'candidate':str(p),'sha':plan['candidate_sha256'],'source_frozen':True,'no_build_no_native':True},indent=2))
