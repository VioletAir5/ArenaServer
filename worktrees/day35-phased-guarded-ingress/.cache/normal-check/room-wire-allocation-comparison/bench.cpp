#include "room/RoomWire.h"
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <new>

thread_local bool measuring = false;
thread_local std::size_t allocations = 0;
thread_local std::size_t requestedBytes = 0;

void* operator new(std::size_t size)
{
    if (measuring)
    {
        ++allocations;
        requestedBytes += size;
    }
    if (auto* value = std::malloc(size ? size : 1))
        return value;
    throw std::bad_alloc();
}

void operator delete(void* value) noexcept { std::free(value); }
void operator delete(void* value, std::size_t) noexcept { std::free(value); }

int main()
{
    namespace pb = arena::room;
    using service::room::wire::parseMessage;
    constexpr std::size_t loops = 4000;
    for (std::uint64_t members : {2, 4, 16})
    {
        pb::Cutoff source;
        source.set_version(1);
        source.set_now_nanos(50000000);
        source.set_wall_millis(100);
        for (std::uint64_t index = 1; index <= members; ++index)
        {
            pb::Authorization entry;
            entry.mutable_member()->set_player_id(index);
            entry.mutable_member()->set_session_id(index + 10);
            entry.mutable_member()->set_epoch(1);
            *source.add_roster() = entry;
            *source.add_current_authorizations() = entry;
        }
        const auto bytes = source.SerializeAsString();
        pb::Cutoff result;
        if (!parseMessage(bytes, result))
            return 1;
        allocations = 0;
        requestedBytes = 0;
        measuring = true;
        for (std::size_t iteration = 0; iteration < loops; ++iteration)
            if (!parseMessage(bytes, result))
                return 2;
        measuring = false;
        if (result.SerializeAsString() != bytes)
            return 3;
        std::printf("%llu %zu %zu %zu\n", static_cast<unsigned long long>(members), loops,
                    allocations, requestedBytes);
    }
}
