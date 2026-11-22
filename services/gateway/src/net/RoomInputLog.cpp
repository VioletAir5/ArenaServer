#include "net/RoomInputLog.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <limits>
#include <ostream>
#include <string_view>

namespace service::gateway
{
namespace
{
struct Json
{
    std::array<char, 2048> bytes{};
    std::size_t used{0};
    bool valid{true};
    void text(std::string_view value) noexcept
    {
        if (value.size() > bytes.size() - used)
        {
            valid = false;
            return;
        }
        std::copy(value.begin(), value.end(), bytes.begin() + used);
        used += value.size();
    }
    void number(std::uint64_t value) noexcept
    {
        const auto result = std::to_chars(
            bytes.data() + used,
            bytes.data() + bytes.size(),
            value
        );
        if (result.ec != std::errc{})
            valid = false;
        else
            used = static_cast<std::size_t>(
                result.ptr - bytes.data()
            );
    }
    void counts(
        const std::array<std::uint64_t, RoomInputLog::codes.size()>&
            values
    ) noexcept
    {
        text("{");
        for (std::size_t i = 0; i < values.size(); ++i)
        {
            if (i)
                text(",");
            text("\"");
            number(RoomInputLog::codes[i]);
            text("\":");
            number(values[i]);
        }
        text("}");
    }
};
} // namespace

std::uint64_t RoomInputLog::Ticket::startedNanos() const noexcept
{
    const auto
        value = std::chrono::duration_cast<std::chrono::nanoseconds>(
                    m_started.time_since_epoch()
        )
                    .count();
    return value > 0 ? static_cast<std::uint64_t>(value) : 0;
}
bool RoomInputLog::Stats::drained() const noexcept
{
    if (!closed || started != ended || overflow || invalidEvents ||
        lateEvents || logFailures || handlerEvents > started ||
        retainedPairs > ended ||
        suppressedPairs != ended - retainedPairs)
        return false;
    std::uint64_t classified = 0;
    for (const auto* values : {&replied, &cancelled})
        for (const auto count : *values)
        {
            if (count > ended - classified)
                return false;
            classified += count;
        }
    return classified == ended;
}
void RoomInputLog::increment(std::uint64_t& value) noexcept
{
    if (value == std::numeric_limits<std::uint64_t>::max())
        m_counts.overflow = true;
    else
        ++value;
}
RoomInputLog::Ticket RoomInputLog::begin(Clock::time_point now
) noexcept
{
    std::lock_guard lock(m_mutex);
    Ticket ticket;
    if (m_counts.closed)
    {
        increment(m_counts.lateEvents);
        return ticket;
    }
    increment(m_counts.started);
    ticket.m_started = now;
    ticket.m_tracked = ticket.m_live = true;
    return ticket;
}
bool RoomInputLog::finish(
    Ticket& ticket,
    arena::protocol::ErrorCode code,
    Outcome outcome,
    Clock::time_point now,
    PairOutput output
) noexcept
{
    std::lock_guard lock(m_mutex);
    if (!ticket.m_live)
    {
        increment(m_counts.invalidEvents);
        return false;
    }
    ticket.m_live = false;
    if (m_counts.closed)
        increment(m_counts.lateEvents);
    increment(m_counts.ended);
    const auto found = std::find(
        codes.begin(),
        codes.end(),
        static_cast<std::uint32_t>(code)
    );
    if (found == codes.end() ||
        (outcome != Outcome::Reply && outcome != Outcome::Cancelled))
        increment(m_counts.invalidEvents);
    else
    {
        const auto index = static_cast<std::size_t>(
            found - codes.begin()
        );
        increment(
            outcome == Outcome::Reply ? m_counts.replied[index]
                                      : m_counts.cancelled[index]
        );
    }
    bool retain = output == PairOutput::Enabled;
    if (retain && code == arena::protocol::ERR_TOO_MANY_REQUESTS &&
        outcome == Outcome::Reply)
    {
        if (!m_hasWindow ||
            (now >= m_window &&
             now - m_window >= std::chrono::seconds(1)))
        {
            m_window = now;
            m_windowPairs = 0;
            m_hasWindow = true;
        }
        retain = m_windowPairs < pairsPerWindow;
        if (retain)
            ++m_windowPairs;
    }
    increment(
        retain ? m_counts.retainedPairs : m_counts.suppressedPairs
    );
    return retain;
}
void RoomInputLog::recordHandler() noexcept
{
    std::lock_guard lock(m_mutex);
    if (m_counts.closed)
        increment(m_counts.lateEvents);
    increment(m_counts.handlerEvents);
}
void RoomInputLog::recordLogFailure() noexcept
{
    std::lock_guard lock(m_mutex);
    increment(m_counts.logFailures);
}
RoomInputLog::Stats RoomInputLog::stats() const noexcept
{
    std::lock_guard lock(m_mutex);
    return m_counts;
}
bool RoomInputLog::closeAndWriteSummary(std::ostream& output) noexcept
{
    Stats snapshot;
    {
        std::lock_guard lock(m_mutex);
        if (m_counts.closed)
            return false;
        m_counts.closed = true;
        snapshot = m_counts;
    }
    Json json;
    json.text(
        "{\"schema_version\":1,\"service\":\"gateway\",\"event\":"
        "\"gateway_room_input_log_summary\",\"sample_window_ms\":"
        "1000,\"max_pairs_per_window\":2,\"started\":"
    );
    json.number(snapshot.started);
    json.text(",\"ended\":");
    json.number(snapshot.ended);
    json.text(",\"pending\":");
    json.number(
        snapshot.started >= snapshot.ended
            ? snapshot.started - snapshot.ended
            : 0
    );
    json.text(",\"handler_events\":");
    json.number(snapshot.handlerEvents);
    json.text(",\"retained_pairs\":");
    json.number(snapshot.retainedPairs);
    json.text(",\"suppressed_pairs\":");
    json.number(snapshot.suppressedPairs);
    json.text(",\"invalid_events\":");
    json.number(snapshot.invalidEvents);
    json.text(",\"log_failures\":");
    json.number(snapshot.logFailures);
    json.text(",\"late_events\":");
    json.number(snapshot.lateEvents);
    json.text(",\"overflow\":");
    json.text(snapshot.overflow ? "true" : "false");
    json.text(",\"drained\":");
    json.text(snapshot.drained() ? "true" : "false");
    json.text(",\"replied\":");
    json.counts(snapshot.replied);
    json.text(",\"cancelled\":");
    json.counts(snapshot.cancelled);
    json.text("}\n");
    if (!json.valid)
        return false;
    try
    {
        output.write(
            json.bytes.data(),
            static_cast<std::streamsize>(json.used)
        );
        output.flush();
        return output.good();
    }
    catch (...)
    {
        return false;
    }
}
} // namespace service::gateway
