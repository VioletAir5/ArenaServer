/** @file
 * @brief Owns fixed-cardinality service metrics without request
 * labels.
 */
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <string>

namespace arena::metrics
{
enum class Service
{
    Gateway,
    Lobby,
    Auth,
    Room,
    Storage
};
enum class Gauge
{
    RpcActive,
    RpcPeers,
    QueueDepth,
    QueueCapacity,
    DataQueueDepth,
    ControlQueueDepth,
    WorkersBusy,
    WorkersCapacity
};

/** @brief Aggregates three histograms, fixed RPC results and gauges.
 *
 * One service identity owns the registry for its process lifetime.
 * Recording performs no allocation or I/O. The mutex protects bounded
 * updates and fixed-size snapshot copies; text rendering holds no
 * lock. RPC duration is a selected local terminal result, never a
 * peer ACK. Tick ACK duration comes from original due and actual
 * durable ACK. No player, room, request, trace or method is a label.
 */
class Registry final
{
public:
    /** @brief Rejects an identity outside the fixed service enum. */
    explicit Registry(Service service);
    Registry(const Registry&) = delete;
    Registry& operator=(const Registry&) = delete;
    /** @brief Records one decoded server terminal result.
     * @param[in] status Existing wire status in [0,12].
     * @param[in] durationNanos Nonnegative monotonic elapsed time.
     */
    void recordRpcServer(
        std::uint32_t status, std::uint64_t durationNanos
    ) noexcept;
    /** @brief Records one client terminal or immediate refusal.
     * @param[in] status Existing wire status in [0,12].
     * @param[in] durationNanos Nonnegative monotonic elapsed time.
     */
    void recordRpcClient(
        std::uint32_t status, std::uint64_t durationNanos
    ) noexcept;
    /** @brief Records original-due to durable ACK, including late
     * ACKs.
     * @param[in] durationNanos Valid original-due lag; never
     * substitute zero for missing or invalid provenance.
     */
    void recordTickAck(std::uint64_t durationNanos) noexcept;
    /** @brief Publishes a passive gauge; unset gauges are omitted.
     * @param[in] gauge One fixed, non-user-defined gauge.
     * @param[in] value Current observed value, including zero.
     */
    void setGauge(Gauge gauge, std::uint64_t value) noexcept;
    /** @brief Renders one consistent Prometheus classic text
     * snapshot. Histogram boundaries are inclusive integer
     * nanoseconds and include exact 10ms, 100ms and 200ms thresholds.
     * Invalid enum or status samples are counted separately. An
     * overflowing observation is rejected as a whole and marks sticky
     * saturation; histogram and result totals stay coherent. Scraping
     * never resets counters.
     */
    std::string expose() const;

private:
    struct Histogram
    {
        /// Twelve finite disjoint bins and one overflow bin.
        std::array<std::uint64_t, 13> bins{};
        std::uint64_t count{0}, sumNanos{0};
    };
    struct Snapshot
    {
        std::array<Histogram, 3> histograms{};
        std::array<std::array<std::uint64_t, 13>, 2> results{};
        std::array<std::uint64_t, 8> gauges{};
        std::array<bool, 8> gaugeSet{};
        std::uint64_t invalidSamples{0};
        bool saturated{false};
    };
    void recordRpc(
        std::size_t family,
        std::uint32_t status,
        std::uint64_t durationNanos
    ) noexcept;
    /// Requires the mutex; rejects a whole overflowing observation.
    bool recordLocked(
        std::size_t family, std::uint64_t durationNanos
    ) noexcept;
    void invalidLocked() noexcept;
    const Service m_service;
    mutable std::mutex m_mutex;
    Snapshot m_state;
};
} // namespace arena::metrics
