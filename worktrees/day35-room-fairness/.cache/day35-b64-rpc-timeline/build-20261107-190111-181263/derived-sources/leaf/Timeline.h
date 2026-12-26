#pragma once
#include <unistd.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cinttypes>
#include <cstddef>
#include <cstdint>
#include <cstdio>

namespace b64_timeline
{
inline constexpr std::size_t Capacity = 16384;
enum class Kind : std::uint32_t
{
    ExecuteSubmit = 1,
    ExecuteAdmission = 2,
    ExecuteCompletion = 3, // Native Client callback after its
                           // original once claim.
    ExecuteOwnerConsume = 4,
    JobRelease = 5,
    ProxyParsed = 10,
    ProxyReply = 11,
    ProxyHeld = 12,
    ProxySend = 13,
    ProxySendCompletion = 14,
    StreamDecode = 15,
    TestPhase = 20
};
struct Event
{
    std::uint64_t sequence{}, token{}, room{}, incarnation{}, a{},
        b{};
    std::int64_t monoNs{};
    std::uint32_t phase{}, kind{};
    std::int32_t status{-1};
};
struct Slot
{
    Event event{};
    std::atomic<bool> ready{false};
};
struct Storage
{
    std::array<Slot, Capacity> slots{};
    std::atomic<std::uint64_t> attempted{0};
    std::atomic<std::uint32_t> phase{0}, flags{0};
    std::atomic<bool> active{false}, claimed{false}, dumped{false};
};
static_assert(sizeof(Storage) <= 2 * 1024 * 1024);
inline Storage storage;
inline bool enabled() noexcept
{
    return storage.active.load(std::memory_order_acquire);
}
// Fixed memory and one unique producer slot. Reservation sequence is
// not a claim that concurrent writers captured monotonically ordered
// timestamps.
inline void record(
    Kind kind,
    std::uint64_t token,
    std::uint64_t room,
    std::uint64_t incarnation,
    std::int32_t status = -1,
    std::uint64_t a = 0,
    std::uint64_t b = 0
) noexcept
{
    if (!enabled())
    {
        return;
    }
    const auto index = storage.attempted.fetch_add(
        1,
        std::memory_order_relaxed
    );
    if (index >= Capacity)
    {
        storage.flags.fetch_or(1, std::memory_order_relaxed);
        return;
    }
    auto& slot = storage.slots[static_cast<std::size_t>(index)];
    slot.event = {
        index,
        token,
        room,
        incarnation,
        a,
        b,
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()
        )
            .count(),
        storage.phase.load(std::memory_order_relaxed),
        static_cast<std::uint32_t>(kind),
        status};
    slot.ready.store(true, std::memory_order_release);
}
inline void setPhase(std::uint32_t phase) noexcept
{
    if (!enabled())
    {
        return;
    }
    storage.phase.store(phase, std::memory_order_release);
    record(Kind::TestPhase, 0, 0, 0, -1, phase);
}
inline bool
writeBytes(int fd, const char* data, std::size_t size) noexcept
{
    for (unsigned attempts = 0; size && attempts < 16; ++attempts)
    {
        const auto written = ::write(fd, data, size);
        if (written > 0)
        {
            data += written;
            size -= static_cast<std::size_t>(written);
        }
        else if (written < 0 && errno == EINTR)
        {
            continue;
        }
        else
        {
            return false;
        }
    }
    return size == 0;
}
inline void dump(int fd = STDERR_FILENO) noexcept
{
    if (storage.dumped.exchange(true, std::memory_order_acq_rel))
    {
        return;
    }
    const auto attempted = storage.attempted.load(
        std::memory_order_acquire
    );
    const auto count = attempted < Capacity
                           ? static_cast<std::size_t>(attempted)
                           : Capacity;
    std::size_t ready = 0;
    for (std::size_t i = 0; i < count; ++i)
    {
        ready += storage.slots[i].ready.load(std::memory_order_acquire
                 )
                     ? 1
                     : 0;
    }
    if (ready != count)
    {
        storage.flags.fetch_or(2, std::memory_order_relaxed);
    }
    char line[512];
    const auto emit = [&](int size) noexcept
    {
        return size >= 0 &&
               static_cast<std::size_t>(size) < sizeof(line) &&
               writeBytes(fd, line, static_cast<std::size_t>(size));
    };
    bool ok = emit(std::snprintf(
        line,
        sizeof(line),
        "[DEBUG-D35-B64] TIMELINE_HEADER schema=1 capacity=%zu "
        "attempted=%" PRIu64
        " recorded=%zu flags=%u memory_bytes=%zu\n",
        Capacity,
        attempted,
        ready,
        storage.flags.load(std::memory_order_acquire),
        sizeof(Storage)
    ));
    for (std::size_t i = 0; ok && i < count; ++i)
    {
        const auto& slot = storage.slots[i];
        if (!slot.ready.load(std::memory_order_acquire))
        {
            ok = emit(std::snprintf(
                line,
                sizeof(line),
                "[DEBUG-D35-B64] TIMELINE_GAP "
                "unpublished_sequence=%zu\n",
                i
            ));
            continue;
        }
        const auto& e = slot.event;
        ok = emit(std::snprintf(
            line,
            sizeof(line),
            "[DEBUG-D35-B64] TIMELINE_EVENT seq=%" PRIu64
            " mono_ns=%" PRId64 " phase=%u kind=%u token=%" PRIu64
            " room=%" PRIu64 " incarnation=%" PRIu64
            " status=%d a=%" PRIu64 " b=%" PRIu64 "\n",
            e.sequence,
            e.monoNs,
            e.phase,
            e.kind,
            e.token,
            e.room,
            e.incarnation,
            e.status,
            e.a,
            e.b
        ));
    }
    if (ok)
    {
        ok = emit(std::snprintf(
            line,
            sizeof(line),
            "[DEBUG-D35-B64] TIMELINE_FOOTER schema=1 "
            "attempted=%" PRIu64 " recorded=%zu flags=%u\n",
            attempted,
            ready,
            storage.flags.load(std::memory_order_acquire)
        ));
    }
    if (!ok)
    {
        storage.flags.fetch_or(4, std::memory_order_relaxed);
        const int size = std::snprintf(
            line,
            sizeof(line),
            "[DEBUG-D35-B64] TIMELINE_GAP write_failed=1 flags=%u\n",
            storage.flags.load(std::memory_order_relaxed)
        );
        if (size > 0 && static_cast<std::size_t>(size) < sizeof(line))
        {
            (void
            )writeBytes(fd, line, static_cast<std::size_t>(size));
        }
    }
}
// Declare before Stack: every real owner and callback must close
// before this guard disables publication and dumps. A process uses
// this diagnostic once.
class Guard final
{
public:
    Guard() noexcept
        : owned_(!storage.claimed.exchange(
              true, std::memory_order_acq_rel
          ))
    {
        if (owned_)
        {
            storage.active.store(true, std::memory_order_release);
            record(Kind::TestPhase, 0, 0, 0, -1, 0);
        }
        else
        {
            storage.flags.fetch_or(8, std::memory_order_relaxed);
        }
    }
    Guard(const Guard&) = delete;
    Guard& operator=(const Guard&) = delete;
    Guard(Guard&&) = delete;
    Guard& operator=(Guard&&) = delete;
    ~Guard()
    {
        if (owned_)
        {
            storage.active.store(false, std::memory_order_release);
            dump();
        }
    }

private:
    const bool owned_;
};
} // namespace b64_timeline
