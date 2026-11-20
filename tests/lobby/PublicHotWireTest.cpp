#include "support/PublicHotWire.h"

#include <algorithm>
#include <atomic>
#include <climits>
#include <cstring>
#include <new>
#include <string>
#include <vector>

#include <gtest/gtest.h>

#include "envelope.pb.h"

namespace
{
namespace hot = service::test::public_hot;
std::atomic<bool> tracking{false};
std::atomic<std::size_t> allocations{0};

std::vector<std::byte> hex(std::string_view text)
{
    std::vector<std::byte> out;
    for (std::size_t i = 0; i < text.size(); i += 2)
        out.push_back(std::byte(
            std::stoul(std::string(text.substr(i, 2)), nullptr, 16)
        ));
    return out;
}
// Independently encoded with Python struct/varint and canonical
// integer bytes.
std::vector<std::byte> literalReply()
{
    return hex("4152454e0000003c00020000000101080120339a032e0a2a08071"
               "009180321"
               "89531dbbc7fd74f42a0c080a100b180c2002300138022a0608141"
               "0151816300138d00f1001");
}
hot::ReplyBinding binding()
{
    return {7, 9, {{{10, 11, 12}, {20, 21, 22}}}, 1000};
}
void put(std::span<std::byte> bytes, std::uint64_t value)
{
    for (auto i = bytes.size(); i; --i)
    {
        bytes[i - 1] = std::byte(value & 255);
        value >>= 8;
    }
}
std::vector<std::byte> frame(const arena::protocol::Envelope& envelope
)
{
    const auto body = envelope.SerializeAsString();
    std::vector<std::byte> out(15 + body.size());
    put(std::span(out).first(4), 0x4152454E);
    put(std::span(out).subspan(4, 4), out.size() - 8);
    put(std::span(out).subspan(8, 2), 2);
    put(std::span(out).subspan(10, 4), envelope.request_id());
    out[14] = std::byte{1};
    std::memcpy(out.data() + 15, body.data(), body.size());
    return out;
}
arena::protocol::Envelope envelope()
{
    const auto literal = literalReply();
    arena::protocol::Envelope out;
    if (!out.ParseFromArray(
            literal.data() + 15,
            static_cast<int>(literal.size() - 15)
        ))
        throw std::runtime_error("bad literal fixture");
    return out;
}
} // namespace

extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t size)
{
    if (tracking.load(std::memory_order_relaxed))
        allocations.fetch_add(1, std::memory_order_relaxed);
    return __real__Znwm(size);
}

