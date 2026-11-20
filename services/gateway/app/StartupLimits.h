/** @file
 * @brief Validates immutable Gateway startup limits before I/O
 * resources exist.
 */
#pragma once

#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

#include "net/PacketRatePolicy.h"
#include "net/PacketTypePolicy.h"
#include "net/RequestDispatcher.h"

#include "lobby/RoomInputMuxLimits.h"

namespace service::gateway::app
{
/** @brief Reads one positive decimal startup value without accepting
 * suffixes.
 * @param[in] name Environment variable name used in diagnostics.
 * @param[in] fallback Value used only when the variable is absent.
 * @param[in] lookup Startup environment reader, replaceable in
 * deterministic tests.
 */
template <class Getenv = decltype(&std::getenv)>
std::size_t positiveLimit(
    const char* name,
    std::size_t fallback,
    Getenv lookup = std::getenv
)
{
    const auto* configured = lookup(name);
    if (!configured)
        return fallback;
    const std::string_view text(configured);
    std::size_t result = 0;
    const auto parsed = std::from_chars(
        text.data(),
        text.data() + text.size(),
        result
    );
    if (parsed.ec != std::errc{} ||
        parsed.ptr != text.data() + text.size() || result == 0)
        throw std::invalid_argument(
            std::string(name) + " must be a positive integer"
        );
    return result;
}

/** @brief Applies an inclusive finite ceiling to a positive startup
 * value. */
template <class Getenv = decltype(&std::getenv)>
std::size_t boundedLimit(
    const char* name,
    std::size_t fallback,
    std::size_t maximum,
    Getenv lookup = std::getenv
)
{
    const auto result = positiveLimit(name, fallback, lookup);
    if (result > maximum)
        throw std::invalid_argument(
            std::string(name) + " exceeds its upper bound"
        );
    return result;
}

/** @brief Enables only the explicit canonical RoomInput log policy.
 */
template <class Getenv = decltype(&std::getenv)>
bool roomInputLogAggregation(Getenv lookup = std::getenv)
{
    const auto* raw = lookup("ARENA_GATEWAY_ROOM_INPUT_LOG_AGGREGATE"
    );
    if (!raw || std::string_view(raw) == "0")
        return false;
    if (std::string_view(raw) != "1")
        throw std::invalid_argument(
            "invalid RoomInput log aggregation setting"
        );
    return true;
}

/** @brief Freezes the positive finite request count before a
 * connection can exist. */
template <class Getenv = decltype(&std::getenv)>
std::size_t pendingRequestLimit(Getenv lookup = std::getenv)
{
    return boundedLimit(
        "ARENA_MAX_PENDING_REQUESTS",
        RequestDispatcher::kMaxPendingRequests,
        RequestDispatcher::kMaxConfiguredPendingRequests,
        lookup
    );
}

/** @brief Parses finite decimal settings, including explicit opt-out
 * zero. */
template <class Getenv = decltype(&std::getenv)>
std::size_t unsignedLimit(
    const char* name,
    std::size_t fallback,
    std::size_t minimum,
    std::size_t maximum,
    Getenv lookup = std::getenv
)
{
    const auto* raw = lookup(name);
    if (!raw)
        return fallback;
    const std::string_view text(raw);
    std::size_t result = 0;
    const auto parsed = std::from_chars(
        text.data(),
        text.data() + text.size(),
        result
    );
    if (text.empty() || parsed.ec != std::errc{} ||
        parsed.ptr != text.data() + text.size() || result < minimum ||
        result > maximum)
        throw std::invalid_argument(std::string("invalid ") + name);
    return result;
}

/** @brief Owns validated independent business/control/probe startup
 * budgets. */
struct LobbyRpcLimits
{
    std::size_t maxInflight{64}, businessIdle{0}, heartbeatIdle{0},
        probeIdle{0};
    std::size_t idleTimeoutMs{100}, heartbeatMaxInflight{1},
        heartbeatIntervalMs{250}, heartbeatTimeoutMs{1000};
    std::size_t inputMuxPort{0}, inputMuxWindow{16},
        inputMuxResultWindow{0};
};

/** @brief Freezes all RPC limits before clients, threads or listeners
 * exist. */
template <class Getenv = decltype(&std::getenv)>
LobbyRpcLimits lobbyRpcLimits(Getenv lookup = std::getenv)
{
    LobbyRpcLimits result;
    result.maxInflight = lookup("ARENA_GATEWAY_LOBBY_MAX_INFLIGHT")
                             ? unsignedLimit(
                                   "ARENA_GATEWAY_LOBBY_MAX_INFLIGHT",
                                   64,
                                   1,
                                   1024,
                                   lookup
                               )
                             : unsignedLimit(
                                   "ARENA_LOBBY_MAX_INFLIGHT",
                                   64,
                                   1,
                                   1024,
                                   lookup
                               );
    result.businessIdle = unsignedLimit(
        "ARENA_LOBBY_RPC_IDLE_CONNECTIONS",
        0,
        0,
        1024,
        lookup
    );
    result.heartbeatIdle = unsignedLimit(
        "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS",
        0,
        0,
        64,
        lookup
    );
    result.probeIdle = unsignedLimit(
        "ARENA_LOBBY_PROBE_IDLE_CONNECTIONS",
        0,
        0,
        1,
        lookup
    );
    result.idleTimeoutMs = unsignedLimit(
        "ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS",
        100,
        1,
        1000,
        lookup
    );
    result.heartbeatMaxInflight = unsignedLimit(
        "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT",
        1,
        1,
        64,
        lookup
    );
    result.heartbeatIntervalMs = unsignedLimit(
        "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS",
        250,
        1,
        1000,
        lookup
    );
    result.heartbeatTimeoutMs = unsignedLimit(
        "ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS",
        1000,
        1,
        1000,
        lookup
    );
    const auto muxPort = lookup("ARENA_LOBBY_INPUT_MUX_PORT");
    const auto resultWindow = lookup(
        "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
    );
    if (!muxPort &&
        (lookup("ARENA_LOBBY_INPUT_MUX_WINDOW") || resultWindow))
        throw std::invalid_argument(
            "private RoomInput windows require "
            "ARENA_LOBBY_INPUT_MUX_PORT"
        );
    if (muxPort)
    {
        result.inputMuxPort = unsignedLimit(
            "ARENA_LOBBY_INPUT_MUX_PORT",
            0,
            1,
            65535,
            lookup
        );
        result.inputMuxWindow = unsignedLimit(
            "ARENA_LOBBY_INPUT_MUX_WINDOW",
            16,
            1,
            lobby::roomInputMux::maxWindow,
            lookup
        );
        if (result.inputMuxWindow >= result.maxInflight)
            throw std::invalid_argument(
                "invalid ARENA_LOBBY_INPUT_MUX_WINDOW"
            );
        if (resultWindow)
        {
            result.inputMuxResultWindow = unsignedLimit(
                "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW",
                0,
                1,
                lobby::roomInputMux::maxResultWindow,
                lookup
            );
            if (result.inputMuxResultWindow >= result.inputMuxWindow)
                throw std::invalid_argument(
                    "invalid ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
                );
        }
    }
    const auto unaryLimit = result.maxInflight -
                            (result.inputMuxPort
                                 ? result.inputMuxWindow
                                 : 0);
    if (result.businessIdle > unaryLimit)
        throw std::invalid_argument(
            "invalid ARENA_LOBBY_RPC_IDLE_CONNECTIONS"
        );
    if (result.heartbeatIdle > result.heartbeatMaxInflight)
        throw std::invalid_argument(
            "invalid ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS"
        );
    return result;
}

/** @brief Owns the finite per-connection packet budget selected at
 * startup. */
struct PacketRateLimits
{
    /// Maximum accumulated complete-frame tokens for one protocol
    /// instance.
    std::size_t capacity{200};
    /// Complete-frame token refill rate per second.
    std::size_t packetsPerSecond{100};
};

/** @brief Freezes both packet limits before any worker or listener is
 * created. */
template <class Getenv = decltype(&std::getenv)>
PacketRateLimits packetRateLimits(Getenv lookup = std::getenv)
{
    return {
        boundedLimit(
            "ARENA_PACKET_RATE_CAPACITY",
            200,
            1000000,
            lookup
        ),
        boundedLimit(
            "ARENA_PACKET_RATE_PER_SECOND",
            100,
            1000000,
            lookup
        )};
}

/** @brief Builds independent finite buckets from the immutable
 * startup values.
 * @param[in] limits Validated positive startup values.
 * @param[in] now Monotonic clock used by each fresh per-connection
 * bucket.
 */
inline PacketPolicyFactory handshakePacketPolicies(
    PacketRateLimits limits,
    PacketRatePolicy::Now now = PacketRatePolicy::Clock::now
)
{
    return [limits,
            now = std::move(now
            )](PacketPolicyChain& policies, const ConnectionContext&)
    {
        policies.add<PacketRatePolicy>(
            static_cast<double>(limits.capacity),
            static_cast<double>(limits.packetsPerSecond),
            PacketDecision::Close,
            now
        );
        policies.add<PacketTypePolicy>(std::vector<std::uint16_t>{1});
    };
}
} // namespace service::gateway::app
