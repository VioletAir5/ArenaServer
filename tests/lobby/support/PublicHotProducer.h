/** @file
 * @brief Fixed control protocol and exclusive inherited-socket HOT
 * producer.
 */
#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <span>

#include "PublicHotWire.h"

namespace service::test::public_hot
{
/// Every integer is big endian; signed nanoseconds use their uint64
/// encoding. Header: magic 0x41524850, uint16 version 1, uint16 kind
/// (1/2/3).
inline constexpr std::size_t takeoverBytes = 128;
inline constexpr std::size_t goBytes = 256;
inline constexpr std::size_t resultBytes = 8192;
inline constexpr std::size_t boundarySamples = 128;
inline constexpr std::size_t batchBytes = 16384;
inline constexpr std::size_t batchFrames = 256;
inline constexpr std::int64_t tailNanos = 30'000'000'000LL;
inline constexpr std::int64_t guardNanos = 300'000'000'000LL;

struct EndpointTuple
{
    std::uint32_t localAddress{0}, peerAddress{0};
    std::uint16_t localPort{0}, peerPort{0};
    bool operator==(const EndpointTuple&) const = default;
};

/** @brief Sent before the parent closes only its duplicate TCP
 * descriptor. Layout:
 * pid8@8,birth8@16,uid4@24,socketType4@28,mono8@32,boot16@40,
 * localIPv4/peerIPv4@56/60,ports2@64/66,CLOCK_MONOTONIC4@68,
 * actual SO_PEERCRED parentPid8@72,parentUid4@80; remaining bytes
 * zero.
 */
struct Takeover
{
    std::uint64_t pid{0}, birthTicks{0};
    std::uint32_t uid{0}, socketType{0};
    std::int64_t monotonicNanos{0};
    std::array<std::byte, 16> bootId{};
    EndpointTuple endpoint;
    std::uint32_t clockId{0};
    std::uint64_t parentPid{0};
    std::uint32_t parentUid{0};
};

/** @brief Exactly one GO, sent before frozen T0; no rate/count/window
 * knobs. Layout:
 * nonce16@8,source32@24,boot16@56,controllerPid/birth@72/80,
 * LobbyPid/birth@88/96,producerPid/birth@104/112,T0/T1@120/128,
 * endpoint IPv4@136/140,ports@144/146,room/incarnation@148/156,
 * canonical
 * member0(player/session/epoch)@164/172/180,member1@188/196/204,
 * positive int32 positionLimit@212; bytes216..255 zero.
 * Source pin is an asserted binding independently verified by the
 * controller, not a self-hash of this executable. Clock ID is always
 * CLOCK_MONOTONIC.
 */
struct Go
{
    std::array<std::byte, 16> nonce{};
    std::array<std::byte, 32> sourcePin{};
    std::array<std::byte, 16> bootId{};
    std::uint64_t controllerPid{0}, controllerBirth{0};
    std::uint64_t lobbyPid{0}, lobbyBirth{0};
    std::uint64_t producerPid{0}, producerBirth{0};
    std::int64_t startNanos{0}, endNanos{0};
    EndpointTuple endpoint;
    ReplyBinding reply;
};

enum class ProducerFailure : std::uint32_t
{
    None,
    Descriptors,
    Identity,
    Clock,
    Control,
    Go,
    LateGo,
    Thread,
    Capacity,
    GenerationWindow,
    Wire,
    Correlation,
    Send,
    Receive,
    PeerClosed,
    UnsentAtEnd,
    TailTimeout,
    Guard,
    Allocation,
    Internal
};

struct SendBracket
{
    std::uint32_t sequence{0};
    std::int64_t due{0}, before{0}, after{0};
};

/** @brief Fixed scalar evidence. These are PUBLIC counts, never AH
 * outcomes. RESULT layout:
 * nonce/source/boot@8/24/56,pid/birth@72/80,T0/T1@88/96,
 * failure4/errno4/flags4/wireError4/peak4@104/108/112/116/120,
 * uint64 counters below in declaration order@128 (20 values),
 * input[8]@288,publicErrors[9]@352; all other bytes before512 zero.
 * Samples128*32@512: seq4,reserved4,due8,before8,after8; absent seq0.
 * First64 slots are seq1..64, last64 seq5999937..6000000. Rest zero.
 * Flags:1 takeover,2 GO,4 pacer joined,8 TCP FD closed,16
 * transportComplete. EOF and wait/reap independently prove control
 * closure and child exit.
 */
struct ProducerResult
{
    Go binding;
    ProducerFailure failure{ProducerFailure::None};
    std::int32_t systemError{0};
    std::uint32_t flags{0}, wireError{0}, peakOutstanding{0};
    std::uint64_t generated{0}, enqueued{0}, written{0}, replies{0};
    std::uint64_t sentBytes{0}, receivedBytes{0}, sendCalls{0},
        receiveCalls{0};
    std::uint64_t sendWouldBlock{0}, receiveWouldBlock{0};
    std::uint64_t sendInterrupted{0}, receiveInterrupted{0};
    std::uint64_t lateWakeups{0}, maximumWakeLag{0};
    std::uint64_t unresolvedAtClose{0}, unsentAtEnd{0};
    std::uint64_t finalWriteCrossings{0}, controlExtraBytes{0};
    std::uint64_t sendZero{0}, receiveEof{0};
    std::array<std::uint64_t, 8> inputResults{};
    std::array<std::uint64_t, 9> publicErrors{};
    std::array<SendBracket, boundarySamples> samples{};
};

std::array<std::byte, takeoverBytes>
encodeTakeover(const Takeover&) noexcept;
std::expected<Takeover, ProducerFailure>
    decodeTakeover(std::span<const std::byte>) noexcept;
std::array<std::byte, goBytes> encodeGo(const Go&) noexcept;
std::expected<Go, ProducerFailure>
    decodeGo(std::span<const std::byte>) noexcept;
std::array<std::byte, resultBytes>
encodeResult(const ProducerResult&) noexcept;
std::expected<ProducerResult, ProducerFailure>
    decodeResult(std::span<const std::byte>) noexcept;

struct ScheduledInput
{
    std::uint32_t sequence{0};
    std::int64_t due{0};
};

/** @brief One pacer pushes; one IO owner pops and releases replies.
 * A credit spans queued, in-batch and written-but-unanswered phases
 * together. Pop never returns a credit. Only a validated response or
 * post-close reset does.
 */
class OutstandingQueue final
{
public:
    bool push(ScheduledInput) noexcept;
    bool pop(ScheduledInput&) noexcept;
    bool complete() noexcept;
    std::uint32_t outstanding() const noexcept;
    std::uint32_t peak() const noexcept;
    /// Both owners joined and TCP actually closed are caller
    /// preconditions.
    void resetAfterClose() noexcept;

private:
    std::array<ScheduledInput, pendingLimit> m_items{};
    alignas(64) std::atomic<std::uint64_t> m_head{0};
    alignas(64) std::atomic<std::uint64_t> m_tail{0};
    std::atomic<std::uint32_t> m_outstanding{0}, m_peak{0};
};

struct WriteAttempt
{
    std::size_t bytes{0};
    int error{0};
    std::int64_t before{0}, after{0};
};
/** @brief One nonblocking MSG_NOSIGNAL syscall, preserving caller's
 * offset. Used by the real producer and native socket regression
 * tests.
 */
WriteAttempt writeSome(int, std::span<const std::byte>) noexcept;

/** @brief Takes exclusive ownership of exactly two distinct inherited
 * FDs. No connect/reconnect/retry, shutdown(), service calls or count
 * overrides. Sends TAKEOVER, reads one GO, runs original60s pacing
 * plus30s tail under300s guard, writes one fixed RESULT, closes both
 * descriptors and joins its pacer. Even transportComplete never
 * establishes actual AH offers or acceptance.
 */
ProducerResult runProducer(int tcpFd, int controlFd) noexcept;
} // namespace service::test::public_hot
