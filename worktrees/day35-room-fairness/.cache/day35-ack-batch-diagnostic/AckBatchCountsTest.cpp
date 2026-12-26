#include "lobby/LobbyAuthority.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <functional>
#include <limits>
#include <memory>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "AckBatchCounts.private.h"

namespace
{
namespace diag = ack_batch_diag;
using namespace std::chrono_literals;
using Authority = service::lobby::LobbyAuthority;
using Commit = std::
    expected<Authority::CommitReply, Authority::Error>;
std::string hex(std::string_view value)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string result;
    result.reserve(value.size() * 2);
    for (unsigned char byte : value)
    {
        result += digits[byte >> 4];
        result += digits[byte & 15];
    }
    return result;
}
struct File
{
    std::unique_ptr<FILE, decltype(&std::fclose)> value{
        std::tmpfile(), &std::fclose};
    int fd() const
    {
        return value ? ::fileno(value.get()) : -1;
    }
    std::string read()
    {
        if (!value)
            return {};
        if (std::fseek(value.get(), 0, SEEK_END) != 0)
            throw std::runtime_error("seek failed");
        const auto size = std::ftell(value.get());
        if (size < 0 || std::fseek(value.get(), 0, SEEK_SET) != 0)
            throw std::runtime_error("tell failed");
        std::string result(static_cast<std::size_t>(size), '\0');
        if (!result.empty() && std::fread(
                                   result.data(),
                                   1,
                                   result.size(),
                                   value.get()
                               ) != result.size())
            throw std::runtime_error("read failed");
        return result;
    }
};
template <class Counter>
std::string formatted(const Counter& counts, std::string_view kind)
{
    diag::Buffer buffer;
    counts.format(buffer, kind, "UNIT_FORMAT_ONLY");
    if (buffer.failed)
        throw std::runtime_error("bounded format failed");
    return {buffer.bytes.data(), buffer.used};
}
bool pump(
    boost::asio::io_context& io,
    const std::function<bool()>& predicate,
    std::chrono::milliseconds budget = 2s
)
{
    const auto end = Authority::Clock::now() + budget;
    while (Authority::Clock::now() < end)
    {
        io.restart();
        io.run_for(2ms);
        if (predicate())
            return true;
    }
    return predicate();
}
struct OracleBundle
{
    boost::asio::io_context io;
    std::unique_ptr<Authority> owner;
    std::array<std::optional<Commit>, 4> replies;
    bool cancelledMutationRan{false}, throwingMutationRan{false};
};
struct Cleanup
{
    std::unique_ptr<OracleBundle>& bundle;
    bool& preserveDirectory;
    ~Cleanup()
    {
        if (!bundle || !bundle->owner)
            return;
        bundle->owner->stop();
        const bool closed = pump(
            bundle->io,
            [&] { return bundle->owner->stats().stopped; },
            4s
        );
        EXPECT_TRUE(closed)
            << "actual Authority physical stop did not finish";
        if (!closed)
        {
            // Preserve the executor and callback borrows on a failing
            // process path.
            preserveDirectory = true;
            (void)bundle.release();
        }
    }
};
struct Directory
{
    std::filesystem::path path;
    bool preserve{false};
    Directory()
    {
        std::array<char, 64> pattern{};
        const std::string name = "/tmp/arena-ack-batch-test-XXXXXX";
        std::copy(name.begin(), name.end(), pattern.begin());
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error("mkdtemp failed");
        path = pattern.data();
    }
    ~Directory()
    {
        if (!preserve)
        {
            std::error_code error;
            std::filesystem::remove_all(path, error);
        }
    }
};
} // namespace

