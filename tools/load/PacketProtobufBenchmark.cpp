/** @file
 * @brief Compares Packet and Protobuf ownership costs outside the
 * public service.
 */
#include <sys/resource.h>

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <google/protobuf/arena.h>

#include "protocol/EnvelopeCodec.hpp"
#include "protocol/PacketCodec.hpp"

namespace
{
namespace wire = arena::protocol;
using service::protocol::EnvelopeCodec;
using service::protocol::FrameDecodeStatus;
using service::protocol::PacketCodec;
using service::protocol::PacketHeader;
using service::protocol::PacketHeaderCodec;
using Clock = std::chrono::steady_clock;

constexpr std::size_t kFramesPerRound = 8;
constexpr std::size_t kMaxRounds = 1'000'000;

struct Frame
{
    std::uint16_t type;
    std::uint32_t requestId;
    std::string body;
    std::vector<std::byte> packet;
};

struct Corpus
{
    std::array<Frame, kFramesPerRound> frames;
    std::vector<std::byte> batch;
};

/** @brief Makes normal schema payloads without using captured
 * credentials. */
Corpus makeCorpus()
{
    Corpus corpus;
    std::size_t count = 0;
    const auto write =
        [&](wire::MsgId id, std::uint16_t type, auto populate)
    {
        wire::Envelope envelope;
        const std::uint32_t requestId = 1'000 + count;
        envelope.set_request_id(requestId);
        envelope.set_msg_id(id);
        populate(envelope);
        auto body = EnvelopeCodec::encode(envelope);
        if (!body)
            throw std::runtime_error("corpus envelope rejected");
        auto packet = PacketCodec::encode(
            type,
            requestId,
            std::as_bytes(std::span(*body))
        );
        if (!packet)
            throw std::runtime_error("corpus packet rejected");
        const auto bytes = std::as_bytes(
            std::span(packet->peek(), packet->readableBytes())
        );
        corpus.batch
            .insert(corpus.batch.end(), bytes.begin(), bytes.end());
        corpus.frames.at(count++) = {
            type,
            requestId,
            std::move(*body),
            {bytes.begin(), bytes.end()}};
    };
    write(
        wire::MSG_LOGIN_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env)
        {
            auto* login = env.mutable_login_request();
            login->set_credential_kind(wire::CREDENTIAL_JWT);
            // Opaque synthetic data measures allocation without
            // exposing a real token.
            login->set_credential(std::string(240, 'x'));
            login->set_client_version("1.0.0");
            login->set_operation_key(
                "offline-codec-benchmark-operation"
            );
        }
    );
    write(
        wire::MSG_MATCH_JOIN_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env)
        { env.mutable_match_join_request()->set_join_key(17); }
    );
    write(
        wire::MSG_MATCH_STATUS_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env)
        { env.mutable_match_status_request()->set_ticket_id(251); }
    );
    write(
        wire::MSG_ROOM_INPUT_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env)
        {
            auto* input = env.mutable_room_input_request();
            input->set_actor_incarnation(850);
            input->set_membership_epoch(98);
            input->set_seq(44);
            input->set_dx(-1);
            input->set_dy(1);
        }
    );
    write(
        wire::MSG_ROOM_STATUS_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env) { env.mutable_room_status_request(); }
    );
    write(
        wire::MSG_ROOM_STATUS_RESPONSE,
        PacketHeader::kEchoResponse,
        [](auto& env)
        {
            auto* status = env.mutable_room_status_response()
                               ->mutable_state();
            status->set_match_id(52);
            status->set_phase(wire::ROOM_PHASE_PLAYING);
            status->set_played_ticks(90);
            status->set_duration_ticks(120);
            auto* snapshot = status->mutable_snapshot();
            snapshot->set_room_id((1ULL << 63) | 52);
            snapshot->set_incarnation(850);
            snapshot->set_tick(102);
            snapshot->set_checksum(0x5D7A34B85FULL);
            snapshot->set_checksum_version(1);
            snapshot->set_position_limit(1000);
            for (std::uint64_t member = 1; member <= 2; ++member)
            {
                auto* player = snapshot->add_players();
                player->set_player_id(42 + member);
                player->set_session_id(730 + member);
                player->set_member_epoch(97 + member);
                player->set_last_seq(44);
                player->set_x(-18);
                auto* ready = status->add_members();
                ready->set_player_id(player->player_id());
                ready->set_session_id(player->session_id());
                ready->set_member_epoch(player->member_epoch());
                ready->set_ready(true);
                ready->set_presence(wire::PRESENCE_ONLINE);
            }
        }
    );
    write(
        wire::MSG_SETTLEMENT_RESPONSE,
        PacketHeader::kEchoResponse,
        [](auto& env)
        {
            auto* result = env.mutable_settlement_response()
                               ->mutable_state();
            result->set_result_id(52);
            result->set_match_id(52);
            result->set_room_id((1ULL << 63) | 52);
            result->set_final_tick(125);
            result->set_final_checksum(0x5D7A34B85FULL);
            result->set_reason(wire::SETTLEMENT_REASON_COMPLETED);
        }
    );
    write(
        wire::MSG_SESSION_STATE_REQUEST,
        PacketHeader::kEchoRequest,
        [](auto& env) { env.mutable_session_state_request(); }
    );
    return corpus;
}

