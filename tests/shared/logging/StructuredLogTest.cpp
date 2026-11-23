#include "logging/StructuredLog.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <future>
#include <limits>
#include <memory>
#include <mutex>
#include <optional>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

namespace
{
using namespace arena::logging;

template <class T>
concept HasRawPlayer = requires(T value)
{
    value.playerId;
};
template <class T>
concept HasToken = requires(T value)
{
    value.token;
};
template <class T>
concept HasMessage = requires(T value)
{
    value.message;
};
template <class T>
concept HasMethod = requires(T value)
{
    value.method;
};
static_assert(!HasRawPlayer<TypedEvent> && !HasToken<TypedEvent> && !HasMessage<TypedEvent> && !HasMethod<TypedEvent>);
static_assert(!std::is_constructible_v<TraceId, std::string_view>);
static_assert(!std::is_constructible_v<PlayerHash, std::string_view>);
static_assert(!std::is_assignable_v<
              std::optional<PlayerHash>&,
              std::string_view>);

TypedEvent event(std::uint64_t request = 17, std::uint32_t status = 0)
{
    TypedEvent result;
    result.requestId = request;
    result.rpcRequestId = request + 1;
    auto trace = makeTraceId(
        0x1122334455667788ULL,
        0x8877665544332211ULL,
        request
    );
    if (!trace)
        throw std::runtime_error("test trace construction failed");
    result.trace = *trace;
    result.status = status;
    result.timestampUnixMs = 1700000000123ULL;
    result.durationNs = 1234567;
    return result;
}
TEST(StructuredLogTest, LobbyChatAuditEncodesOnlyTypedMetadata)
{
    const std::array<unsigned char, 32> key{1};
    const PlayerHasher hasher(key);
    auto input = event();
    input.kind = Kind::ChatAudit;
    input.operation = Operation::Connection;
    input.playerHash = hasher.hash(12345678).value();
    const auto recipient = hasher.hash(87654321).value();
    input.chatAudit = ChatAuditDetails{23, 0, recipient, true, 1};
    const auto record = encode(Service::Lobby, input);
    ASSERT_TRUE(record);
    const auto json = record->view();
    EXPECT_NE(
        json.find("\"event\":\"chat_audit\""),
        std::string_view::npos
    );
    EXPECT_NE(
        json.find("\"chat_event_id\":23"),
        std::string_view::npos
    );
    EXPECT_NE(
        json.find("\"chat_scope\":\"direct\""),
        std::string_view::npos
    );
    EXPECT_NE(json.find(recipient.view()), std::string_view::npos);
    EXPECT_EQ(json.find("87654321"), std::string_view::npos);
    EXPECT_EQ(json.find("\"body\""), std::string_view::npos);
    EXPECT_FALSE(encode(Service::Gateway, input));
}

std::string hex(std::string_view bytes)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string result;
    result.reserve(bytes.size() * 2);
    for (const unsigned char c : bytes)
    {
        result.push_back(digits[c >> 4]);
        result.push_back(digits[c & 15]);
    }
    return result;
}
void record(std::string_view name, std::string_view value)
{
    ::testing::Test::RecordProperty(std::string(name), hex(value));
}
void conserved(const Stats& stats)
{
    EXPECT_FALSE(stats.counterOverflow);
    EXPECT_EQ(
        stats.seen,
        stats.emitted + stats.suppressed + stats.dropped +
            stats.pending
    );
    for (const auto& code : stats.codes)
        EXPECT_EQ(
            code.seen,
            code.emitted + code.suppressed + code.dropped +
                code.pending
        );
}
StructuredLog::Write appendTo(std::string& target)
{
    return [&target](std::string_view data)
    {
        target.append(data);
        return WriteResult{data.size(), WriteState::Progress};
    };
}
} // namespace