TEST(
    AckBatchHeader,
    EveryRightClosedBinBoundaryAndOverflowRemainDistinct
)
{
    using Pair = std::pair<std::uint64_t, std::size_t>;
    const std::array cases{
        Pair{0, 0},
        Pair{1, 1},
        Pair{2, 2},
        Pair{3, 3},
        Pair{4, 3},
        Pair{5, 4},
        Pair{8, 4},
        Pair{9, 5},
        Pair{16, 5},
        Pair{17, 6},
        Pair{32, 6},
        Pair{33, 7},
        Pair{64, 7},
        Pair{65, 8},
        Pair{128, 8},
        Pair{129, 9},
        Pair{256, 9},
        Pair{257, 10},
        Pair{512, 10},
        Pair{513, 11},
        Pair{1024, 11},
        Pair{1025, 12},
        Pair{2048, 12},
        Pair{2049, 13},
        Pair{4096, 13},
        Pair{4097, 14},
        Pair{8192, 14},
        Pair{8193, 15},
        Pair{16384, 15},
        Pair{16385, 16},
        Pair{32768, 16},
        Pair{32769, 17},
        Pair{65536, 17},
        Pair{65537, 18},
        Pair{std::numeric_limits<std::uint64_t>::max(), 18}};
    for (const auto& [value, expected] : cases)
        EXPECT_EQ(diag::bin(value), expected) << value;
}

TEST(
    AckBatchHeader,
    SuccessfulRowsKeepIndependentClassAndBusinessTotals
)
{
    diag::Ah ah;
    ah.ack(0, 0, 0);
    ah.ack(1, 3, 65, 1, 2);
    ah.ack(2, 2, 1, 0, 1);
    ah.ack(3, 65537, std::numeric_limits<std::uint64_t>::max(), 3, 4);
    EXPECT_EQ(ah.rows[0][0], 1u);
    EXPECT_EQ(ah.rows[0][19], 1u);
    EXPECT_EQ(ah.rows[1][3], 1u);
    EXPECT_EQ(ah.rows[1][19 + 8], 1u);
    EXPECT_EQ(ah.rows[1][38], 3u);
    EXPECT_EQ(ah.rows[1][39], 65u);
    EXPECT_EQ(ah.rows[1][40], 1u);
    EXPECT_EQ(ah.rows[1][41], 2u);
    for (const auto& row : ah.rows)
    {
        EXPECT_EQ(
            std::accumulate(
                row.begin(),
                row.begin() + 19,
                std::uint64_t{}
            ),
            1u
        );
        EXPECT_EQ(
            std::accumulate(
                row.begin() + 19,
                row.begin() + 38,
                std::uint64_t{}
            ),
            1u
        );
    }
    diag::Co co;
    co.ack(0, 64, 7);
    co.ack(1, 2, 0);
    EXPECT_EQ(co.rows[0][7], 1u);
    EXPECT_EQ(co.rows[0][19], 64u);
    EXPECT_EQ(co.rows[0][20], 7u);
    EXPECT_EQ(co.rows[1][2], 1u);
    diag::Worker worker;
    const std::array<std::string_view, 6> methods{
        "room.create",
        "room.stage",
        "room.activate",
        "room.freeze",
        "room.retire",
        "room.execute"};
    for (std::size_t row = 0; row != methods.size(); ++row)
    {
        EXPECT_EQ(diag::workerMethod(methods[row]), row);
        worker.ack(row, 1, row);
        EXPECT_EQ(worker.rows[row][1], 1u);
    }
    EXPECT_EQ(diag::workerMethod("room.execute.extra"), 7u);
    EXPECT_EQ(diag::workerMethod(""), 7u);
    RecordProperty("ah_footer_hex", hex(formatted(ah, "AH")));
    RecordProperty("co_footer_hex", hex(formatted(co, "CO")));
    RecordProperty(
        "worker_footer_hex",
        hex(formatted(worker, "WORKER"))
    );
}

