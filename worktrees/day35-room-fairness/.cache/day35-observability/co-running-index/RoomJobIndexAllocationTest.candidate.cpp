/** @file
 * @brief Isolated CACHE-ONLY allocation-failure candidate, unbuilt
 * and unrun. The replacement allocator is excluded from all product
 * and GTest binaries.
 */
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <new>
#include <optional>

#include "RoomJobIndex.h"
namespace
{
thread_local std::ptrdiff_t failAfter = -1;
thread_local std::size_t attempts = 0;
void check(bool condition) noexcept
{
    if (!condition)
        std::abort();
}
struct FailScope
{
    explicit FailScope(std::ptrdiff_t count)
    {
        failAfter = count;
        attempts = 0;
    }
    ~FailScope()
    {
        failAfter = -1;
    }
};
} // namespace
void* operator new(std::size_t bytes)
{
    if (failAfter >= 0)
    {
        ++attempts;
        if (failAfter-- == 0)
        {
            failAfter = -1;
            throw std::bad_alloc();
        }
    }
    if (void* memory = std::malloc(bytes ? bytes : 1))
        return memory;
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

namespace
{
using Index = service::lobby::detail::RoomJobIndex;
using Key = Index::Key;
using Lane = Index::Lane;
using Room = service::lobby::RoomIdentity;
void failureRollsBackBothIndexes(Lane lane, std::ptrdiff_t allocation)
{
    Index jobs;
    const Room room{7, 1};
    const Key previous{room, std::string(64, 'a'), 1, Lane::Data};
    check(jobs.insert(1, previous));
    Key candidate{room, std::string(64, 'b'), 2, lane};
    const Key expected = candidate;
    bool failed = false;
    {
        FailScope scope(allocation);
        try
        {
            check(jobs.insert(2, std::move(candidate)));
        }
        catch (const std::bad_alloc&)
        {
            failed = true;
        }
    }
    check(
        failed && attempts == static_cast<std::size_t>(allocation + 1)
    );
    check(jobs.size() == 1 && jobs.find(1) && !jobs.find(2));
    check(jobs.contains(previous) && !jobs.contains(expected));
    check(
        jobs.size(Lane::Data) == 1 && jobs.size(Lane::Control) == 0
    );
    check(jobs.insert(2, expected));
    std::optional<Key> returned;
    {
        FailScope scope(0);
        returned = jobs.release(1, room);
    }
    check(attempts == 0 && returned && *returned == previous);
    check(jobs.contains(expected) && !jobs.contains(previous));
    check(jobs.release(2, room).has_value());
    check(
        jobs.empty() && jobs.size(Lane::Data) == 0 &&
        jobs.size(Lane::Control) == 0
    );
}
void retryAllocationCannotReclaimAReleasedLoan()
{
    Index jobs;
    const Room room{8, 2};
    Key key{room, std::string(64, 'x'), 4, Lane::Data};
    check(jobs.insert(1, std::move(key)));
    std::optional<Key> completed;
    {
        FailScope scope(0);
        completed = jobs.release(1, room);
    }
    check(attempts == 0 && completed && jobs.empty());
    std::map<Key, std::chrono::steady_clock::time_point> retry;
    bool failed = false;
    {
        FailScope scope(0);
        try
        {
            retry.insert_or_assign(
                std::move(*completed),
                std::chrono::steady_clock::now()
            );
        }
        catch (const std::bad_alloc&)
        {
            failed = true;
        }
    }
    check(failed && attempts == 1 && jobs.empty() && retry.empty());
    check(
        jobs.size(Lane::Data) == 0 && jobs.size(Lane::Control) == 0
    );
}
} // namespace
namespace
{
void dataMapAllocationRollback()
{
    failureRollsBackBothIndexes(Lane::Data, 0);
}
void dataIndexAllocationRollback()
{
    failureRollsBackBothIndexes(Lane::Data, 1);
}
void controlMapAllocationRollback()
{
    failureRollsBackBothIndexes(Lane::Control, 0);
}
void controlIndexAllocationRollback()
{
    failureRollsBackBothIndexes(Lane::Control, 1);
}
} // namespace
int main()
{
    dataMapAllocationRollback();
    std::puts("PASS dataMapAllocationRollback");
    dataIndexAllocationRollback();
    std::puts("PASS dataIndexAllocationRollback");
    controlMapAllocationRollback();
    std::puts("PASS controlMapAllocationRollback");
    controlIndexAllocationRollback();
    std::puts("PASS controlIndexAllocationRollback");
    retryAllocationCannotReclaimAReleasedLoan();
    std::puts("PASS retryAllocationCannotReclaimAReleasedLoan");
}
