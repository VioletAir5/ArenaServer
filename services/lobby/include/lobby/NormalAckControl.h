/** @file
 * @brief Defines bounded owner-control values for one NORMAL ACK
 * cohort.
 */
#pragma once
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <optional>

#include "lobby/AckLatencyHistogram.h"
#include "lobby/RoomDirectory.h"

namespace service::lobby
{
/** @brief Freezes the complete measured cohort and sole excluded HOT
 * room. */
struct NormalAckManifest
{
    static constexpr std::size_t roomCount = 1000;
    static constexpr std::size_t ordinalsPerRoom = 1200;
    static constexpr std::size_t expected = roomCount *
                                            ordinalsPerRoom;
    static constexpr std::size_t bitmapWords = (expected + 63) / 64;
    /// Exact current Playing lifetimes; no identity can be replaced
    /// later.
    std::array<RoomIdentity, roomCount> normal{};
    /// Sole room excluded from the NORMAL distribution.
    RoomIdentity hot{};
};
/** @brief Reports fixed scalar progress without a live percentile. */
struct NormalAckStatus
{
    bool enabled{false}, begun{false}, armed{false},
        stopRequested{false}, finalized{false}, cohortComplete{false};
    std::size_t expectedCount{NormalAckManifest::expected}, seen{0},
        missing{NormalAckManifest::expected}, warmRooms{0};
    std::uint64_t collectorErrors{0}, lifecycleErrors{0},
        observerFailures{0};
    std::chrono::steady_clock::time_point warmStart{}, start{}, end{},
        tailDeadline{};
    /// Available only for a complete valid cohort after physical WAL
    /// drain.
    std::optional<std::uint64_t> p99UpperNanos;
};
/** @brief Preserves one original schedule row in the immutable final
 * report. */
struct NormalAckRow
{
    RoomIdentity identity{};
    std::chrono::steady_clock::time_point firstDue{};
    std::uint64_t lastOrdinal{0}, low{0}, high{0};
    std::size_t offset{0};
    bool warm{false};
};
/** @brief Owns fixed final data without retaining an Authority
 * snapshot. */
struct NormalAckReport
{
    NormalAckStatus status;
    RoomIdentity hot{};
    /// True only after Authority and its real Journal have physically
    /// closed.
    bool durableDrained{false};
    std::array<std::uint64_t, NormalAckManifest::bitmapWords>
        bitmap{};
    std::array<NormalAckRow, NormalAckManifest::roomCount> rows{};
    AckLatencyHistogram histogram;
};
static_assert(sizeof(NormalAckReport) <= 512 * 1024);
} // namespace service::lobby
