#include "net/RoomInputLog.h"

#include <algorithm>
#include <array>
#include <sstream>
#include <string>
#include <thread>

#include <gtest/gtest.h>

#include "../../../services/gateway/app/StartupLimits.h"

namespace
{
using namespace service::gateway;
using namespace std::chrono_literals;
namespace wire = arena::protocol;
const auto now = RoomInputLog::Clock::time_point{} + 10s;

TEST(RoomInputLog, FixedWindowBoundsOverloadPairsAndCountsEveryEnding)
{
    RoomInputLog log;
    std::uint64_t kept = 0;
    for (unsigned i = 0; i < 100000; ++i)
    {
        auto ticket = log.begin(now);
        kept += log.finish(
            ticket,
            wire::ERR_TOO_MANY_REQUESTS,
            RoomInputLog::Outcome::Reply,
            now
        );
    }
    auto counts = log.stats();
    EXPECT_EQ(kept, 2u);
    EXPECT_EQ(counts.started, 100000u);
    EXPECT_EQ(counts.ended, 100000u);
    EXPECT_EQ(counts.replied[5], 100000u);
    EXPECT_EQ(counts.retainedPairs, 2u);
    EXPECT_EQ(counts.suppressedPairs, 99998u);
    EXPECT_FALSE(counts.overflow);
    auto before = log.begin(now);
    EXPECT_FALSE(log.finish(
        before,
        wire::ERR_TOO_MANY_REQUESTS,
        RoomInputLog::Outcome::Reply,
        now - 1s
    ));
    auto next = log.begin(now + 1s);
    EXPECT_TRUE(log.finish(
        next,
        wire::ERR_TOO_MANY_REQUESTS,
        RoomInputLog::Outcome::Reply,
        now + 1s
    ));
}
TEST(RoomInputLog, OtherCodesAndCancelledEndingsRemainIndividual)
{
    RoomInputLog log;
    for (const auto code : RoomInputLog::codes)
        for (const auto outcome :
             {RoomInputLog::Outcome::Reply,
              RoomInputLog::Outcome::Cancelled})
        {
            auto ticket = log.begin(now);
            EXPECT_TRUE(log.finish(
                ticket,
                static_cast<wire::ErrorCode>(code),
                outcome,
                now
            ));
        }
    for (unsigned i = 0; i < 32; ++i)
    {
        auto ticket = log.begin(now);
        EXPECT_TRUE(log.finish(
            ticket,
            wire::ERR_INTERNAL,
            RoomInputLog::Outcome::Reply,
            now
        ));
    }
    const auto counts = log.stats();
    EXPECT_EQ(counts.started, 52u);
    EXPECT_EQ(counts.ended, 52u);
    EXPECT_EQ(counts.retainedPairs, 52u);
    EXPECT_EQ(counts.suppressedPairs, 0u);
    for (std::size_t i = 0; i < RoomInputLog::codes.size(); ++i)
    {
        EXPECT_EQ(counts.replied[i], i == 9 ? 33u : 1u);
        EXPECT_EQ(counts.cancelled[i], 1u);
    }
}
TEST(RoomInputLog, ConcurrentOwnersShareOneFiniteSamplingBudget)
{
    RoomInputLog log;
    std::array<std::jthread, 4> threads;
    for (auto& thread : threads)
        thread = std::jthread(
            [&]
            {
                for (unsigned i = 0; i < 1000; ++i)
                {
                    auto ticket = log.begin(now);
                    log.finish(
                        ticket,
                        wire::ERR_TOO_MANY_REQUESTS,
                        RoomInputLog::Outcome::Reply,
                        now
                    );
                }
            }
        );
    for (auto& thread : threads)
        thread.join();
    const auto counts = log.stats();
    EXPECT_EQ(counts.started, 4000u);
    EXPECT_EQ(counts.ended, 4000u);
    EXPECT_EQ(counts.retainedPairs, 2u);
    EXPECT_EQ(counts.suppressedPairs, 3998u);
}
TEST(RoomInputLog, DrainedSummaryIsSingleBoundedCumulativeRecord)
{
    RoomInputLog log;
    for (unsigned i = 0; i < 17; ++i)
    {
        auto ticket = log.begin(now);
        log.finish(
            ticket,
            wire::ERR_TOO_MANY_REQUESTS,
            RoomInputLog::Outcome::Reply,
            now
        );
    }
    auto cancelled = log.begin(now);
    EXPECT_TRUE(log.finish(
        cancelled,
        wire::ERR_OK,
        RoomInputLog::Outcome::Cancelled,
        now
    ));
    std::ostringstream output;
    ASSERT_TRUE(log.closeAndWriteSummary(output));
    const auto record = output.str();
    RecordProperty("summary_json", record);
    RecordProperty("policy_state_bytes", sizeof(RoomInputLog));
    RecordProperty("ticket_bytes", sizeof(RoomInputLog::Ticket));
    EXPECT_LT(record.size(), 2048u);
    EXPECT_EQ(std::count(record.begin(), record.end(), '\n'), 1);
    EXPECT_NE(
        record.find("\"started\":18,\"ended\":18,\"pending\":0"),
        std::string::npos
    );
    EXPECT_NE(
        record.find("\"retained_pairs\":3,\"suppressed_pairs\":15"),
        std::string::npos
    );
    EXPECT_NE(record.find("\"drained\":true"), std::string::npos);
    EXPECT_NE(record.find("\"1005\":17"), std::string::npos);
    EXPECT_TRUE(log.stats().drained());
    EXPECT_FALSE(log.closeAndWriteSummary(output));
    EXPECT_EQ(output.str(), record);
}
TEST(RoomInputLogConfiguration, OnlyCanonicalOptInEnablesAggregation)
{
    EXPECT_FALSE(app::roomInputLogAggregation(
        [](const char*) -> const char* { return nullptr; }
    ));
    EXPECT_FALSE(app::roomInputLogAggregation([](const char*)
                                              { return "0"; }));
    EXPECT_TRUE(app::roomInputLogAggregation([](const char*)
                                             { return "1"; }));
    for (const auto text : {"", "01", "true", " 1", "1x", "2"})
        EXPECT_THROW(
            app::roomInputLogAggregation([&](const char*)
                                         { return text; }),
            std::invalid_argument
        );
}
} // namespace
