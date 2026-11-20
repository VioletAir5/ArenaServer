#include "metrics/Registry.h"

#include <array>
#include <cstdint>
#include <limits>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>

#include <gtest/gtest.h>

namespace
{
using namespace arena::metrics;
using Samples = std::map<std::string, std::string>;

Samples parse(const std::string& text)
{
    Samples samples;
    std::istringstream input(text);
    for (std::string line; std::getline(input, line);)
    {
        if (line.empty() || line.front() == '#')
            continue;
        const auto space = line.rfind(' ');
        if (space == std::string::npos ||
            !samples
                 .emplace(
                     line.substr(0, space),
                     line.substr(space + 1)
                 )
                 .second)
            throw std::runtime_error(
                "invalid or duplicate metric sample"
            );
    }
    return samples;
}

std::string key(std::string_view name, std::string_view extra = {})
{
    return std::string(name) + "{service=\"lobby\"" +
           std::string(extra) + "}";
}

std::uint64_t count(const Samples& samples, const std::string& name)
{
    return std::stoull(samples.at(name));
}

std::string hex(std::string_view bytes)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string result;
    result.reserve(bytes.size() * 2);
    for (const unsigned char byte : bytes)
    {
        result.push_back(digits[byte >> 4]);
        result.push_back(digits[byte & 15]);
    }
    return result;
}
} // namespace

TEST(ServiceMetrics, ZeroShapeAndGaugesHaveFixedCardinality)
{
    Registry registry(Service::Lobby);
    const auto empty = registry.expose();
    auto samples = parse(empty);
    EXPECT_EQ(samples.size(), 73U);
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_duration_seconds_count")
        ),
        0U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_client_duration_seconds_count")
        ),
        0U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_tick_durable_ack_lag_seconds_count")
        ),
        0U
    );
    EXPECT_EQ(
        samples.at(key("arena_rpc_server_duration_seconds_sum")),
        "0.000000000"
    );
    EXPECT_FALSE(samples.contains(key("arena_queue_depth")));
    EXPECT_EQ(registry.expose(), empty);
    for (unsigned index = 0; index < 8; ++index)
        registry.setGauge(static_cast<Gauge>(index), index);
    const auto output = registry.expose();
    samples = parse(output);
    EXPECT_EQ(samples.size(), 81U);
    EXPECT_EQ(count(samples, key("arena_rpc_active")), 0U);
    EXPECT_EQ(count(samples, key("arena_workers_capacity")), 7U);
    EXPECT_EQ(output.find("player_id"), std::string::npos);
    EXPECT_EQ(output.find("room_id"), std::string::npos);
    EXPECT_EQ(output.find("request_id"), std::string::npos);
    EXPECT_EQ(output.find("trace_id"), std::string::npos);
    const std::array<std::string_view, 15> families{
        "arena_rpc_server_duration_seconds",
        "arena_rpc_client_duration_seconds",
        "arena_tick_durable_ack_lag_seconds",
        "arena_rpc_server_results_total",
        "arena_rpc_client_results_total",
        "arena_rpc_active",
        "arena_rpc_peers",
        "arena_queue_depth",
        "arena_queue_capacity",
        "arena_data_queue_depth",
        "arena_control_queue_depth",
        "arena_workers_busy",
        "arena_workers_capacity",
        "arena_metrics_saturated",
        "arena_metrics_invalid_samples_total"};
    for (const auto family : families)
    {
        const auto help = output.find(
            "# HELP " + std::string(family) + " "
        );
        const auto type = output.find(
            "# TYPE " + std::string(family) + " "
        );
        ASSERT_NE(help, std::string::npos);
        ASSERT_NE(type, std::string::npos);
        EXPECT_LT(help, type);
    }
    EXPECT_LT(output.size(), 16384U);
    EXPECT_EQ(registry.expose(), output);
    EXPECT_THROW(
        Registry(static_cast<Service>(5)),
        std::invalid_argument
    );
    ::testing::Test::RecordProperty("zero_metrics_hex", hex(empty));
    ::testing::Test::RecordProperty("gauge_metrics_hex", hex(output));
}