TEST(
    StructuredLogCatalog, PublicResultKeepsBothIdDomainsAndExactError
)
{
    auto value = event(7, 5);
    value.kind = Kind::PublicResult;
    value.operation = Operation::Connection;
    value.rpcRequestId = 0;
    value.publicResponse = PublicResponse{29, 12, 1004};
    const auto encoded = encode(Service::Gateway, value);
    ASSERT_TRUE(encoded);
    EXPECT_NE(
        encoded->view().find("\"public_request_id\":29"),
        std::string_view::npos
    );
    EXPECT_NE(
        encoded->view().find("\"public_message_id\":12"),
        std::string_view::npos
    );
    EXPECT_NE(
        encoded->view().find("\"public_error_code\":1004"),
        std::string_view::npos
    );
    EXPECT_FALSE(encode(Service::Lobby, value));
    record("public_result_ndjson_hex", encoded->view());
}

TEST(
    StructuredLogCatalog,
    CoversAllWireStatusesWithoutInventingAutomaticRetries
)
{
    const std::array names{
        "OK",
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "UNAVAILABLE",
        "OVERLOADED",
        "DEADLINE_EXCEEDED",
        "CANCELLED",
        "CONFLICT",
        "INTERNAL",
        "OUTCOME_UNKNOWN",
        "UNAUTHENTICATED",
        "INCOMPATIBLE_VERSION",
        "CALL_CYCLE"};
    const std::array levels{
        Severity::Info,
        Severity::Warning,
        Severity::Info,
        Severity::Warning,
        Severity::Warning,
        Severity::Warning,
        Severity::Info,
        Severity::Warning,
        Severity::Error,
        Severity::Critical,
        Severity::Warning,
        Severity::Error,
        Severity::Error};
    ASSERT_EQ(names.size(), rpcStatusCount);
    for (std::uint32_t code = 0; code < names.size(); ++code)
    {
        const auto description = describeRpcStatus(code);
        ASSERT_TRUE(description) << code;
        EXPECT_EQ(description->name, names[code]);
        EXPECT_EQ(description->severity, levels[code]);
        const bool never = code == 0 || code == 9 || code == 11 ||
                           code == 12;
        EXPECT_EQ(
            description->retryability,
            never ? Retryability::Never : Retryability::ExplicitOnly
        );
        EXPECT_EQ(
            description->preserveFirst,
            code == 8 || code == 9 || code == 11 || code == 12
        );
        auto value = event(100 + code, code);
        value.retryableHint = true;
        auto encoded = encode(Service::Lobby, value);
        ASSERT_TRUE(encoded);
        record(
            "catalog_" + std::to_string(code) + "_json_hex",
            encoded->view()
        );
    }
    EXPECT_FALSE(describeRpcStatus(13));
    EXPECT_FALSE(
        describeRpcStatus(std::numeric_limits<std::uint32_t>::max())
    );
}

