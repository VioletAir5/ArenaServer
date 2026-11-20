/** @file
 * @brief Implements allocation-free public HOT framing and response
 * checks.
 */
#include "PublicHotWire.h"

#include <algorithm>
#include <cstring>
#include <limits>

namespace service::test::public_hot
{
namespace
{
using Bytes = std::span<const std::byte>;
std::uint64_t be(Bytes b) noexcept
{
    std::uint64_t v = 0;
    for (auto x : b)
        v = (v << 8) | std::to_integer<unsigned>(x);
    return v;
}
void putBe(std::span<std::byte> b, std::uint64_t v) noexcept
{
    for (auto i = b.size(); i; --i)
    {
        b[i - 1] = std::byte(v & 255);
        v >>= 8;
    }
}
/** @brief Borrows one message slice; even malformed varints have
 * finite work. */
struct Parser
{
    Bytes bytes;
    bool number(std::uint64_t& value) noexcept
    {
        value = 0;
        for (unsigned i = 0; i != 10 && !bytes.empty(); ++i)
        {
            const auto b = std::to_integer<unsigned>(bytes.front());
            bytes = bytes.subspan(1);
            if (i == 9 && b > 1)
                return false;
            value |= std::uint64_t(b & 127) << (7 * i);
            if (!(b & 128))
                return true;
        }
        return false;
    }
    bool slice(Bytes& value) noexcept
    {
        std::uint64_t length;
        if (!number(length) || length > bytes.size())
            return false;
        value = bytes.first(static_cast<std::size_t>(length));
        bytes = bytes.subspan(value.size());
        return true;
    }
};
bool bindingValid(const ReplyBinding& b) noexcept
{
    return b.room && b.incarnation && b.positionLimit > 0 &&
           b.members[0].player &&
           b.members[0].player < b.members[1].player &&
           b.members[0].session && b.members[1].session &&
           b.members[0].session != b.members[1].session &&
           b.members[0].epoch && b.members[1].epoch;
}
bool takeKey(Parser& p, std::uint32_t& field, unsigned& type) noexcept
{
    std::uint64_t key;
    if (!p.number(key) || key > UINT32_MAX || !(key >> 3))
        return false;
    field = static_cast<std::uint32_t>(key >> 3);
    type = static_cast<unsigned>(key & 7);
    return true;
}
bool unique(unsigned& mask, unsigned field, unsigned maximum) noexcept
{
    if (!field || field > maximum || (mask & (1u << field)))
        return false;
    mask |= 1u << field;
    return true;
}
std::int32_t signed32(std::uint64_t value) noexcept
{
    const auto v = static_cast<std::uint32_t>(value);
    return static_cast<std::int32_t>(v >> 1) ^
           -static_cast<std::int32_t>(v & 1);
}
bool parsePlayer(Bytes bytes, PlayerState& out) noexcept
{
    Parser p{bytes};
    unsigned mask = 0;
    while (!p.bytes.empty())
    {
        std::uint32_t f;
        unsigned t;
        std::uint64_t value;
        if (!takeKey(p, f, t) || !unique(mask, f, 8) || t ||
            !p.number(value))
            return false;
        if ((f == 4 || f == 5 || f == 7 || f == 8) &&
            value > UINT32_MAX)
            return false;
        switch (f)
        {
        case 1:
            out.member.player = value;
            break;
        case 2:
            out.member.session = value;
            break;
        case 3:
            out.member.epoch = value;
            break;
        case 4:
            out.x = signed32(value);
            break;
        case 5:
            out.y = signed32(value);
            break;
        case 6:
            out.sequence = value;
            break;
        case 7:
            out.dx = signed32(value);
            break;
        case 8:
            out.dy = signed32(value);
            break;
        }
    }
    return out.member.player && out.member.session &&
           out.member.epoch && out.sequence <= totalInputs &&
           out.dx >= -1 && out.dx <= 1 && out.dy >= -1 && out.dy <= 1;
}
bool sameMember(
    const MemberBinding& a, const MemberBinding& b
) noexcept
{
    return a.player == b.player && a.session == b.session &&
           a.epoch == b.epoch;
}
/** @brief Writes canonical little-endian integer bytes into the
 * FNV-1a hash. */
void hashNumber(
    std::uint64_t& h, std::uint64_t value, unsigned bytes
) noexcept
{
    for (unsigned i = 0; i != bytes; ++i)
    {
        h = (h ^ (value & 255)) * 1099511628211ULL;
        value >>= 8;
    }
}
bool parseSnapshot(
    Bytes bytes, const ReplyBinding& b, Reply& out
) noexcept
{
    Parser p{bytes};
    unsigned mask = 0, players = 0;
    std::uint64_t room = 0, incarnation = 0, version = 0;
    std::int32_t limit = 0;
    while (!p.bytes.empty())
    {
        std::uint32_t f;
        unsigned t;
        std::uint64_t value;
        if (!takeKey(p, f, t))
            return false;
        if (f == 5)
        {
            Bytes player;
            if (t != 2 || players == 2 || !p.slice(player) ||
                !parsePlayer(player, out.players[players]))
                return false;
            ++players;
            continue;
        }
        if (!unique(mask, f, 7))
            return false;
        if (f == 4)
        {
            if (t != 1 || p.bytes.size() < 8)
                return false;
            out.checksum = 0;
            for (unsigned i = 0; i != 8; ++i)
                out.checksum |= std::uint64_t(
                                    std::to_integer<unsigned>(
                                        p.bytes[i]
                                    )
                                )
                                << (8 * i);
            p.bytes = p.bytes.subspan(8);
            continue;
        }
        if (t || !p.number(value))
            return false;
        switch (f)
        {
        case 1:
            room = value;
            break;
        case 2:
            incarnation = value;
            break;
        case 3:
            out.tick = value;
            break;
        case 6:
            version = value;
            break;
        case 7:
            if (value > UINT32_MAX)
                return false;
            limit = signed32(value);
            break;
        default:
            return false;
        }
    }
    if (room != b.room || incarnation != b.incarnation ||
        version != 1 || limit != b.positionLimit || players != 2)
        return false;
    std::uint64_t h = 14695981039346656037ULL;
    hashNumber(h, version, 8);
    hashNumber(h, room, 8);
    hashNumber(h, incarnation, 8);
    hashNumber(h, out.tick, 8);
    hashNumber(h, static_cast<std::uint32_t>(limit), 4);
    hashNumber(h, 2, 8);
    for (std::size_t i = 0; i != 2; ++i)
    {
        const auto& v = out.players[i];
        if (!sameMember(v.member, b.members[i]) || v.x < -limit ||
            v.x > limit || v.y < -limit || v.y > limit)
            return false;
        hashNumber(h, v.member.player, 8);
        hashNumber(h, v.member.session, 8);
        hashNumber(h, v.member.epoch, 8);
        hashNumber(h, static_cast<std::uint32_t>(v.x), 4);
        hashNumber(h, static_cast<std::uint32_t>(v.y), 4);
        hashNumber(h, v.sequence, 8);
        hashNumber(h, static_cast<std::uint32_t>(v.dx), 4);
        hashNumber(h, static_cast<std::uint32_t>(v.dy), 4);
    }
    return h == out.checksum;
}
bool parseInputReply(
    Bytes bytes, const ReplyBinding& binding, Reply& out
) noexcept
{
    Parser p{bytes};
    unsigned mask = 0;
    while (!p.bytes.empty())
    {
        std::uint32_t f;
        unsigned t;
        if (!takeKey(p, f, t) || !unique(mask, f, 2))
            return false;
        if (f == 1)
        {
            Bytes snapshot;
            if (t != 2 || !p.slice(snapshot) ||
                !parseSnapshot(snapshot, binding, out))
                return false;
        }
        else
        {
            std::uint64_t result;
            if (t || !p.number(result) || !result || result > 7)
                return false;
            out.inputResult = static_cast<std::uint32_t>(result);
        }
    }
    return mask == 6 && out.inputResult;
}
bool parseError(Bytes bytes, Reply& out) noexcept
{
    Parser p{bytes};
    unsigned mask = 0;
    while (!p.bytes.empty())
    {
        std::uint32_t f;
        unsigned t;
        if (!takeKey(p, f, t) || !unique(mask, f, 2))
            return false;
        if (f == 1)
        {
            std::uint64_t code;
            if (t || !p.number(code) ||
                !((code >= 1001 && code <= 1006) || code == 2001 ||
                  code == 2002 || code == 9000))
                return false;
            out.publicError = static_cast<std::uint32_t>(code);
        }
        else
        {
            Bytes text;
            if (t != 2 || !p.slice(text) || text.size() > 512)
                return false;
        }
    }
    return out.publicError;
}
} // namespace

std::optional<OriginalSchedule>
OriginalSchedule::at(std::int64_t start) noexcept
{
    if (start < 0 || start > INT64_MAX - totalInputs * spacingNanos)
        return {};
    return OriginalSchedule(start);
}
std::optional<std::int64_t>
OriginalSchedule::due(std::uint32_t sequence) const noexcept
{
    if (!sequence || sequence > totalInputs)
        return {};
    return m_start + (sequence - 1) * spacingNanos;
}
std::int64_t OriginalSchedule::end() const noexcept
{
    return m_start + totalInputs * spacingNanos;
}

std::expected<InputFrame, WireError> encodeInput(
    std::uint64_t incarnation,
    std::uint64_t epoch,
    std::uint32_t sequence
) noexcept
{
    if (!incarnation || !epoch)
        return std::unexpected(WireError::Identity);
    if (!sequence || sequence > totalInputs)
        return std::unexpected(WireError::Sequence);
    InputFrame out;
    std::array<std::byte, 32> input{};
    std::size_t n = 0;
    auto varint =
        [](auto& target, std::size_t& pos, std::uint64_t value)
    {
        while (value > 127)
        {
            target[pos++] = std::byte((value & 127) | 128);
            value >>= 7;
        }
        target[pos++] = std::byte(value);
    };
    varint(input, n, 8);
    varint(input, n, incarnation);
    varint(input, n, 16);
    varint(input, n, epoch);
    varint(input, n, 24);
    varint(input, n, sequence);
    varint(input, n, 32);
    varint(input, n, sequence & 1 ? 2 : 1);
    varint(input, n, 40);
    varint(input, n, 0);
    auto pos = std::size_t{15};
    varint(out.bytes, pos, 8);
    varint(out.bytes, pos, sequence);
    varint(out.bytes, pos, 32);
    varint(out.bytes, pos, 50);
    varint(out.bytes, pos, (50 << 3) | 2);
    varint(out.bytes, pos, n);
    std::copy_n(input.begin(), n, out.bytes.begin() + pos);
    pos += n;
    putBe(std::span(out.bytes).first(4), 0x4152454E);
    putBe(std::span(out.bytes).subspan(4, 4), pos - 8);
    putBe(std::span(out.bytes).subspan(8, 2), 1);
    putBe(std::span(out.bytes).subspan(10, 4), sequence);
    out.bytes[14] = std::byte{1};
    out.size = pos;
    return out;
}

std::expected<Reply, WireError>
decodeReply(Bytes frame, const ReplyBinding& binding) noexcept
{
    if (!bindingValid(binding))
        return std::unexpected(WireError::Identity);
    if (frame.size() < 15 || frame.size() > receiveBytes ||
        be(frame.first(4)) != 0x4152454E ||
        be(frame.subspan(4, 4)) != frame.size() - 8 ||
        be(frame.subspan(8, 2)) != 2 || frame[14] != std::byte{1})
        return std::unexpected(WireError::Frame);
    Reply out;
    const auto request = be(frame.subspan(10, 4));
    if (!request || request > totalInputs)
        return std::unexpected(WireError::Sequence);
    out.sequence = static_cast<std::uint32_t>(request);
    Parser p{frame.subspan(15)};
    unsigned mask = 0;
    std::uint64_t id = 0, message = 0;
    Bytes payload;
    std::uint32_t payloadField = 0;
    while (!p.bytes.empty())
    {
        std::uint32_t f;
        unsigned t;
        if (!takeKey(p, f, t))
            return std::unexpected(WireError::Protobuf);
        if (f == 14 || f == 51)
        {
            if (payloadField || t != 2 || !p.slice(payload))
                return std::unexpected(WireError::Protobuf);
            payloadField = f;
            continue;
        }
        if (!unique(mask, f, 4) || f == 2 || t)
            return std::unexpected(WireError::Protobuf);
        std::uint64_t value;
        if (!p.number(value))
            return std::unexpected(WireError::Protobuf);
        if (f == 1)
            id = value;
        if (f == 4)
            message = value;
    }
    if (id != request || message != payloadField || !payloadField)
        return std::unexpected(WireError::Correlation);
    if (payloadField == 14)
    {
        if (!parseError(payload, out))
            return std::unexpected(WireError::Protobuf);
    }
    else if (!parseInputReply(payload, binding, out))
        return std::unexpected(WireError::Snapshot);
    return out;
}

ReplyReader::ReplyReader(
    std::span<std::byte> storage, ReplyBinding binding
) noexcept
    : m_storage(storage)
    , m_binding(binding)
{
    if (storage.size() != receiveBytes || !bindingValid(binding))
        m_error = WireError::Identity;
}
ReadResult ReplyReader::feed(Bytes input) noexcept
{
    ReadResult result;
    if (m_error)
    {
        result.error = m_error;
        return result;
    }
    while (!input.empty())
    {
        const auto count = std::min(
            input.size(),
            m_needed - m_filled
        );
        std::memcpy(m_storage.data() + m_filled, input.data(), count);
        input = input.subspan(count);
        result.consumed += count;
        m_filled += count;
        if (m_filled != m_needed)
            break;
        if (m_needed == 8)
        {
            const auto length = be(m_storage.subspan(4, 4));
            if (be(m_storage.first(4)) != 0x4152454E || length < 7 ||
                length > receiveBytes - 8)
            {
                m_error = result.error = WireError::Frame;
                break;
            }
            m_needed = static_cast<std::size_t>(length) + 8;
            continue;
        }
        const auto decoded = decodeReply(
            m_storage.first(m_filled),
            m_binding
        );
        if (!decoded)
            m_error = result.error = decoded.error();
        else
        {
            result.reply = *decoded;
            m_filled = 0;
            m_needed = 8;
        }
        break;
    }
    return result;
}

PendingRequests::PendingRequests() noexcept
{
    for (std::size_t i = 0; i != pendingLimit; ++i)
        m_free[i] = static_cast<std::uint32_t>(i);
}
std::size_t PendingRequests::home(std::uint32_t sequence) noexcept
{
    constexpr auto
        shift = std::numeric_limits<std::uint32_t>::digits -
                (std::bit_width(tableSize) - 1);
    return (sequence * std::uint32_t{2654435761}) >> shift;
}
std::size_t PendingRequests::find(std::uint32_t sequence
) const noexcept
{
    auto p = home(sequence);
    for (std::size_t n = 0; n != tableSize;
         ++n, p = (p + 1) % tableSize)
    {
        const auto cell = m_table[p];
        if (!cell || m_slots[cell - 1].handle.sequence == sequence)
            return p;
    }
    return tableSize;
}
std::expected<PendingRequests::Handle, WireError>
PendingRequests::reserve(std::uint32_t sequence) noexcept
{
    if (!sequence || sequence > totalInputs)
        return std::unexpected(WireError::Sequence);
    const auto p = find(sequence);
    if (p != tableSize && m_table[p])
        return std::unexpected(WireError::Duplicate);
    if (sequence != m_nextSequence)
        return std::unexpected(WireError::Sequence);
    if (!m_freeCount || p == tableSize || m_generation == UINT64_MAX)
        return std::unexpected(WireError::Capacity);
    const auto slot = m_free[--m_freeCount];
    auto& entry = m_slots[slot];
    entry.handle = {sequence, slot, ++m_generation};
    entry.written = false;
    m_table[p] = slot + 1;
    ++m_nextSequence;
    return entry.handle;
}
bool PendingRequests::markWritten(Handle handle) noexcept
{
    if (handle.slot >= pendingLimit)
        return false;
    auto& entry = m_slots[handle.slot];
    if (!handle.sequence || entry.handle != handle || entry.written)
        return false;
    entry.written = true;
    return true;
}
void PendingRequests::erase(std::size_t hole) noexcept
{
    // Move a later key only when the hole lies on its probe path.
    auto p = (hole + 1) % tableSize;
    while (m_table[p])
    {
        const auto origin = home(
            m_slots[m_table[p] - 1].handle.sequence
        );
        if ((hole + tableSize - origin) % tableSize <
            (p + tableSize - origin) % tableSize)
        {
            m_table[hole] = m_table[p];
            hole = p;
        }
        p = (p + 1) % tableSize;
    }
    m_table[hole] = 0;
}
std::expected<PendingRequests::Handle, WireError>
PendingRequests::complete(std::uint32_t sequence) noexcept
{
    if (!sequence || sequence > totalInputs)
        return std::unexpected(WireError::Sequence);
    const auto p = find(sequence);
    if (p == tableSize || !m_table[p])
        return std::unexpected(WireError::Correlation);
    auto& entry = m_slots[m_table[p] - 1];
    if (!entry.written)
        return std::unexpected(WireError::Correlation);
    const auto handle = entry.handle;
    erase(p);
    entry = {};
    m_free[m_freeCount++] = handle.slot;
    return handle;
}
std::size_t PendingRequests::retireAfterClose() noexcept
{
    const auto unresolved = size();
    m_table.fill(0);
    m_slots.fill({});
    m_freeCount = pendingLimit;
    for (std::size_t i = 0; i != pendingLimit; ++i)
        m_free[i] = static_cast<std::uint32_t>(i);
    return unresolved;
}
} // namespace service::test::public_hot