TEST(
    ServiceMetrics,
    EveryFiniteBoundaryIsInclusiveAtNanosecondPrecision
)
{
    const std::array<std::uint64_t, 12> nanos{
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
    const std::array<std::string_view, 12> labels{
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
        "10"};
    const std::array<std::string_view, 3> names{
        "arena_rpc_server_duration_seconds",
        "arena_rpc_client_duration_seconds",
        "arena_tick_durable_ack_lag_seconds"};
    for (unsigned family = 0; family < names.size(); ++family)
        for (unsigned boundary = 0; boundary < nanos.size();
             ++boundary)
        {
            Registry registry(Service::Lobby);
            for (const auto value :
                 {nanos[boundary] - 1,
                  nanos[boundary],
                  nanos[boundary] + 1})
            {
                if (family == 0)
                    registry.recordRpcServer(0, value);
                else if (family == 1)
                    registry.recordRpcClient(0, value);
                else
                    registry.recordTickAck(value);
            }
            const auto samples = parse(registry.expose());
            const auto name = std::string(names[family]);
            EXPECT_EQ(
                count(
                    samples,
                    key(name + "_bucket",
                        ",le=\"" + std::string(labels[boundary]) +
                            "\"")
                ),
                2U
            );
            EXPECT_EQ(
                count(samples, key(name + "_bucket", ",le=\"+Inf\"")),
                3U
            );
            EXPECT_EQ(count(samples, key(name + "_count")), 3U);
            if (boundary)
                EXPECT_EQ(
                    count(
                        samples,
                        key(name + "_bucket",
                            ",le=\"" +
                                std::string(labels[boundary - 1]) +
                                "\"")
                    ),
                    0U
                );
        }
}

TEST(ServiceMetrics, SloThresholdsHaveExactBucketAndSumWitnesses)
{
    Registry registry(Service::Lobby);
    registry.recordRpcServer(0, 99'999'999);
    registry.recordRpcServer(1, 100'000'000);
    registry.recordRpcServer(2, 100'000'001);
    registry.recordRpcClient(3, 199'999'999);
    registry.recordRpcClient(4, 200'000'000);
    registry.recordRpcClient(5, 200'000'001);
    registry.recordTickAck(9'999'999);
    registry.recordTickAck(10'000'000);
    registry.recordTickAck(10'000'001);
    const auto output = registry.expose();
    const auto samples = parse(output);
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_duration_seconds_bucket",
                ",le=\"0.1\"")
        ),
        2U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_client_duration_seconds_bucket",
                ",le=\"0.2\"")
        ),
        2U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_tick_durable_ack_lag_seconds_bucket",
                ",le=\"0.01\"")
        ),
        2U
    );
    EXPECT_EQ(
        samples.at(key("arena_rpc_server_duration_seconds_sum")),
        "0.300000000"
    );
    EXPECT_EQ(
        samples.at(key("arena_rpc_client_duration_seconds_sum")),
        "0.600000000"
    );
    EXPECT_EQ(
        samples.at(key("arena_tick_durable_ack_lag_seconds_sum")),
        "0.030000000"
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_results_total", ",status=\"1\"")
        ),
        1U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_client_results_total", ",status=\"4\"")
        ),
        1U
    );
    ::testing::Test::RecordProperty("slo_metrics_hex", hex(output));
}