TEST(
    StructuredLogPrivacy,
    OpaquePlayerPseudonymsNeverExposeCanaryCredentialsOrRawPlayers
)
{
    const std::array<std::string, 3> secrets{
        "TOKEN_CANARY_37_012345678901234567890123",
        "postgresql://CANARY37:secret@localhost/db",
        "SIGNING_KEY_CANARY_37_012345678901234567"};
    constexpr std::uint64_t player = 18446744073709551557ULL;
    for (std::size_t n = 0; n < secrets.size(); ++n)
    {
        const auto& secret = secrets[n];
        PlayerHasher hasher(std::span(
            reinterpret_cast<const unsigned char*>(secret.data()),
            secret.size()
        ));
        const auto digest = hasher.hash(player),
                   repeated = hasher.hash(player),
                   other = hasher.hash(player - 1);
        ASSERT_TRUE(digest);
        ASSERT_TRUE(repeated);
        ASSERT_TRUE(other);
        EXPECT_EQ(digest->view(), repeated->view());
        EXPECT_NE(digest->view(), other->view());
        EXPECT_EQ(digest->view().size(), 64u);
        EXPECT_TRUE(std::all_of(
            digest->view().begin(),
            digest->view().end(),
            [](char c) {
                return (c >= '0' && c <= '9') ||
                       (c >= 'a' && c <= 'f');
            }
        ));
        auto value = event(700 + n);
        value.playerHash = *digest;
        const auto output = encode(Service::Gateway, value);
        ASSERT_TRUE(output);
        for (const auto& canary : secrets)
            EXPECT_EQ(
                output->view().find(canary),
                std::string_view::npos
            );
        EXPECT_EQ(
            output->view().find(std::to_string(player)),
            std::string_view::npos
        );
        record(
            "privacy_" + std::to_string(n) + "_json_hex",
            output->view()
        );
        record("privacy_" + std::to_string(n) + "_key_hex", secret);
        ::testing::Test::RecordProperty(
            "privacy_" + std::to_string(n) + "_player",
            std::to_string(player)
        );
    }
    PlayerHasher first(std::span(
        reinterpret_cast<const unsigned char*>(secrets[0].data()),
        secrets[0].size()
    ));
    PlayerHasher second(std::span(
        reinterpret_cast<const unsigned char*>(secrets[1].data()),
        secrets[1].size()
    ));
    ASSERT_TRUE(first.hash(player));
    ASSERT_TRUE(second.hash(player));
    EXPECT_NE(
        first.hash(player)->view(),
        second.hash(player)->view()
    );
    EXPECT_FALSE(first.hash(0));
    const std::array<unsigned char, 65> key{};
    EXPECT_ANY_THROW(PlayerHasher(std::span(key).first(31)));
    EXPECT_ANY_THROW((void)PlayerHasher(std::span{key}));
}

TEST(
    StructuredLogEncoding,
    TraceIdentityAndEveryUntrustedEnumAreValidated
)
{
    EXPECT_FALSE(makeTraceId(1, 2, 0));
    const auto a = makeTraceId(1, 2, 17),
               same = makeTraceId(1, 2, 17),
               nonce = makeTraceId(1, 3, 17),
               request = makeTraceId(1, 2, 18);
    ASSERT_TRUE(a && same && nonce && request);
    EXPECT_EQ(a->view(), same->view());
    EXPECT_NE(a->view(), nonce->view());
    EXPECT_NE(a->view(), request->view());
    auto value = event();
    value.requestId = 0;
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    ++value.requestId;
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    value.trace = TraceId{};
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    value.playerHash = PlayerHash{};
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    value.kind = static_cast<Kind>(999);
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    value.operation = static_cast<Operation>(999);
    EXPECT_FALSE(encode(Service::Gateway, value));
    value = event();
    value.status = 13;
    EXPECT_FALSE(encode(Service::Gateway, value));
    EXPECT_FALSE(encode(static_cast<Service>(999), event()));
    value = event(std::numeric_limits<std::uint64_t>::max());
    value.rpcRequestId = value.requestId;
    value.timestampUnixMs = value.durationNs = std::numeric_limits<
        std::uint64_t>::max();
    const auto boundary = encode(Service::Match, value);
    ASSERT_TRUE(boundary);
    EXPECT_LE(boundary->size, maxRecordBytes);
    record("numeric_boundary_json_hex", boundary->view());
}

TEST(
    StructuredLogEncoding,
    JsonStringRoundTripsControlsUnicodeAndBoundedSeededInputs
)
{
    std::vector<std::string> inputs{
        "",
        "quote\"slash\\line\nreturn\rtab\t",
        std::string("a\0b", 3),
        "\xe4\xb8\xad\xe6\x96\x87",
        "\xf0\x9f\x98\xba\xe2\x80\xa8",
        std::string(96, '\x01')};
    std::mt19937_64 random(0x37c0ffeeULL);
    for (unsigned n = 0; n < 64; ++n)
    {
        std::string input;
        const auto size = random() % 97;
        for (std::size_t i = 0; i < size; ++i)
            input.push_back(static_cast<char>(random() % 128));
        inputs.push_back(std::move(input));
    }
    for (std::size_t n = 0; n < inputs.size(); ++n)
    {
        const auto encoded = jsonString(inputs[n]);
        ASSERT_TRUE(encoded) << n;
        EXPECT_LE(encoded->size, maxRecordBytes);
        record(
            "escape_" + std::to_string(n) + "_input_hex",
            inputs[n]
        );
        record(
            "escape_" + std::to_string(n) + "_json_hex",
            encoded->view()
        );
    }
}