TEST(
    AckBatchHeader, SaturationAndInvalidRowsAreExplicitWithoutWrapping
)
{
    const auto max = std::numeric_limits<std::uint64_t>::max();
    diag::Co co;
    std::uint64_t total = max - 1;
    co.add(total, 1);
    EXPECT_EQ(total, max);
    EXPECT_EQ(co.header.flags, 0u);
    co.add(total, 1);
    EXPECT_EQ(total, max);
    EXPECT_NE(co.header.flags & diag::Saturated, 0u);
    co.rows[0][1] = max;
    co.rows[0][19] = max;
    co.ack(0, 1, 1);
    EXPECT_EQ(co.rows[0][1], max);
    EXPECT_EQ(co.rows[0][19], max);
    const auto before = co.rows;
    co.ack(2, 1, 1);
    EXPECT_EQ(co.rows, before);
    EXPECT_NE(co.header.flags & diag::Incomplete, 0u);
    struct RestoreSequence
    {
        std::uint64_t before = diag::sequence.exchange(
            std::numeric_limits<std::uint64_t>::max()
        );
        ~RestoreSequence()
        {
            diag::sequence.store(before);
        }
    } restore;
    diag::Header exhausted;
    EXPECT_EQ(exhausted.instance, 0u);
    EXPECT_NE(exhausted.flags & diag::IdentityExhausted, 0u);
}

TEST(AckBatchHeader, OneDrainedFooterIsFiniteAndNeverWrittenTwice)
{
    File output;
    ASSERT_NE(output.fd(), -1);
    diag::Co co;
    co.ack(0, 2, 3);
    co.dump("CO", "UNIT_DRAINED", output.fd());
    const auto first = output.read();
    EXPECT_TRUE(co.header.dumped);
    EXPECT_EQ(co.header.flags, 0u);
    EXPECT_GE(co.header.end, co.header.begin);
    EXPECT_GT(first.size(), 0u);
    EXPECT_LE(first.size(), 4096u);
    EXPECT_EQ(std::count(first.begin(), first.end(), '\n'), 1);
    const auto end = co.header.end;
    co.dump("CO", "UNIT_DRAINED", output.fd());
    EXPECT_EQ(output.read(), first);
    EXPECT_EQ(co.header.end, end);
    RecordProperty("drained_footer_hex", hex(first));
}

TEST(
    AckBatchHeader,
    FormatterAndBrokenSinkReportFiniteIncompleteOutputOnce
)
{
    diag::Ah maximum;
    for (auto& row : maximum.rows)
        row.fill(std::numeric_limits<std::uint64_t>::max());
    File largest;
    ASSERT_NE(largest.fd(), -1);
    maximum.dump("AH", "UNIT_MAXIMUM_FORMAT", largest.fd());
    const auto largestText = largest.read();
    EXPECT_EQ(maximum.header.flags, 0u);
    EXPECT_GT(largestText.size(), 0u);
    EXPECT_LE(largestText.size(), 4096u);
    RecordProperty("maximum_format_footer_hex", hex(largestText));
    diag::Co broken;
    broken.dump("CO", "UNIT_DRAINED", -1);
    EXPECT_TRUE(broken.header.dumped);
    EXPECT_NE(broken.header.flags & diag::WriteFailed, 0u);
    File restored;
    ASSERT_NE(restored.fd(), -1);
    broken.dump("CO", "UNIT_DRAINED", restored.fd());
    EXPECT_TRUE(restored.read().empty());
    diag::Ah truncated;
    File gap;
    ASSERT_NE(gap.fd(), -1);
    truncated.dump("AH", std::string(4097, 'X'), gap.fd());
    const auto text = gap.read();
    EXPECT_TRUE(truncated.header.dumped);
    EXPECT_NE(truncated.header.flags & diag::Truncated, 0u);
    EXPECT_TRUE(text.starts_with("[ACK-BATCH-DIAG-GAP] "));
    EXPECT_LE(text.size(), 128u);
    EXPECT_EQ(std::count(text.begin(), text.end(), '\n'), 1);
    EXPECT_EQ(text.find("[ACK-BATCH-DIAG] "), std::string::npos);
    truncated.dump("AH", "UNIT_DRAINED", gap.fd());
    EXPECT_EQ(gap.read(), text);
    RecordProperty("gap_line_hex", hex(text));
}