enum class Variant
{
    HeapCopy,
    HeapMove,
    ArenaCopy,
    BatchEight,
};

constexpr std::array kVariants{
    std::pair{"heap-copy", Variant::HeapCopy},
    std::pair{"heap-move", Variant::HeapMove},
    std::pair{"arena-copy", Variant::ArenaCopy},
    std::pair{"batch-8", Variant::BatchEight},
};

/** @brief Uses the shared codec's existing failure-atomic API for
 * each candidate. */
std::optional<std::string>
roundTrip(std::span<const std::byte> bytes, Variant variant)
{
    if (variant == Variant::ArenaCopy)
    {
        // The existing decode scratch is heap-owned. Swapping it into
        // this arena is a cross-arena handoff, which this candidate
        // measures.
        google::protobuf::Arena arena;
        auto* decoded = google::protobuf::Arena::CreateMessage<
            wire::Envelope>(&arena);
        auto* owned = google::protobuf::Arena::CreateMessage<
            wire::Envelope>(&arena);
        if (!EnvelopeCodec::decode(bytes, *decoded))
            return {};
        owned->CopyFrom(*decoded);
        return EnvelopeCodec::encode(*owned);
    }
    wire::Envelope decoded;
    if (!EnvelopeCodec::decode(bytes, decoded))
        return {};
    wire::Envelope owned;
    if (variant == Variant::HeapMove)
        owned = std::move(decoded);
    else
        owned.CopyFrom(decoded);
    return EnvelopeCodec::encode(owned);
}

std::int64_t nanos(Clock::duration value)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(value)
        .count();
}

std::uint64_t micros(timeval time)
{
    return static_cast<std::uint64_t>(time.tv_sec) * 1'000'000 +
           time.tv_usec;
}

/** @brief Runs one codec pipeline per process and verifies every
 * frame's bytes and order. */