TEST(
    StructuredLogEncoding,
    JsonStringRejectsInvalidUtf8AndOversizedFields
)
{
    const std::array invalid{
        std::string("\x80", 1),
        std::string("\xc0\xaf", 2),
        std::string("\xe2\x82", 2),
        std::string("\xed\xa0\x80", 3),
        std::string("\xf4\x90\x80\x80", 4),
        std::string("\xf5\x80\x80\x80", 4)};
    for (const auto& value : invalid)
    {
        const auto result = jsonString(value);
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), EncodeError::InvalidUtf8);
    }
    const auto tooLarge = jsonString(std::string(97, 'x'));
    ASSERT_FALSE(tooLarge);
    EXPECT_EQ(tooLarge.error(), EncodeError::TooLarge);
}

TEST(
    StructuredLogQueue,
    FullQueueKeepsFinitePerCodeAccountingAndFirstCriticalRecords
)
{
    std::string output;
    StructuredLog log({Service::Room, 2, 1}, appendTo(output));
    EXPECT_EQ(log.emit(event(1)), EmitResult::Queued);
    EXPECT_EQ(log.emit(event(2)), EmitResult::Queued);
    EXPECT_EQ(log.emit(event(3)), EmitResult::Dropped);
    for (unsigned n = 0; n < 260; ++n)
        log.emit(event(1000 + n, n % rpcStatusCount));
    const auto full = log.stats();
    conserved(full);
    EXPECT_EQ(full.seen, 263u);
    EXPECT_EQ(full.pendingCritical, 4u);
    EXPECT_LE(full.pending, 6u);
    for (std::size_t n = 0; n < rpcStatusCount; ++n)
        EXPECT_EQ(full.codes[n].seen, 20u + (n == 0 ? 3u : 0u));
    const auto drained = log.drain(4096);
    EXPECT_FALSE(drained.failed);
    EXPECT_EQ(drained.records, 6u);
    const auto finished = log.stats();
    conserved(finished);
    EXPECT_EQ(finished.pending, 0u);
    EXPECT_EQ(finished.pendingCritical, 0u);
    EXPECT_EQ(finished.recordsWritten, 6u);
    EXPECT_EQ(std::count(output.begin(), output.end(), '\n'), 6);
    record("full_queue_ndjson_hex", output);
}

TEST(
    StructuredLogQueue,
    ValidRepetitionsSampleFirstAndEveryNthWithoutHidingInvalidAttempts
)
{
    std::string output;
    StructuredLog log({Service::Storage, 8, 3}, appendTo(output));
    auto invalid = event(1, 4);
    invalid.requestId = 0;
    EXPECT_EQ(log.emit(invalid), EmitResult::Invalid);
    const std::array expected{
        EmitResult::Queued,
        EmitResult::Suppressed,
        EmitResult::Queued,
        EmitResult::Suppressed,
        EmitResult::Suppressed,
        EmitResult::Queued};
    for (unsigned n = 0; n < expected.size(); ++n)
        EXPECT_EQ(log.emit(event(100 + n, 4)), expected[n]) << n;
    conserved(log.stats());
    EXPECT_EQ(log.stats().suppressed, 3u);
    EXPECT_EQ(log.stats().invalid, 1u);
    EXPECT_EQ(log.drain().records, 3u);
    EXPECT_EQ(log.stats().emitted, 3u);
    conserved(log.stats());
    record("sampled_ndjson_hex", output);
}