TEST(
    AckBatchOracle,
    ActualAuthorityCommittedCountsOnlySuccessfulWalAcks
)
{
    Directory directory;
    auto bundle = std::make_unique<OracleBundle>();
    Cleanup cleanup{bundle, directory.preserve};
    Authority::Config config;
    config.journal.directory = directory.path;
    config.bootId = "ack-batch-ordinary-boot";
    config.autoTicks = false;
    config.wallNow = [] { return std::int64_t{1700000000}; };
    bundle->owner = std::make_unique<Authority>(
        bundle->io.get_executor(),
        config
    );
    ASSERT_TRUE(pump(
        bundle->io,
        [&] { return bundle->owner->stats().initialized; }
    ));
    ASSERT_TRUE(bundle->owner->stats().ready);
    const auto initial = bundle->owner->stats().committed;
    const auto pong = [](auto&, auto capture)
    {
        arena::protocol::Envelope reply;
        reply.set_msg_id(arena::protocol::MSG_PONG);
        reply.mutable_pong();
        capture(std::move(reply));
    };
    for (std::size_t index = 0; index != 2; ++index)
    {
        auto admitted = bundle->owner->submit(
            pong,
            Authority::Clock::now() + 1s,
            [state = bundle.get(), index](Commit reply)
            { state->replies[index] = std::move(reply); }
        );
        ASSERT_TRUE(admitted);
        ASSERT_TRUE(pump(
            bundle->io,
            [&] { return bundle->replies[index].has_value(); }
        ));
        ASSERT_TRUE(*bundle->replies[index]);
    }
    EXPECT_EQ(bundle->owner->stats().committed, initial + 2);
    auto cancelled = bundle->owner->submit(
        [state = bundle.get()](auto&, auto)
        { state->cancelledMutationRan = true; },
        Authority::Clock::now() + 1s,
        [state = bundle.get()](Commit reply)
        { state->replies[2] = std::move(reply); }
    );
    ASSERT_TRUE(cancelled);
    (*cancelled)();
    ASSERT_TRUE(pump(
        bundle->io,
        [&] { return bundle->replies[2].has_value(); }
    ));
    ASSERT_FALSE(*bundle->replies[2]);
    EXPECT_EQ(
        bundle->replies[2]->error(),
        Authority::Error::Cancelled
    );
    EXPECT_FALSE(bundle->cancelledMutationRan);
    auto invalid = bundle->owner->submit(
        [state = bundle.get()](auto&, auto)
        {
            state->throwingMutationRan = true;
            throw std::runtime_error("ordinary invalid mutation");
        },
        Authority::Clock::now() + 1s,
        [state = bundle.get()](Commit reply)
        { state->replies[3] = std::move(reply); }
    );
    ASSERT_TRUE(invalid);
    ASSERT_TRUE(pump(
        bundle->io,
        [&] { return bundle->replies[3].has_value(); }
    ));
    ASSERT_FALSE(*bundle->replies[3]);
    EXPECT_EQ(
        bundle->replies[3]->error(),
        Authority::Error::InvalidState
    );
    EXPECT_TRUE(bundle->throwingMutationRan);
    EXPECT_EQ(bundle->owner->stats().committed, initial + 2);
    bundle->owner->stop();
    ASSERT_TRUE(pump(
        bundle->io,
        [&] { return bundle->owner->stats().stopped; }
    ));
    const auto final = bundle->owner->stats();
    EXPECT_TRUE(final.journal.closed);
    EXPECT_EQ(final.pending, 0u);
    EXPECT_EQ(final.roomPending, 0u);
    EXPECT_EQ(final.committed, initial + 2);
    RecordProperty(
        "authority_initial_committed",
        std::to_string(initial)
    );
    RecordProperty("authority_successful_serial_submissions", "2");
    RecordProperty(
        "authority_stats_committed_total",
        std::to_string(final.committed)
    );
    RecordProperty("authority_physical_closed", "1");
}
