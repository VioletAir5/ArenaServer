/** @file
 * @brief Records bounded service metrics and renders classic
 * exposition.
 */
#include "metrics/Registry.h"

#include <algorithm>
#include <array>
#include <limits>
#include <stdexcept>
#include <string_view>

namespace arena::metrics
{
namespace
{
constexpr std::array<std::string_view, 5> services{
    "gateway", "lobby", "auth", "room", "storage"};
constexpr std::array<std::uint64_t, 12> boundsNanos{
    1'000'000,
    5'000'000,
    10'000'000,
    25'000'000,
    50'000'000,
    100'000'000,
    200'000'000,
    500'000'000,
    1'000'000'000,
    2'000'000'000,
    5'000'000'000,
    10'000'000'000};
constexpr std::array<std::string_view, 13> boundsText{
    "0.001",
    "0.005",
    "0.01",
    "0.025",
    "0.05",
    "0.1",
    "0.2",
    "0.5",
    "1",
    "2",
    "5",
    "10",
    "+Inf"};
constexpr std::array<std::string_view, 3> histogramNames{
    "arena_rpc_server_duration_seconds",
    "arena_rpc_client_duration_seconds",
    "arena_tick_durable_ack_lag_seconds"};
constexpr std::array<std::string_view, 3> histogramHelp{
    "Decoded RPC request terminal duration in seconds.",
    "RPC client terminal duration in seconds.",
    "Original scheduled due to durable ACK lag in seconds."};
constexpr std::array<std::string_view, 2> resultNames{
    "arena_rpc_server_results_total",
    "arena_rpc_client_results_total"};
constexpr std::array<std::string_view, 2> resultHelp{
    "Decoded RPC terminal results by fixed wire status.",
    "RPC client terminal results by fixed wire status."};
constexpr std::array<std::string_view, 8> gaugeNames{
    "arena_rpc_active",
    "arena_rpc_peers",
    "arena_queue_depth",
    "arena_queue_capacity",
    "arena_data_queue_depth",
    "arena_control_queue_depth",
    "arena_workers_busy",
    "arena_workers_capacity"};
constexpr std::array<std::string_view, 8> gaugeHelp{
    "Currently retained RPC work.",
    "Currently retained RPC peers.",
    "Currently retained queued work.",
    "Configured queue capacity.",
    "Queued data actions.",
    "Queued control actions.",
    "Workers currently executing work.",
    "Configured worker capacity."};
constexpr auto maximum = std::numeric_limits<std::uint64_t>::max();

std::string seconds(std::uint64_t nanos)
{
    auto result = std::to_string(nanos / 1'000'000'000);
    result.push_back('.');
    std::array<char, 9> fraction{};
    auto remainder = nanos % 1'000'000'000;
    for (std::size_t index = fraction.size(); index; --index)
    {
        fraction[index - 1] = static_cast<char>('0' + remainder % 10);
        remainder /= 10;
    }
    result.append(fraction.data(), fraction.size());
    return result;
}
} // namespace

Registry::Registry(Service service)
    : m_service(service)
{
    if (static_cast<std::size_t>(service) >= services.size())
        throw std::invalid_argument("invalid metrics service");
}

bool Registry::recordLocked(
    std::size_t family, std::uint64_t durationNanos
) noexcept
{
    auto& histogram = m_state.histograms[family];
    const auto found = std::lower_bound(
        boundsNanos.begin(),
        boundsNanos.end(),
        durationNanos
    );
    const auto index = static_cast<std::size_t>(
        found - boundsNanos.begin()
    );
    if (histogram.count == maximum ||
        histogram.bins[index] == maximum ||
        durationNanos > maximum - histogram.sumNanos)
    {
        m_state.saturated = true;
        return false;
    }
    ++histogram.bins[index];
    ++histogram.count;
    histogram.sumNanos += durationNanos;
    return true;
}

void Registry::invalidLocked() noexcept
{
    if (m_state.invalidSamples == maximum)
        m_state.saturated = true;
    else
        ++m_state.invalidSamples;
}

void Registry::recordRpc(
    std::size_t family,
    std::uint32_t status,
    std::uint64_t durationNanos
) noexcept
{
    std::lock_guard lock(m_mutex);
    if (status >= m_state.results[family].size())
    {
        invalidLocked();
        return;
    }
    if (m_state.results[family][status] == maximum)
    {
        m_state.saturated = true;
        return;
    }
    if (recordLocked(family, durationNanos))
        ++m_state.results[family][status];
}

void Registry::recordRpcServer(
    std::uint32_t status, std::uint64_t durationNanos
) noexcept
{
    recordRpc(0, status, durationNanos);
}

void Registry::recordRpcClient(
    std::uint32_t status, std::uint64_t durationNanos
) noexcept
{
    recordRpc(1, status, durationNanos);
}

void Registry::recordTickAck(std::uint64_t durationNanos) noexcept
{
    std::lock_guard lock(m_mutex);
    (void)recordLocked(2, durationNanos);
}

void Registry::setGauge(Gauge gauge, std::uint64_t value) noexcept
{
    std::lock_guard lock(m_mutex);
    const auto index = static_cast<std::size_t>(gauge);
    if (index >= m_state.gauges.size())
    {
        invalidLocked();
        return;
    }
    m_state.gauges[index] = value;
    m_state.gaugeSet[index] = true;
}

std::string Registry::expose() const
{
    Snapshot snapshot;
    {
        std::lock_guard lock(m_mutex);
        snapshot = m_state;
    }
    const auto
        service = services[static_cast<std::size_t>(m_service)];
    const std::string labels = "{service=\"" + std::string(service) +
                               "\"";
    std::string output;
    output.reserve(16384);
    const auto type = [&](std::string_view name,
                          std::string_view value,
                          std::string_view help)
    {
        output.append("# HELP ")
            .append(name)
            .append(" ")
            .append(help)
            .append("\n");
        output.append("# TYPE ")
            .append(name)
            .append(" ")
            .append(value)
            .append("\n");
    };
    const auto sample =
        [&](std::string_view name, std::string_view value)
    {
        output.append(name)
            .append(labels)
            .append("} ")
            .append(value)
            .append("\n");
    };
    for (std::size_t family = 0; family < histogramNames.size();
         ++family)
    {
        const auto name = histogramNames[family];
        const auto& histogram = snapshot.histograms[family];
        type(name, "histogram", histogramHelp[family]);
        std::uint64_t cumulative = 0;
        for (std::size_t index = 0; index < histogram.bins.size();
             ++index)
        {
            cumulative += histogram.bins[index];
            output.append(name)
                .append("_bucket")
                .append(labels)
                .append(",le=\"")
                .append(boundsText[index])
                .append("\"} ")
                .append(std::to_string(cumulative))
                .append("\n");
        }
        sample(
            std::string(name) + "_sum",
            seconds(histogram.sumNanos)
        );
        sample(
            std::string(name) + "_count",
            std::to_string(histogram.count)
        );
    }
    for (std::size_t family = 0; family < resultNames.size();
         ++family)
    {
        const auto name = resultNames[family];
        type(name, "counter", resultHelp[family]);
        for (std::size_t status = 0;
             status < snapshot.results[family].size();
             ++status)
            output.append(name)
                .append(labels)
                .append(",status=\"")
                .append(std::to_string(status))
                .append("\"} ")
                .append(
                    std::to_string(snapshot.results[family][status])
                )
                .append("\n");
    }
    for (std::size_t index = 0; index < gaugeNames.size(); ++index)
        if (snapshot.gaugeSet[index])
        {
            type(gaugeNames[index], "gauge", gaugeHelp[index]);
            sample(
                gaugeNames[index],
                std::to_string(snapshot.gauges[index])
            );
        }
    type(
        "arena_metrics_saturated",
        "gauge",
        "Whether metric arithmetic overflow was detected."
    );
    sample("arena_metrics_saturated", snapshot.saturated ? "1" : "0");
    type(
        "arena_metrics_invalid_samples_total",
        "counter",
        "Rejected samples with unknown status or gauge."
    );
    sample(
        "arena_metrics_invalid_samples_total",
        std::to_string(snapshot.invalidSamples)
    );
    if (output.size() > 16384)
        throw std::length_error(
            "metrics exposition exceeded fixed bound"
        );
    return output;
}
} // namespace arena::metrics