TEST(
    StructuredLogSink,
    PartialWritesAndWouldBlockResumeTheExactUnwrittenSuffix
)
{
    std::string output;
    std::size_t calls = 0;
    StructuredLog log(
        {Service::Auth, 1, 1},
        [&](std::string_view bytes)
        {
            ++calls;
            if (calls == 2)
                return WriteResult{0, WriteState::WouldBlock};
            const auto consumed = std::min<std::size_t>(
                7,
                bytes.size()
            );
            output.append(bytes.substr(0, consumed));
            return WriteResult{consumed, WriteState::Progress};
        }
    );
    const auto value = event();
    const auto encoded = encode(Service::Auth, value);
    ASSERT_TRUE(encoded);
    ASSERT_EQ(log.emit(value), EmitResult::Queued);
    EXPECT_EQ(log.drain(1).records, 0u);
    EXPECT_EQ(output.size(), 7u);
    EXPECT_TRUE(log.drain(64).stalled);
    EXPECT_EQ(calls, 2u);
    EXPECT_EQ(output.size(), 7u);
    EXPECT_EQ(log.stats().pending, 1u);
    EXPECT_EQ(log.stats().emitted, 0u);
    EXPECT_EQ(log.drain(4096).records, 1u);
    EXPECT_EQ(output, encoded->view());
    EXPECT_EQ(log.stats().recordsWritten, 1u);
    conserved(log.stats());
    record("partial_json_hex", output);
}

TEST(
    StructuredLogSink,
    ThrowsFailuresAndInvalidProgressRetainTheFirstCriticalUntilRecovery
)
{
    const std::string secret =
        "postgresql://SINK_EXCEPTION_CANARY37:secret@db/private";
    std::string output;
    unsigned mode = 0;
    StructuredLog log(
        {Service::Lobby, 1, 1},
        [&](std::string_view bytes) -> WriteResult
        {
            if (mode == 0)
                throw std::runtime_error(secret);
            if (mode == 1)
                return {0, WriteState::Failed};
            if (mode == 2)
                return {bytes.size() + 1, WriteState::Progress};
            output.append(bytes);
            return {bytes.size(), WriteState::Progress};
        }
    );
    auto ordinary = event(1);
    EXPECT_EQ(log.emit(ordinary), EmitResult::Queued);
    auto invalidCritical = event(2, 9);
    invalidCritical.requestId = 0;
    EXPECT_EQ(log.emit(invalidCritical), EmitResult::Invalid);
    const auto first = event(3, 9);
    EXPECT_EQ(log.emit(first), EmitResult::Queued);
    for (unsigned n = 0; n < 100; ++n)
        log.emit(event(100 + n, 9));
    EXPECT_EQ(log.stats().pendingCritical, 1u);
    const auto pending = log.stats().pending;
    for (mode = 0; mode < 3; ++mode)
    {
        EXPECT_TRUE(log.drain(1).failed);
        EXPECT_EQ(log.stats().pending, pending);
        EXPECT_EQ(log.stats().pendingCritical, 1u);
        EXPECT_EQ(log.stats().recordsWritten, 0u);
        EXPECT_FALSE(log.stats().healthy);
        conserved(log.stats());
    }
    EXPECT_EQ(log.stats().sinkFailures, 3u);
    log.drain(4096);
    EXPECT_EQ(log.stats().pending, 0u);
    const auto encoded = encode(Service::Lobby, first);
    ASSERT_TRUE(encoded);
    EXPECT_NE(output.find(encoded->view()), std::string::npos);
    EXPECT_EQ(output.find(secret), std::string::npos);
    EXPECT_EQ(log.stats().pendingCritical, 0u);
    conserved(log.stats());
    record("recovered_ndjson_hex", output);
}