void run(
    const Corpus& corpus,
    std::string_view name,
    Variant variant,
    std::size_t rounds,
    bool setupOnly
)
{
    PacketCodec decoder;
    std::vector<std::int64_t> samples(rounds * kFramesPerRound);
    Clock::time_point sent;
    std::size_t seen = 0;
    PacketHeaderCodec::FrameCallback callback =
        [&](const PacketHeader& header, std::string_view bytes)
    {
        const auto& expected = corpus.frames[seen % kFramesPerRound];
        const auto output = roundTrip(
            std::as_bytes(std::span(bytes)),
            variant
        );
        if (header.m_type != expected.type ||
            header.m_requestId != expected.requestId ||
            header.m_version != PacketHeader::kCurrentVersion ||
            !output || *output != expected.body)
            throw std::runtime_error(
                "round-trip bytes or packet order changed"
            );
        samples.at(seen++) = nanos(Clock::now() - sent);
        return true;
    };
    const auto send = [&](std::span<const std::byte> bytes)
    {
        sent = Clock::now();
        if (decoder.feed(bytes, callback) !=
                FrameDecodeStatus::NeedMore ||
            decoder.pendingBytes())
            throw std::runtime_error("complete input was not consumed"
            );
    };

    // Both the sampling run and its allocation-control process reach
    // the same warmed state before the measured loop.
    for (std::size_t warmup = 0; warmup < 8; ++warmup)
        for (const auto& frame : corpus.frames)
            if (!roundTrip(
                    std::as_bytes(std::span(frame.body)),
                    variant
                ))
                throw std::runtime_error("warmup envelope rejected");

    rusage before{}, after{};
    if (::getrusage(RUSAGE_SELF, &before) != 0)
        throw std::runtime_error("process usage unavailable");
    const auto start = Clock::now();
    if (!setupOnly)
        for (std::size_t run = 0; run < rounds; ++run)
        {
            if (variant == Variant::BatchEight)
                send(corpus.batch);
            else
                for (const auto& frame : corpus.frames)
                    send(frame.packet);
        }
    const auto elapsed = nanos(Clock::now() - start);
    if (::getrusage(RUSAGE_SELF, &after) != 0)
        throw std::runtime_error("process usage unavailable");
    if (!setupOnly && seen != samples.size())
        throw std::runtime_error("round-trip sample count changed");
    samples.resize(seen);
    std::sort(samples.begin(), samples.end());
    const auto percentile = [&](std::size_t value)
    {
        return samples.empty()
                   ? 0
                   : samples[(samples.size() * value + 99) / 100 - 1];
    };
    const auto cpu = micros(after.ru_utime) + micros(after.ru_stime) -
                     micros(before.ru_utime) -
                     micros(before.ru_stime);
    std::cout << "{\"variant\":\"" << name
              << "\",\"frames_checked\":" << seen
              << ",\"wire_bytes_per_corpus\":" << corpus.batch.size()
              << ",\"elapsed_ns\":" << elapsed
              << ",\"cpu_us\":" << cpu << ",\"peak_rss_bytes\":"
              << static_cast<std::uint64_t>(after.ru_maxrss) * 1024
              << ",\"p50_ns\":" << percentile(50)
              << ",\"p95_ns\":" << percentile(95)
              << ",\"p99_ns\":" << percentile(99)
              << ",\"scope\":\"packet feed through envelope "
                 "re-encode on one owner\"}\n";
}

std::size_t parseRounds(std::string_view text)
{
    std::size_t rounds = 0;
    auto [end, status] = std::from_chars(
        text.data(),
        text.data() + text.size(),
        rounds
    );
    if (status != std::errc{} || end != text.data() + text.size() ||
        !rounds || rounds > kMaxRounds)
        throw std::invalid_argument("round count is out of bounds");
    return rounds;
}
} // namespace

int main(int argc, char** argv)
{
    try
    {
        const auto corpus = makeCorpus();
        if (argc == 2 && std::string_view(argv[1]) == "--check")
        {
            for (const auto& [name, variant] : kVariants)
                run(corpus, name, variant, 8, false);
            return 0;
        }
        if (argc < 3 || argc > 4 ||
            (argc == 4 && std::string_view(argv[3]) != "--setup-only"
            ))
            throw std::invalid_argument(
                "use --check or VARIANT ROUNDS [--setup-only]"
            );
        for (const auto& [name, variant] : kVariants)
            if (argv[1] == std::string_view(name))
            {
                run(corpus,
                    name,
                    variant,
                    parseRounds(argv[2]),
                    argc == 4);
                return 0;
            }
        throw std::invalid_argument("unknown benchmark variant");
    }
    catch (const std::exception& error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