TEST(PublicHotSchedule, PreservesOriginalAbsoluteEdgesAndSpacing)
{
    const auto s = hot::OriginalSchedule::at(123456789);
    ASSERT_TRUE(s);
    EXPECT_EQ(s->start(), 123456789);
    EXPECT_EQ(s->due(1), s->start());
    EXPECT_EQ(s->due(2), s->start() + 10000);
    EXPECT_EQ(s->end(), s->start() + 60'000'000'000LL);
    EXPECT_EQ(s->due(6'000'000), s->end() - 10000);
    EXPECT_EQ(s->due(1234), s->start() + 1233 * 10000);
    EXPECT_EQ(s->due(1), s->start());
}

TEST(
    PublicHotSchedule,
    RejectsInvalidOrdinalsAndOverflowWithoutRebasing
)
{
    EXPECT_FALSE(hot::OriginalSchedule::at(-1));
    EXPECT_FALSE(hot::OriginalSchedule::at(INT64_MAX));
    const auto s = hot::OriginalSchedule::at(
        INT64_MAX - 60'000'000'000LL
    );
    ASSERT_TRUE(s);
    EXPECT_EQ(s->end(), INT64_MAX);
    EXPECT_FALSE(s->due(0));
    EXPECT_FALSE(s->due(6'000'001));
    EXPECT_FALSE(
        hot::OriginalSchedule::at(INT64_MAX - 59'999'999'999LL)
    );
}

TEST(
    PublicHotWire, MatchesIndependentMaximumIdentityOddAndEvenLiterals
)
{
    const auto odd = hot::encodeInput(UINT64_MAX, UINT64_MAX, 1);
    ASSERT_TRUE(odd);
    const auto oddLiteral = hex("4152454e0000002a00010000000101080120"
                                "3292031c08ffffffffffffffffff01"
                                "10ffffffffffffffffff01180120022800");
    EXPECT_EQ(odd->size, 50);
    EXPECT_TRUE(std::equal(
        oddLiteral.begin(),
        oddLiteral.end(),
        odd->bytes.begin()
    ));
    const auto last = hot::encodeInput(
        UINT64_MAX,
        UINT64_MAX,
        6'000'000
    );
    ASSERT_TRUE(last);
    const auto lastLiteral = hex(
        "4152454e000000300001005b8d800108809bee02203292031f08ffffffff"
        "ffffffffff01"
        "10ffffffffffffffffff0118809bee0220012800"
    );
    EXPECT_EQ(last->size, 56);
    EXPECT_TRUE(std::equal(
        lastLiteral.begin(),
        lastLiteral.end(),
        last->bytes.begin()
    ));
}

TEST(
    PublicHotWire,
    GeneratedSchemaDecodesEveryVarintBoundaryAndOriginalParity
)
{
    for (const auto identity : std::array<std::uint64_t, 6>{
             1,
             127,
             128,
             16383,
             16384,
             UINT64_MAX})
        for (const auto sequence :
             {1u,
              2u,
              127u,
              128u,
              16383u,
              16384u,
              2097151u,
              2097152u,
              6000000u})
        {
            const auto out = hot::encodeInput(
                identity,
                identity,
                sequence
            );
            ASSERT_TRUE(out);
            ASSERT_LE(out->size, 64);
            arena::protocol::Envelope message;
            ASSERT_TRUE(message.ParseFromArray(
                out->bytes.data() + 15,
                static_cast<int>(out->size - 15)
            ));
            EXPECT_EQ(message.request_id(), sequence);
            EXPECT_EQ(
                message.msg_id(),
                arena::protocol::MSG_ROOM_INPUT_REQUEST
            );
            ASSERT_TRUE(message.has_room_input_request());
            const auto& input = message.room_input_request();
            EXPECT_EQ(input.actor_incarnation(), identity);
            EXPECT_EQ(input.membership_epoch(), identity);
            EXPECT_EQ(input.seq(), sequence);
            EXPECT_EQ(input.dx(), sequence & 1 ? 1 : -1);
            EXPECT_EQ(input.dy(), 0);
        }
}

TEST(PublicHotWire, RejectsZeroIdentityAndNonoriginalInputSequences)
{
    EXPECT_EQ(
        hot::encodeInput(0, 1, 1).error(),
        hot::WireError::Identity
    );
    EXPECT_EQ(
        hot::encodeInput(1, 0, 1).error(),
        hot::WireError::Identity
    );
    EXPECT_EQ(
        hot::encodeInput(1, 1, 0).error(),
        hot::WireError::Sequence
    );
    EXPECT_EQ(
        hot::encodeInput(1, 1, 6'000'001).error(),
        hot::WireError::Sequence
    );
}

TEST(PublicHotWire, ChecksIndependentLiteralCanonicalSnapshotChecksum)
{
    const auto reply = hot::decodeReply(literalReply(), binding());
    ASSERT_TRUE(reply);
    EXPECT_EQ(reply->sequence, 1);
    EXPECT_EQ(reply->publicError, 0);
    EXPECT_EQ(reply->inputResult, 1);
    EXPECT_EQ(reply->tick, 3);
    EXPECT_EQ(reply->checksum, 17614983076832433033ULL);
    EXPECT_EQ(reply->players[0].member.player, 10);
    EXPECT_EQ(reply->players[0].x, 1);
    EXPECT_EQ(reply->players[0].sequence, 1);
    EXPECT_EQ(reply->players[1].member.player, 20);
    EXPECT_EQ(reply->players[1].sequence, 0);
}

TEST(PublicHotWire, KeepsAllTypedInputOutcomesDistinct)
{
    for (unsigned result = 1; result <= 7; ++result)
    {
        auto e = envelope();
        e.mutable_room_input_response()->set_result(
            static_cast<arena::protocol::RoomInputStatus>(result)
        );
        const auto reply = hot::decodeReply(frame(e), binding());
        ASSERT_TRUE(reply);
        EXPECT_EQ(reply->inputResult, result);
        EXPECT_EQ(reply->publicError, 0);
    }
    auto e = envelope();
    e.mutable_room_input_response()->set_result(
        arena::protocol::ROOM_INPUT_UNSPECIFIED
    );
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
}

TEST(
    PublicHotWire,
    ClassifiesKnownPublicErrorsWithoutPretendingTheyAreAhResults
)
{
    for (const auto code :
         {1001u,
          1002u,
          1003u,
          1004u,
          1005u,
          1006u,
          2001u,
          2002u,
          9000u})
    {
        arena::protocol::Envelope e;
        e.set_request_id(17);
        e.set_msg_id(arena::protocol::MSG_ERROR);
        e.mutable_error()->set_code(code);
        e.mutable_error()->set_message("public route rejection");
        const auto reply = hot::decodeReply(frame(e), binding());
        ASSERT_TRUE(reply);
        EXPECT_EQ(reply->sequence, 17);
        EXPECT_EQ(reply->publicError, code);
        EXPECT_EQ(reply->inputResult, 0);
    }
}

TEST(
    PublicHotWire, RejectsRecursiveErrorsUnknownCodesAndOversizedText
)
{
    arena::protocol::Envelope e;
    e.set_request_id(1);
    e.set_msg_id(arena::protocol::MSG_ERROR);
    e.mutable_error()->set_code(2002);
    e.mutable_error()->add_causes()->set_code(2002);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e.mutable_error()->clear_causes();
    e.mutable_error()->set_code(777);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e.mutable_error()->set_code(2002);
    e.mutable_error()->set_message(std::string(513, 'x'));
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
}

TEST(PublicHotWire, RejectsEveryHeaderIdentityAndTruncatedFrame)
{
    const auto good = literalReply();
    for (const auto offset : {0u, 4u, 8u, 10u, 14u})
    {
        auto bad = good;
        bad[offset] ^= std::byte{1};
        EXPECT_FALSE(hot::decodeReply(bad, binding()));
    }
    for (std::size_t size = 0; size < good.size(); ++size)
        EXPECT_FALSE(
            hot::decodeReply(std::span(good).first(size), binding())
        );
}

TEST(
    PublicHotWire, RejectsEnvelopeMismatchDuplicateAndMalformedVarint
)
{
    auto e = envelope();
    e.set_request_id(0);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e = envelope();
    e.set_msg_id(arena::protocol::MSG_ROOM_SNAPSHOT_RESPONSE);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    auto duplicate = literalReply();
    duplicate.push_back(std::byte{8});
    duplicate.push_back(std::byte{1});
    put(std::span(duplicate).subspan(4, 4), duplicate.size() - 8);
    EXPECT_FALSE(hot::decodeReply(duplicate, binding()));
    auto bad = literalReply();
    bad.resize(15);
    bad.push_back(std::byte{8});
    for (unsigned i = 0; i != 10; ++i)
        bad.push_back(std::byte{255});
    put(std::span(bad).subspan(4, 4), bad.size() - 8);
    EXPECT_FALSE(hot::decodeReply(bad, binding()));
}

TEST(PublicHotWire, RejectsStaleBindingAndChecksumCorruption)
{
    const auto good = literalReply();
    auto b = binding();
    ++b.room;
    EXPECT_FALSE(hot::decodeReply(good, b));
    b = binding();
    ++b.incarnation;
    EXPECT_FALSE(hot::decodeReply(good, b));
    b = binding();
    ++b.members[0].epoch;
    EXPECT_FALSE(hot::decodeReply(good, b));
    b = binding();
    ++b.members[1].session;
    EXPECT_FALSE(hot::decodeReply(good, b));
    b = binding();
    ++b.positionLimit;
    EXPECT_FALSE(hot::decodeReply(good, b));
    auto e = envelope();
    auto* state = e.mutable_room_input_response()->mutable_state();
    state->set_checksum(state->checksum() ^ 1);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
}

TEST(PublicHotWire, BoundsSnapshotCardinalityOrderingAndScalarWidth)
{
    auto e = envelope();
    auto* state = e.mutable_room_input_response()->mutable_state();
    state->add_players()->CopyFrom(state->players(0));
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e = envelope();
    e.mutable_room_input_response()
        ->mutable_state()
        ->mutable_players()
        ->SwapElements(0, 1);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e = envelope();
    e.mutable_room_input_response()
        ->mutable_state()
        ->mutable_players(0)
        ->set_last_seq(6'000'001);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
    e = envelope();
    e.mutable_room_input_response()
        ->mutable_state()
        ->mutable_players(0)
        ->set_last_dx(2);
    EXPECT_FALSE(hot::decodeReply(frame(e), binding()));
}

TEST(PublicHotReader, AssemblesEveryTwoChunkSplitWithoutAnExtraCopy)
{
    const auto wire = literalReply();
    std::vector<std::byte> scratch(hot::receiveBytes);
    for (std::size_t cut = 0; cut <= wire.size(); ++cut)
    {
        hot::ReplyReader reader(scratch, binding());
        const auto first = reader.feed(std::span(wire).first(cut));
        ASSERT_FALSE(first.error);
        EXPECT_EQ(first.consumed, cut);
        if (cut == wire.size())
            ASSERT_TRUE(first.reply);
        else
        {
            ASSERT_FALSE(first.reply);
            const auto second = reader.feed(
                std::span(wire).subspan(cut)
            );
            ASSERT_FALSE(second.error);
            ASSERT_TRUE(second.reply);
            EXPECT_EQ(second.consumed, wire.size() - cut);
            EXPECT_EQ(second.reply->sequence, 1);
        }
        EXPECT_EQ(reader.pendingBytes(), 0);
    }
}

TEST(PublicHotReader, ReturnsOneFrameAndLeavesCoalescedSuffixToCaller)
{
    const auto one = literalReply();
    auto both = one;
    both.insert(both.end(), one.begin(), one.end());
    std::vector<std::byte> scratch(hot::receiveBytes);
    hot::ReplyReader reader(scratch, binding());
    const auto first = reader.feed(both);
    ASSERT_TRUE(first.reply);
    EXPECT_EQ(first.consumed, one.size());
    const auto second = reader.feed(
        std::span(both).subspan(first.consumed)
    );
    ASSERT_TRUE(second.reply);
    EXPECT_EQ(second.consumed, one.size());
    EXPECT_EQ(reader.pendingBytes(), 0);
}

TEST(PublicHotReader, RejectsOversizePrefixAndRemainsTerminal)
{
    std::vector<std::byte> scratch(hot::receiveBytes);
    hot::ReplyReader reader(scratch, binding());
    auto wire = literalReply();
    put(std::span(wire).subspan(4, 4), 4 * 1024 * 1024 + 1);
    const auto bad = reader.feed(wire);
    EXPECT_EQ(bad.error, hot::WireError::Frame);
    EXPECT_EQ(bad.consumed, 8);
    const auto later = reader.feed(literalReply());
    EXPECT_EQ(later.error, hot::WireError::Frame);
    EXPECT_EQ(later.consumed, 0);
}

TEST(
    PublicHotReader,
    RequiresTheExactSingleReceiveBufferAndValidBinding
)
{
    std::array<std::byte, 64> shortBuffer{};
    hot::ReplyReader shortReader(shortBuffer, binding());
    EXPECT_EQ(
        shortReader.feed(literalReply()).error,
        hot::WireError::Identity
    );
    std::vector<std::byte> scratch(hot::receiveBytes);
    auto bad = binding();
    bad.members[1] = bad.members[0];
    hot::ReplyReader badReader(scratch, bad);
    EXPECT_EQ(
        badReader.feed(literalReply()).error,
        hot::WireError::Identity
    );
}

TEST(
    PublicHotPending,
    EnforcesLiveLimitAndOriginalSequenceWithoutLosingCapacity
)
{
    hot::PendingRequests pending;
    EXPECT_EQ(pending.reserve(2).error(), hot::WireError::Sequence);
    std::array<hot::PendingRequests::Handle, hot::pendingLimit> live;
    for (std::uint32_t i = 0; i != live.size(); ++i)
    {
        const auto h = pending.reserve(i + 1);
        ASSERT_TRUE(h);
        live[i] = *h;
        ASSERT_TRUE(pending.markWritten(*h));
    }
    EXPECT_EQ(pending.size(), hot::pendingLimit);
    EXPECT_EQ(pending.reserve(1).error(), hot::WireError::Duplicate);
    EXPECT_EQ(
        pending.reserve(hot::pendingLimit + 1).error(),
        hot::WireError::Capacity
    );
    ASSERT_TRUE(pending.complete(1000));
    EXPECT_EQ(pending.size(), hot::pendingLimit - 1);
    EXPECT_TRUE(pending.reserve(hot::pendingLimit + 1));
    EXPECT_EQ(pending.size(), hot::pendingLimit);
}

TEST(PublicHotPending, RejectsUnwrittenDuplicateAndStaleCompletions)
{
    hot::PendingRequests pending;
    const auto first = pending.reserve(1);
    ASSERT_TRUE(first);
    EXPECT_EQ(
        pending.complete(1).error(),
        hot::WireError::Correlation
    );
    ASSERT_TRUE(pending.markWritten(*first));
    EXPECT_FALSE(pending.markWritten(*first));
    EXPECT_EQ(pending.complete(1), first);
    EXPECT_EQ(
        pending.complete(1).error(),
        hot::WireError::Correlation
    );
    EXPECT_EQ(pending.reserve(1).error(), hot::WireError::Sequence);
    const auto second = pending.reserve(2);
    ASSERT_TRUE(second);
    EXPECT_EQ(first->slot, second->slot);
    EXPECT_NE(first->generation, second->generation);
    EXPECT_FALSE(pending.markWritten(*first));
    ASSERT_TRUE(pending.markWritten(*second));
    EXPECT_EQ(pending.complete(2), second);
}

TEST(
    PublicHotPending,
    MaintainsHashChainsThroughRandomOutOfOrderResponseChurn
)
{
    hot::PendingRequests pending;
    std::array<hot::PendingRequests::Handle, hot::pendingLimit> live;
    for (std::uint32_t i = 0; i != live.size(); ++i)
    {
        const auto h = pending.reserve(i + 1);
        ASSERT_TRUE(h);
        live[i] = *h;
        ASSERT_TRUE(pending.markWritten(*h));
    }
    std::uint32_t random = 0x1a2b3c4d;
    for (std::uint32_t sequence = hot::pendingLimit + 1;
         sequence <= 2 * hot::pendingLimit;
         ++sequence)
    {
        random ^= random << 13;
        random ^= random >> 17;
        random ^= random << 5;
        const auto slot = random % live.size();
        ASSERT_EQ(pending.complete(live[slot].sequence), live[slot]);
        const auto next = pending.reserve(sequence);
        ASSERT_TRUE(next);
        live[slot] = *next;
        ASSERT_TRUE(pending.markWritten(*next));
        ASSERT_EQ(pending.size(), hot::pendingLimit);
    }
    for (const auto h : live)
        ASSERT_EQ(pending.complete(h.sequence), h);
    EXPECT_EQ(pending.size(), 0);
}

TEST(
    PublicHotPending,
    RetiresUnresolvedOnlyAfterCloseAndNeverReusesWireIds
)
{
    hot::PendingRequests pending;
    const auto old = pending.reserve(1);
    ASSERT_TRUE(old);
    ASSERT_TRUE(pending.markWritten(*old));
    ASSERT_TRUE(pending.reserve(2));
    EXPECT_EQ(pending.retireAfterClose(), 2);
    EXPECT_EQ(pending.size(), 0);
    EXPECT_EQ(
        pending.complete(1).error(),
        hot::WireError::Correlation
    );
    EXPECT_EQ(pending.reserve(1).error(), hot::WireError::Sequence);
    const auto next = pending.reserve(3);
    ASSERT_TRUE(next);
    EXPECT_FALSE(pending.markWritten(*old));
    EXPECT_TRUE(pending.markWritten(*next));
}

TEST(PublicHotWire, AllocationProbeHasPositiveControlAndCoreUsesNoNew)
{
    auto wire = literalReply();
    std::vector<std::byte> scratch(hot::receiveBytes);
    hot::ReplyReader reader(scratch, binding());
    hot::PendingRequests pending;
    allocations = 0;
    tracking = true;
    void* proof = ::operator new(73);
    tracking = false;
    ::operator delete(proof);
    ASSERT_GT(allocations.load(), 0);
    allocations = 0;
    tracking = true;
    const auto encoded = hot::encodeInput(
        UINT64_MAX,
        UINT64_MAX,
        6'000'000
    );
    const auto decoded = hot::decodeReply(wire, binding());
    const auto assembled = reader.feed(wire);
    const auto reserved = pending.reserve(1);
    const bool written = reserved && pending.markWritten(*reserved);
    const auto completed = pending.complete(1);
    const auto schedule = hot::OriginalSchedule::at(0);
    tracking = false;
    EXPECT_TRUE(encoded);
    EXPECT_TRUE(decoded);
    EXPECT_TRUE(assembled.reply);
    EXPECT_TRUE(written);
    EXPECT_TRUE(completed);
    EXPECT_TRUE(schedule);
    EXPECT_EQ(allocations.load(), 0);
}