TEST(
    StructuredLogSink,
    RecursiveEmitIsCountedAndCannotClaimTheFirstCriticalSlot
)
{
    std::string output;
    StructuredLog* owner = nullptr;
    unsigned writes = 0;
    StructuredLog log(
        {Service::Gateway, 1, 1},
        [&](std::string_view bytes)
        {
            ++writes;
            EXPECT_EQ(
                owner->emit(event(100 + writes, 9)),
                EmitResult::Recursive
            );
            output.append(bytes);
            return WriteResult{bytes.size(), WriteState::Progress};
        }
    );
    owner = &log;
    ASSERT_EQ(log.emit(event()), EmitResult::Queued);
    EXPECT_EQ(log.drain(1).records, 1u);
    EXPECT_EQ(writes, 1u);
    EXPECT_EQ(log.stats().recursive, 1u);
    EXPECT_EQ(log.stats().pendingCritical, 0u);
    EXPECT_EQ(log.emit(event(50, 9)), EmitResult::Queued);
    EXPECT_EQ(log.stats().pendingCritical, 1u);
    EXPECT_EQ(log.drain(1).records, 1u);
    EXPECT_EQ(writes, 2u);
    EXPECT_EQ(log.stats().seen, 4u);
    EXPECT_EQ(log.stats().emitted, 2u);
    EXPECT_EQ(log.stats().recursive, 2u);
    EXPECT_EQ(log.stats().dropped, 2u);
    conserved(log.stats());
    record("recursive_ndjson_hex", output);
}

TEST(
    StructuredLogSink,
    PermanentFailureHasBoundedPendingAndExplicitCloseFailureBoundary
)
{
    std::size_t writes = 0;
    {
        StructuredLog log(
            {Service::Room, 2, 1},
            [&](std::string_view)
            {
                ++writes;
                return WriteResult{0, WriteState::Failed};
            }
        );
        for (unsigned n = 0; n < 1024; ++n)
            log.emit(event(1 + n, n % rpcStatusCount));
        EXPECT_EQ(writes, 0u);
        EXPECT_TRUE(log.drain(4096).failed);
        EXPECT_EQ(writes, 1u);
        log.close();
        EXPECT_EQ(writes, 1u) << "close must not perform hidden I/O";
        EXPECT_EQ(log.emit(event(9999, 9)), EmitResult::Closed);
        const auto closed = log.stats();
        conserved(closed);
        EXPECT_FALSE(closed.accepting);
        EXPECT_FALSE(closed.healthy);
        EXPECT_EQ(closed.emitted, 0u);
        EXPECT_EQ(closed.recordsWritten, 0u);
        EXPECT_EQ(closed.pendingCritical, 4u);
        EXPECT_GT(closed.pending, 0u);
        EXPECT_LE(closed.pending, 6u);
        ::testing::Test::RecordProperty(
            "sink_down_pending",
            std::to_string(closed.pending)
        );
        ::testing::Test::RecordProperty(
            "sink_down_unwritten_critical",
            std::to_string(closed.pendingCritical)
        );
        ::testing::Test::RecordProperty(
            "sink_down_written",
            std::to_string(closed.recordsWritten)
        );
    }
    EXPECT_EQ(writes, 1u)
        << "destruction makes no persistence promise and must not "
           "retry the failed sink";
}

TEST(
    StructuredLogQueue,
    ExplicitSummaryCarriesFixedThirteenCodeSnapshotAndCountsAsOneEvent
)
{
    std::string output;
    StructuredLog log({Service::Match, 64, 3}, appendTo(output));
    for (unsigned n = 0; n < 39; ++n)
        log.emit(event(100 + n, n % rpcStatusCount));
    log.drain(4096);
    const auto before = log.stats();
    conserved(before);
    auto summary = event(700);
    summary.kind = Kind::ErrorSummary;
    summary.operation = Operation::Process;
    EXPECT_FALSE(encode(Service::Match, summary));
    const auto explicitSummary = encode(
        Service::Match,
        summary,
        &before
    );
    ASSERT_TRUE(explicitSummary);
    EXPECT_LE(explicitSummary->size, maxRecordBytes);
    record("summary_json_hex", explicitSummary->view());
    for (std::size_t code = 0; code < rpcStatusCount; ++code)
        ::testing::Test::RecordProperty(
            "summary_seen_" + std::to_string(code),
            std::to_string(before.codes[code].seen)
        );
    EXPECT_EQ(log.emit(summary), EmitResult::Queued);
    EXPECT_EQ(log.drain().records, 1u);
    const auto after = log.stats();
    EXPECT_EQ(after.seen, before.seen + 1);
    EXPECT_EQ(after.emitted, before.emitted + 1);
    EXPECT_EQ(after.recordsWritten, before.recordsWritten + 1);
    EXPECT_EQ(after.codes[0].seen, before.codes[0].seen + 1);
    conserved(after);
    record("summary_stream_ndjson_hex", output);
}

