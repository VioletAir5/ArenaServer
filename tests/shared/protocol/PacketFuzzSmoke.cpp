#include <algorithm>
#include <charconv>
#include <chrono>
#include <iostream>
#include <random>
#include <string>
#include <string_view>

#include "protocol/PacketCodec.hpp"

namespace
{
using service::protocol::FrameDecodeStatus;
using service::protocol::PacketCodec;
using service::protocol::PacketHeader;

constexpr unsigned kSeed = 602026;
constexpr std::size_t kMaxPayload = 1024;
constexpr std::size_t kMaxBody = kMaxPayload +
                                 PacketHeader::kMetadataSize;

bool exercise(std::minstd_rand& random)
{
    std::string payload(random() % (kMaxPayload + 1), '\0');
    for (auto& byte : payload)
        byte = static_cast<char>(random() & 0xff);

    const auto id = static_cast<std::uint32_t>(random());
    const auto frame = PacketCodec::encode(
        PacketHeader::kEchoRequest,
        id,
        std::as_bytes(std::span(payload))
    );
    if (!frame)
        return false;

    std::string wire(frame->peek(), frame->readableBytes());
    const bool unchanged = random() % 3 == 0;
    if (!unchanged)
        wire[random() % wire.size()] ^= static_cast<char>(
            1 + random() % 255
        );

    bool valid = true;
    unsigned delivered = 0;
    const auto receive =
        [&](const PacketHeader& header, std::string_view body)
    {
        ++delivered;
        valid = valid && body.size() <= kMaxPayload &&
                header.m_length ==
                    PacketHeader::kMetadataSize + body.size();
        if (unchanged)
            valid = valid && header.m_requestId == id &&
                    body == payload;
        return true;
    };

    PacketCodec decoder(kMaxBody);
    auto bytes = std::as_bytes(std::span(wire));
    while (!bytes.empty())
    {
        const auto size = std::min<std::size_t>(
            1 + random() % 97,
            bytes.size()
        );
        const auto status = decoder.feed(bytes.first(size), receive);
        if (decoder.pendingBytes() >
            kMaxBody + PacketHeader::kPrefixSize)
            return false;
        if (status != FrameDecodeStatus::NeedMore)
            return !unchanged && valid;
        bytes = bytes.subspan(size);
    }
    return valid && (!unchanged ||
                     (delivered == 1 && decoder.pendingBytes() == 0));
}
} // namespace

int main(int argc, char** argv)
{
    const std::string_view value = argc == 2 ? argv[1] : "60";
    unsigned seconds = 0;
    const auto number = std::from_chars(
        value.data(),
        value.data() + value.size(),
        seconds
    );
    if (argc > 2 || number.ec != std::errc{} ||
        number.ptr != value.data() + value.size() || seconds == 0 ||
        seconds > 600)
    {
        std::cerr
            << "Usage: arena_packet_fuzz_smoke [seconds 1..600]\n";
        return 2;
    }

    std::minstd_rand random(kSeed);
    const auto deadline = std::chrono::steady_clock::now() +
                          std::chrono::seconds(seconds);
    std::uint64_t cases = 0;
    while (std::chrono::steady_clock::now() < deadline)
    {
        if (!exercise(random))
        {
            std::cerr << "Packet codec invariant failed seed="
                      << kSeed << " case=" << cases << '\n';
            return 1;
        }
        ++cases;
    }
    std::cout << "packet fuzz smoke seed=" << kSeed
              << " seconds=" << seconds << " cases=" << cases << '\n';
}
