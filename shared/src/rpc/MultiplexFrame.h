/** @file
 * @brief Validates and encodes bounded multiplex frame headers.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>

#include "rpc/MultiplexedChannel.h"

namespace arena::internal_rpc::detail
{
inline constexpr std::size_t
    multiplexHeaderBytes = MultiplexedChannel::framePrefixBytes;

struct MultiplexHeader
{
    /// Validated frame direction and body contract.
    MultiplexFrameKind kind;
    /// Nonzero identity scoped to the owning channel.
    std::uint64_t callId;
    /// Body bytes following the complete fixed header.
    std::size_t payloadBytes;
};

/** @brief Checks direction, identity and exact frame-size bounds.
 * Cancel is client-only and empty; data frames have a nonempty body.
 */
inline bool validMultiplexSend(
    MultiplexSide sender,
    MultiplexFrameKind kind,
    std::uint64_t callId,
    std::size_t payloadBytes,
    std::size_t maxPayloadBytes,
    bool admissionNotices
) noexcept
{
    constexpr auto
        maxLength = std::numeric_limits<std::uint32_t>::max();
    if (!callId || payloadBytes > maxPayloadBytes ||
        payloadBytes > maxLength - 9)
        return false;
    switch (sender)
    {
    case MultiplexSide::Client:
        return (kind == MultiplexFrameKind::Request && payloadBytes
               ) ||
               (kind == MultiplexFrameKind::Cancel && !payloadBytes);
    case MultiplexSide::Server:
        return (kind == MultiplexFrameKind::Response && payloadBytes
               ) ||
               (admissionNotices &&
                kind == MultiplexFrameKind::Admission &&
                !payloadBytes);
    }
    return false;
}

/** @brief Decodes only a complete header without allocating a body.
 * Length includes kind and callId; payload bounds precede body reads.
 */
inline std::optional<MultiplexHeader> decodeMultiplexHeader(
    std::span<const char, multiplexHeaderBytes> input,
    MultiplexSide receiver,
    std::size_t maxPayloadBytes,
    bool admissionNotices
) noexcept
{
    std::uint32_t length = 0;
    for (std::size_t index = 0; index != 4; ++index)
        length = (length << 8) |
                 static_cast<unsigned char>(input[index]);
    if (length < 9)
        return std::nullopt;
    const auto kind = static_cast<MultiplexFrameKind>(
        static_cast<unsigned char>(input[4])
    );
    std::uint64_t callId = 0;
    for (std::size_t index = 5; index != multiplexHeaderBytes;
         ++index)
        callId = (callId << 8) |
                 static_cast<unsigned char>(input[index]);
    const auto payloadBytes = static_cast<std::size_t>(length - 9);
    MultiplexSide sender;
    switch (receiver)
    {
    case MultiplexSide::Client:
        sender = MultiplexSide::Server;
        break;
    case MultiplexSide::Server:
        sender = MultiplexSide::Client;
        break;
    default:
        return std::nullopt;
    }
    if (!validMultiplexSend(
            sender,
            kind,
            callId,
            payloadBytes,
            maxPayloadBytes,
            admissionNotices
        ))
        return std::nullopt;
    return MultiplexHeader{kind, callId, payloadBytes};
}

/** @brief Writes a header whose fields passed validMultiplexSend.
 * The caller owns the output bytes and all body storage.
 */
inline void encodeMultiplexHeader(
    std::span<char, multiplexHeaderBytes> output,
    MultiplexFrameKind kind,
    std::uint64_t callId,
    std::size_t payloadBytes
) noexcept
{
    const auto length = static_cast<std::uint32_t>(payloadBytes) + 9;
    for (std::size_t index = 0; index != 4; ++index)
        output[index] = static_cast<char>(
            (length >> (24 - index * 8)) & 0xff
        );
    output[4] = static_cast<char>(kind);
    for (std::size_t index = 0; index != 8; ++index)
        output[5 + index] = static_cast<char>(
            (callId >> (56 - index * 8)) & 0xff
        );
}
} // namespace arena::internal_rpc::detail