TEST(StructuredLogQueue, ConfigurationAndDrainHaveFinitePublicBounds)
{
    const auto sink = [](std::string_view value) {
        return WriteResult{value.size(), WriteState::Progress};
    };
    EXPECT_ANY_THROW(StructuredLog(
        (StructuredLog::Config{Service::Gateway, 0, 1}),
        sink
    ));
    EXPECT_ANY_THROW(StructuredLog(
        (StructuredLog::Config{Service::Gateway, 1025, 1}),
        sink
    ));
    EXPECT_ANY_THROW(StructuredLog(
        (StructuredLog::Config{Service::Gateway, 1, 0}),
        sink
    ));
    EXPECT_ANY_THROW(StructuredLog(
        (StructuredLog::Config{Service::Gateway, 1, 1000001}),
        sink
    ));
    EXPECT_ANY_THROW(StructuredLog(
        (StructuredLog::Config{}),
        StructuredLog::Write{}
    ));
    std::size_t calls = 0;
    StructuredLog log(
        {Service::Storage, 1024, 1},
        [&](std::string_view)
        {
            ++calls;
            return WriteResult{1, WriteState::Progress};
        }
    );
    for (unsigned n = 0; n < 1024; ++n)
        ASSERT_EQ(log.emit(event(1 + n)), EmitResult::Queued);
    EXPECT_EQ(log.drain(0).records, 0u);
    EXPECT_EQ(calls, 0u);
    log.drain(std::numeric_limits<std::size_t>::max());
    EXPECT_EQ(calls, 4096u);
    EXPECT_GT(log.stats().pending, 0u);
    conserved(log.stats());
    log.close();
}

