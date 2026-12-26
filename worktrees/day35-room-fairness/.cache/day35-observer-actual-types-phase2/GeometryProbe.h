#pragma once
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <functional>

#include "allocation_probe.h"
namespace day35_geometry
{
struct Api
{
    decltype(&arena_probe_reset) reset{};
    decltype(&arena_probe_enable) enable{};
    decltype(&arena_probe_tag) tag{};
    decltype(&arena_probe_snapshot) snapshot{};
    decltype(&arena_probe_containing) containing{};
    decltype(&arena_probe_id_live) idLive{};
};
extern Api api;
void check(bool) noexcept;
bool begin(unsigned) noexcept;
void sample(const char*) noexcept;
void end(const char*) noexcept;
void type(const char*, std::size_t, std::size_t) noexcept;
void capacity(const char*, std::size_t) noexcept;
ArenaProbeAllocation
allocation(const char*, const void*, std::size_t) noexcept;
void watch(
    const char*,
    ArenaProbeAllocation,
    const std::atomic<std::uint64_t>*,
    std::uint64_t
) noexcept;
void watch(
    const char*, ArenaProbeAllocation, const std::atomic<bool>*, bool
) noexcept;
void release(void*) noexcept;
void nativeGeometry();
} // namespace day35_geometry
