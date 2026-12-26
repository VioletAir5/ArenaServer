/** @file
 * @brief Bounded owner-only successful-ACK lifetime diagnostics.
 */
#pragma once
#include <unistd.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <limits>
#include <string_view>

namespace ack_batch_diag
{
inline std::atomic<std::uint64_t> sequence{0};
enum Flag : std::uint64_t
{
    Saturated = 1,
    IdentityExhausted = 2,
    Incomplete = 4,
    Truncated = 8,
    WriteFailed = 16,
    ClockFailed = 32
};
inline std::uint64_t mono(std::uint64_t& flags) noexcept
{
    timespec value{};
    if (::clock_gettime(CLOCK_MONOTONIC, &value) != 0 ||
        value.tv_sec < 0)
    {
        flags |= ClockFailed;
        return 0;
    }
    return std::uint64_t(value.tv_sec) * 1000000000ULL +
           value.tv_nsec;
}
inline std::uint64_t identity(std::uint64_t& flags) noexcept
{
    auto value = sequence.load(std::memory_order_relaxed);
    while (value != std::numeric_limits<std::uint64_t>::max())
        if (sequence.compare_exchange_weak(
                value,
                value + 1,
                std::memory_order_relaxed,
                std::memory_order_relaxed
            ))
            return value + 1;
    flags |= IdentityExhausted;
    return 0;
}
inline std::size_t bin(std::uint64_t value) noexcept
{
    if (value <= 2)
        return static_cast<std::size_t>(value);
    std::size_t result = 3;
    for (std::uint64_t edge = 4; result < 18 && value > edge;
         edge *= 2)
        ++result;
    return result;
}
struct Header
{
    std::uint64_t instance{}, begin{}, end{}, flags{};
    bool dumped{false};
    Header() noexcept
    {
        instance = identity(flags);
        begin = mono(flags);
    }
};
/** @brief Fixed footer buffer; failure never yields a valid complete
 * footer. */
struct Buffer
{
    std::array<char, 4096> bytes{};
    std::size_t used{};
    bool failed{};
    void text(std::string_view value) noexcept
    {
        if (value.size() > bytes.size() - used)
        {
            failed = true;
            return;
        }
        for (char ch : value)
            bytes[used++] = ch;
    }
    void number(std::uint64_t value) noexcept
    {
        char local[32];
        const auto n = std::snprintf(
            local,
            sizeof(local),
            "%llu",
            static_cast<unsigned long long>(value)
        );
        if (n < 0 || static_cast<std::size_t>(n) >= sizeof(local))
            failed = true;
        else
            text({local, static_cast<std::size_t>(n)});
    }
};
/** @brief Makes bounded write attempts, including partial writes and
 * EINTR. */
inline bool
writeBounded(int fd, const char* data, std::size_t size) noexcept
{
    std::size_t done = 0;
    for (unsigned attempt = 0; attempt < 8 && done < size; ++attempt)
    {
        const auto n = ::write(fd, data + done, size - done);
        if (n > 0)
            done += static_cast<std::size_t>(n);
        else if (n == 0 || errno != EINTR)
            return false;
    }
    return done == size;
}
/** @brief R fixed classes; C=42 AH, C=21 Co or Worker. No payload
 * owners. */
template <std::size_t R, std::size_t C> struct Counts
{
    static_assert(C == 21 || C == 42);
    Counts() noexcept = default;
    Counts(const Counts&) = delete;
    Counts& operator=(const Counts&) = delete;
    Counts(Counts&&) = delete;
    Counts& operator=(Counts&&) = delete;
    Header header;
    std::array<std::array<std::uint64_t, C>, R> rows{};
    void add(std::uint64_t& target, std::uint64_t value) noexcept
    {
        if (value >
            std::numeric_limits<std::uint64_t>::max() - target)
        {
            target = std::numeric_limits<std::uint64_t>::max();
            header.flags |= Saturated;
        }
        else
            target += value;
    }
    /** @brief Records one actual successful publication or durable
     * mutation ACK. */
    void
    ack(std::size_t row,
        std::uint64_t first,
        std::uint64_t second,
        std::uint64_t ticks = 0,
        std::uint64_t applies = 0) noexcept
    {
        if (row >= R)
        {
            header.flags |= Incomplete;
            return;
        }
        auto& values = rows[row];
        add(values[bin(first)], 1);
        if constexpr (C == 42)
        {
            add(values[19 + bin(second)], 1);
            add(values[38], first);
            add(values[39], second);
            add(values[40], ticks);
            add(values[41], applies);
        }
        else
        {
            add(values[19], first);
            add(values[20], second);
        }
    }
    /** @brief Encodes only fixed internal kind/scope literals, never
     * user labels. */
    void format(
        Buffer& output, std::string_view kind, std::string_view scope
    ) const noexcept
    {
        output.text("[ACK-BATCH-DIAG] {\"schema\":1,\"kind\":\"");
        output.text(kind);
        output.text("\",\"scope\":\"");
        output.text(scope);
        output.text("\",\"instance\":");
        output.number(header.instance);
        output.text(",\"begin_ns\":");
        output.number(header.begin);
        output.text(",\"end_ns\":");
        output.number(header.end);
        output.text(",\"flags\":");
        output.number(header.flags);
        output.text(",\"rows\":[");
        for (std::size_t row = 0; row < R; ++row)
        {
            if (row)
                output.text(",");
            output.text("[");
            for (std::size_t column = 0; column < C; ++column)
            {
                if (column)
                    output.text(",");
                output.number(rows[row][column]);
            }
            output.text("]");
        }
        output.text("]}\n");
    }
    /** @brief Once per owner drain. A broken stderr can also lose the
     * gap line. */
    void dump(
        std::string_view kind,
        std::string_view scope,
        int fd = STDERR_FILENO
    ) noexcept
    {
        if (header.dumped)
            return;
        header.dumped = true;
        header.end = mono(header.flags);
        Buffer output;
        format(output, kind, scope);
        if (output.failed)
            header.flags |= Truncated;
        else if (!writeBounded(fd, output.bytes.data(), output.used))
            header.flags |= WriteFailed;
        if (output.failed || (header.flags & WriteFailed))
        {
            output.used = 0;
            output.failed = false;
            output.text("[ACK-BATCH-DIAG-GAP] instance=");
            output.number(header.instance);
            output.text(" flags=");
            output.number(header.flags);
            output.text("\n");
            (void)writeBounded(fd, output.bytes.data(), output.used);
        }
    }
};
using Ah = Counts<4, 42>;
using Co = Counts<2, 21>;
using Worker = Counts<8, 21>;
/** @brief create, stage, activate, freeze, retire, execute,
 * bootstrap, Other. */
inline std::size_t workerMethod(std::string_view method) noexcept
{
    constexpr std::array<std::string_view, 6> names = {
        "room.create",
        "room.stage",
        "room.activate",
        "room.freeze",
        "room.retire",
        "room.execute"};
    for (std::size_t i = 0; i < names.size(); ++i)
        if (method == names[i])
            return i;
    return 7;
}
static_assert(sizeof(Header) == 40);
static_assert(
    sizeof(Ah) == 1384 && sizeof(Co) == 376 && sizeof(Worker) == 1384
);
static_assert(sizeof(sequence) == 8);
static_assert(
    sizeof(Ah) + sizeof(Co) + 2 * sizeof(Worker) + sizeof(sequence) ==
    4536
);
} // namespace ack_batch_diag