TEST(ServiceMetrics, AllStatusesStayFixedAndInvalidSamplesAreSeparate)
{
    Registry registry(Service::Lobby);
    for (unsigned status = 0; status < 13; ++status)
    {
        registry.recordRpcServer(status, 1);
        registry.recordRpcClient(status, 2);
    }
    registry.recordRpcServer(13, 1);
    registry.recordRpcClient(
        std::numeric_limits<std::uint32_t>::max(),
        1
    );
    registry.setGauge(static_cast<Gauge>(8), 1);
    const auto output = registry.expose();
    const auto samples = parse(output);
    EXPECT_EQ(samples.size(), 73U);
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_duration_seconds_count")
        ),
        13U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_client_duration_seconds_count")
        ),
        13U
    );
    EXPECT_EQ(
        count(samples, key("arena_metrics_invalid_samples_total")),
        3U
    );
    EXPECT_EQ(count(samples, key("arena_metrics_saturated")), 0U);
    for (unsigned status = 0; status < 13; ++status)
    {
        const auto label = ",status=\"" + std::to_string(status) +
                           "\"";
        EXPECT_EQ(
            count(
                samples,
                key("arena_rpc_server_results_total", label)
            ),
            1U
        );
        EXPECT_EQ(
            count(
                samples,
                key("arena_rpc_client_results_total", label)
            ),
            1U
        );
    }
    ::testing::Test::RecordProperty(
        "status_metrics_hex",
        hex(output)
    );
}

TEST(
    ServiceMetrics, OverflowRejectsWholeSampleWithoutCorruptingTotals
)
{
    Registry registry(Service::Lobby);
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    registry.recordRpcServer(0, maximum);
    registry.recordRpcServer(1, 1);
    registry.recordRpcServer(2, 0);
    registry.recordTickAck(maximum);
    registry.recordTickAck(1);
    registry.setGauge(Gauge::QueueCapacity, maximum);
    const auto output = registry.expose();
    const auto samples = parse(output);
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_duration_seconds_count")
        ),
        2U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_duration_seconds_bucket",
                ",le=\"+Inf\"")
        ),
        2U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_results_total", ",status=\"0\"")
        ),
        1U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_results_total", ",status=\"1\"")
        ),
        0U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_rpc_server_results_total", ",status=\"2\"")
        ),
        1U
    );
    EXPECT_EQ(
        count(
            samples,
            key("arena_tick_durable_ack_lag_seconds_count")
        ),
        1U
    );
    EXPECT_EQ(
        samples.at(key("arena_rpc_server_duration_seconds_sum")),
        "18446744073.709551615"
    );
    EXPECT_EQ(
        samples.at(key("arena_tick_durable_ack_lag_seconds_sum")),
        "18446744073.709551615"
    );
    EXPECT_EQ(count(samples, key("arena_queue_capacity")), maximum);
    EXPECT_EQ(count(samples, key("arena_metrics_saturated")), 1U);
    EXPECT_EQ(
        count(samples, key("arena_metrics_invalid_samples_total")),
        0U
    );
    EXPECT_EQ(registry.expose(), output);
    EXPECT_LT(output.size(), 16384U);
    ::testing::Test::RecordProperty(
        "overflow_metrics_hex",
        hex(output)
    );
}

TEST(ServiceMetrics, ConcurrentScrapesKeepEachSnapshotCoherent)
{
    Registry registry(Service::Lobby);
    std::jthread writer(
        [&]
        {
            for (unsigned index = 0; index < 1000; ++index)
                registry.recordRpcServer(index % 13, 1'000'000);
        }
    );
    for (unsigned pass = 0; pass < 100; ++pass)
    {
        const auto samples = parse(registry.expose());
        std::uint64_t results = 0;
        for (unsigned status = 0; status < 13; ++status)
            results += count(
                samples,
                key("arena_rpc_server_results_total",
                    ",status=\"" + std::to_string(status) + "\"")
            );
        EXPECT_EQ(
            results,
            count(
                samples,
                key("arena_rpc_server_duration_seconds_count")
            )
        );
        EXPECT_EQ(
            results,
            count(
                samples,
                key("arena_rpc_server_duration_seconds_bucket",
                    ",le=\"+Inf\"")
            )
        );
    }
    writer.join();
    const auto final = parse(registry.expose());
    EXPECT_EQ(
        count(final, key("arena_rpc_server_duration_seconds_count")),
        1000U
    );
    EXPECT_EQ(
        final.at(key("arena_rpc_server_duration_seconds_sum")),
        "1.000000000"
    );
}