TEST(
    StructuredLogSink,
    ConcurrentProducerAndCloseCannotOverwriteBorrowedRecord
)
{
    const auto first = event(810), second = event(811),
               critical = event(813, 9);
    const auto firstRecord = encode(Service::Lobby, first);
    const auto secondRecord = encode(Service::Lobby, second);
    const auto criticalRecord = encode(Service::Lobby, critical);
    ASSERT_TRUE(firstRecord);
    ASSERT_TRUE(secondRecord);
    ASSERT_TRUE(criticalRecord);
    const std::string expected = std::string(firstRecord->view()) +
                                 std::string(secondRecord->view()) +
                                 std::string(criticalRecord->view());

    std::promise<void> entered, release, produced;
    auto enteredFuture = entered.get_future();
    auto released = release.get_future().share();
    auto producedFuture = produced.get_future();
    std::atomic<bool> gateReleased{false}, concurrentSink{false};
    std::atomic<unsigned> sinkCalls{0};
    std::string borrowedBefore, borrowedAfter, resumedSuffix, output;
    std::mutex outputMutex;
    StructuredLog log(
        {Service::Lobby, 2, 1},
        [&](std::string_view remaining)
        {
            const auto call = sinkCalls.fetch_add(1);
            if (call == 0)
            {
                borrowedBefore = remaining;
                entered.set_value();
                released.wait();
                const std::lock_guard lock(outputMutex);
                borrowedAfter = remaining;
                output.append(remaining.substr(0, 7));
                return WriteResult{7, WriteState::Progress};
            }
            // A competing drainer must not borrow any record before
            // release.
            if (!gateReleased.load())
            {
                concurrentSink.store(true);
                return WriteResult{0, WriteState::WouldBlock};
            }
            const std::lock_guard lock(outputMutex);
            if (call == 1)
                resumedSuffix = remaining;
            output.append(remaining);
            return WriteResult{
                remaining.size(),
                WriteState::Progress};
        }
    );
    ASSERT_EQ(log.emit(first), EmitResult::Queued);

    std::thread drainer, producer;
    DrainResult firstDrain, competingDrain;
    std::array<EmitResult, 4> emitted{};
    Stats beforeClose, afterClose;
    std::exception_ptr producerFailure;
    struct ReleaseAndJoin
    {
        std::promise<void>& release;
        std::atomic<bool>& released;
        std::thread& drainer;
        std::thread& producer;
        void finish()
        {
            if (!released.exchange(true))
                release.set_value();
            if (producer.joinable())
                producer.join();
            if (drainer.joinable())
                drainer.join();
        }
        ~ReleaseAndJoin()
        {
            finish();
        }
    } cleanup{release, gateReleased, drainer, producer};
    drainer = std::thread([&] { firstDrain = log.drain(1); });
    // This bound only guarantees cleanup on a broken synchronization
    // contract.
    const bool borrowed = enteredFuture.wait_for(
                              std::chrono::seconds(2)
                          ) == std::future_status::ready;
    bool producerFinished = false;
    if (borrowed)
    {
        producer = std::thread(
            [&]
            {
                try
                {
                    emitted[0] = log.emit(second);
                    emitted[1] = log.emit(event(812));
                    emitted[2] = log.emit(critical);
                    beforeClose = log.stats();
                    log.close();
                    emitted[3] = log.emit(event(814));
                    afterClose = log.stats();
                    competingDrain = log.drain(4096);
                }
                catch (...)
                {
                    producerFailure = std::current_exception();
                }
                produced.set_value();
            }
        );
        producerFinished = producedFuture.wait_for(
                               std::chrono::seconds(2)
                           ) == std::future_status::ready;
    }
    const auto callsBeforeRelease = sinkCalls.load();
    cleanup.finish();
    ASSERT_TRUE(borrowed)
        << "the first sink did not acquire its record";
    ASSERT_TRUE(producerFinished)
        << "emit/stats/close/second drain blocked behind the "
           "borrowed sink view";
    ASSERT_FALSE(producerFailure);
    EXPECT_EQ(callsBeforeRelease, 1u);
    EXPECT_FALSE(concurrentSink.load());
    EXPECT_EQ(competingDrain.records, 0u);
    EXPECT_FALSE(competingDrain.stalled);
    EXPECT_FALSE(competingDrain.failed);
    EXPECT_EQ(emitted[0], EmitResult::Queued);
    EXPECT_EQ(emitted[1], EmitResult::Dropped);
    EXPECT_EQ(emitted[2], EmitResult::Queued);
    EXPECT_EQ(emitted[3], EmitResult::Closed);
    EXPECT_EQ(beforeClose.pending, 3u);
    EXPECT_EQ(beforeClose.pendingCritical, 1u);
    EXPECT_TRUE(beforeClose.accepting);
    EXPECT_FALSE(afterClose.accepting);
    EXPECT_EQ(afterClose.emitted, 0u);
    EXPECT_EQ(afterClose.dropped, 2u);
    conserved(beforeClose);
    conserved(afterClose);
    EXPECT_EQ(firstDrain.records, 0u);
    EXPECT_FALSE(firstDrain.failed);
    EXPECT_EQ(borrowedBefore, firstRecord->view());
    EXPECT_EQ(borrowedAfter, borrowedBefore);
    EXPECT_EQ(output, firstRecord->view().substr(0, 7));
    EXPECT_EQ(log.stats().pending, 3u);
    EXPECT_EQ(log.drain(4096).records, 3u);
    EXPECT_EQ(resumedSuffix, firstRecord->view().substr(7));
    EXPECT_EQ(output, expected);
    const auto final = log.stats();
    EXPECT_EQ(final.seen, 5u);
    EXPECT_EQ(final.emitted, 3u);
    EXPECT_EQ(final.recordsWritten, 3u);
    EXPECT_EQ(final.pending, 0u);
    EXPECT_EQ(final.pendingCritical, 0u);
    EXPECT_FALSE(final.accepting);
    EXPECT_TRUE(final.healthy);
    conserved(final);
    record("concurrent_ndjson_hex", output);
}
