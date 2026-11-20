#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

#include "rpc/MultiplexedChannel.h"

namespace
{
using namespace std::chrono_literals;
using namespace arena::internal_rpc;
using Tcp = boost::asio::ip::tcp;

std::string wireFrame(
    MultiplexFrameKind kind,
    std::uint64_t id,
    std::string_view payload = {}
)
{
    std::string wire(13 + payload.size(), '\0');
    const auto following = static_cast<std::uint32_t>(
        9 + payload.size()
    );
    for (unsigned i = 0; i < 4; ++i)
        wire[i] = static_cast<char>(following >> (24 - 8 * i));
    wire[4] = static_cast<char>(kind);
    for (unsigned i = 0; i < 8; ++i)
        wire[5 + i] = static_cast<char>(id >> (56 - 8 * i));
    std::copy(payload.begin(), payload.end(), wire.begin() + 13);
    return wire;
}

struct BufferedReceiver
{
    boost::asio::io_context io;
    MultiplexedChannel::Owner owner{boost::asio::make_strand(io)};
    Tcp::socket peer{io};
    std::vector<MultiplexFrame> frames;
    std::vector<boost::system::error_code> closed;
    std::function<void()> onReceive, onClosed;
    std::unique_ptr<MultiplexedChannel> channel;

    explicit BufferedReceiver(std::size_t maxPayload = 16 * 1024)
    {
        Tcp::acceptor listener(
            io,
            {boost::asio::ip::address_v4::loopback(), 0}
        );
        peer.connect(listener.local_endpoint());
        auto accepted = listener.accept();
        listener.close();
        channel = std::make_unique<MultiplexedChannel>(
            owner,
            std::move(accepted),
            MultiplexSide::Server,
            MultiplexedChannel::Limits{
                maxPayload,
                32,
                2 * maxPayload + 32 * 13,
                250ms,
                250ms},
            [this](MultiplexFrame frame)
            {
                frames.push_back(std::move(frame));
                if (onReceive)
                    onReceive();
            },
            [this](auto error)
            {
                closed.push_back(error);
                if (onClosed)
                    onClosed();
            }
        );
    }
    void write(const std::string& wire)
    {
        boost::asio::write(peer, boost::asio::buffer(wire));
    }
    bool until(const std::function<bool()>& condition)
    {
        const auto due = std::chrono::steady_clock::now() + 2s;
        while (!condition() && std::chrono::steady_clock::now() < due)
        {
            io.restart();
            io.run_for(1ms);
        }
        return condition();
    }
    ~BufferedReceiver()
    {
        channel->stop();
        EXPECT_TRUE(until([&] { return channel->stats().stopped; }));
        EXPECT_EQ(closed.size(), 1u);
        if (!closed.empty())
        {
            EXPECT_EQ(
                closed.front(),
                boost::asio::error::operation_aborted
            );
        }
        EXPECT_EQ(channel->stats().pendingFrames, 0u);
        EXPECT_EQ(channel->stats().pendingBytes, 0u);
    }
};

TEST(
    MultiplexedChannel,
    FragmentedRequestAndLargeReplyUseExactWireBytes
)
{
    boost::asio::io_context io;
    Tcp::acceptor listener(
        io,
        {boost::asio::ip::address_v4::loopback(), 0}
    );
    Tcp::socket peer(io);
    peer.connect(listener.local_endpoint());
    auto accepted = listener.accept();
    listener.close();
    accepted.set_option(Tcp::socket::send_buffer_size(4096));

    std::optional<MultiplexFrame> request;
    std::optional<boost::system::error_code> closed;
    constexpr std::size_t bodyBytes = 128 * 1024;
    std::string response(bodyBytes, 'w');
    std::vector<char> wireReply(13 + bodyBytes);
    bool wroteReply = false;
    MultiplexedChannel channel(
        std::move(accepted),
        MultiplexSide::Server,
        {bodyBytes, 2, wireReply.size(), 100ms, 500ms},
        [&](auto frame) { request.emplace(std::move(frame)); },
        [&](auto error) { closed.emplace(error); }
    );
    channel.start();
    // An idle persistent connection has no partial-frame deadline.
    io.run_for(125ms);
    EXPECT_TRUE(channel.stats().accepting);
    EXPECT_FALSE(closed);

    constexpr std::array<char, 18> wireRequest{
        0,
        0,
        0,
        14,
        1,
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        'f',
        'r',
        'a',
        'm',
        'e'};
    const auto send = [&](std::size_t offset, std::size_t count)
    {
        boost::asio::write(
            peer,
            boost::asio::buffer(wireRequest.data() + offset, count)
        );
        io.restart();
        io.run_for(10ms);
    };
    send(0, 2);
    EXPECT_FALSE(request);
    send(2, 14);
    EXPECT_FALSE(request);
    send(16, 2);
    ASSERT_TRUE(request);
    EXPECT_EQ(request->kind, MultiplexFrameKind::Request);
    EXPECT_EQ(request->callId, 0x0102030405060708ULL);
    EXPECT_EQ(request->payload, "frame");

    boost::asio::async_read(
        peer,
        boost::asio::buffer(wireReply),
        [&](auto error, std::size_t count)
        {
            EXPECT_FALSE(error);
            EXPECT_EQ(count, wireReply.size());
            wroteReply = !error && count == wireReply.size();
        }
    );
    auto released = std::make_shared<bool>(false);
    auto loan = std::shared_ptr<const void>(
        released.get(),
        [released](const void*) { *released = true; }
    );
    ASSERT_TRUE(channel.trySend(
        MultiplexFrameKind::Response,
        request->callId,
        response,
        std::move(loan)
    ));
    EXPECT_FALSE(*released);
    const auto deadline = std::chrono::steady_clock::now() + 2s;
    while ((!wroteReply || !*released) &&
           std::chrono::steady_clock::now() < deadline)
    {
        io.restart();
        io.run_for(5ms);
    }
    ASSERT_TRUE(wroteReply);
    EXPECT_TRUE(*released);
    constexpr std::array<char, 13>
        replyHeader{0, 2, 0, 9, 2, 1, 2, 3, 4, 5, 6, 7, 8};
    EXPECT_TRUE(std::equal(
        replyHeader.begin(),
        replyHeader.end(),
        wireReply.begin()
    ));
    EXPECT_TRUE(std::equal(
        response.begin(),
        response.end(),
        wireReply.begin() + 13
    ));

    channel.stop();
    io.restart();
    io.run_for(50ms);
    ASSERT_TRUE(closed);
    EXPECT_EQ(*closed, boost::asio::error::operation_aborted);
    const auto final = channel.stats();
    EXPECT_TRUE(final.stopped);
    EXPECT_EQ(final.pendingBytes, 0U);
    EXPECT_EQ(final.pendingFrames, 0U);
}

TEST(
    MultiplexedChannel,
    CoalescedReceiveKeepsCancelOrderAndYieldsWithinSixteenFrames
)
{
    bool markerPosted = false;
    std::vector<std::size_t> markers;
    BufferedReceiver receiver;
    std::vector<MultiplexFrame> expected;
    std::string wire;
    for (std::uint64_t i = 0; i < 64; ++i)
    {
        const auto kind = i % 4 == 1 ? MultiplexFrameKind::Cancel
                                     : MultiplexFrameKind::Request;
        const auto id = kind == MultiplexFrameKind::Cancel ? i
                                                           : i + 1;
        const auto payload = kind == MultiplexFrameKind::Cancel
                                 ? std::string{}
                                 : "coalesced/" + std::to_string(i);
        wire += wireFrame(kind, id, payload);
        expected.push_back({kind, id, payload});
    }
    receiver.onReceive = [&]
    {
        if (!markerPosted)
        {
            markerPosted = true;
            boost::asio::post(
                receiver.owner,
                [&] { markers.push_back(receiver.frames.size()); }
            );
        }
    };
    // The complete ordinary stream is available before the first
    // receive; TCP may still divide it into smaller read completions.
    receiver.write(wire);
    receiver.channel->start();
    ASSERT_TRUE(receiver.until(
        [&]
        {
            return receiver.frames.size() == expected.size() &&
                   !markers.empty();
        }
    ));
    ASSERT_EQ(markers.size(), 1u);
    EXPECT_GE(markers.front(), 1u);
    EXPECT_LE(markers.front(), 16u);
    RecordProperty(
        "frames_before_first_owner_marker",
        markers.front()
    );
    RecordProperty("received_frames", receiver.frames.size());
    RecordProperty("wire_bytes", wire.size());
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        EXPECT_EQ(receiver.frames[i].kind, expected[i].kind) << i;
        EXPECT_EQ(receiver.frames[i].callId, expected[i].callId) << i;
        EXPECT_EQ(receiver.frames[i].payload, expected[i].payload)
            << i;
    }
    EXPECT_TRUE(receiver.closed.empty());
}

TEST(MultiplexedChannel, ScratchBoundaryPreservesSplitHeaderAndBody)
{
    constexpr std::size_t scratch = 16 * 1024;
    // Leave five bytes of the next header, then a whole header plus
    // three body bytes, at the first full scratch boundary.
    for (const auto firstBytes :
         {scratch - 13 - 5, scratch - 13 - 13 - 3})
    {
        SCOPED_TRACE(firstBytes);
        BufferedReceiver receiver;
        const std::string large(firstBytes, 'b');
        const std::string split(513, 's');
        std::string wire = wireFrame(
            MultiplexFrameKind::Request,
            1,
            large
        );
        wire += wireFrame(MultiplexFrameKind::Request, 2, split);
        wire += wireFrame(MultiplexFrameKind::Cancel, 2);
        wire += wireFrame(
            MultiplexFrameKind::Request,
            3,
            "after-boundary"
        );
        receiver.write(wire);
        receiver.channel->start();
        ASSERT_TRUE(receiver.until(
            [&] { return receiver.frames.size() == 4; }
        ));
        EXPECT_EQ(receiver.frames[0].callId, 1u);
        EXPECT_EQ(receiver.frames[0].payload, large);
        EXPECT_EQ(receiver.frames[1].callId, 2u);
        EXPECT_EQ(receiver.frames[1].payload, split);
        EXPECT_EQ(
            receiver.frames[2].kind,
            MultiplexFrameKind::Cancel
        );
        EXPECT_EQ(receiver.frames[2].callId, 2u);
        EXPECT_TRUE(receiver.frames[2].payload.empty());
        EXPECT_EQ(receiver.frames[3].callId, 3u);
        EXPECT_EQ(receiver.frames[3].payload, "after-boundary");
        EXPECT_TRUE(receiver.closed.empty());
    }
}

TEST(
    MultiplexedChannel,
    ReceiveStopRetiresBufferedSuffixBeforeClosedCallback
)
{
    bool receiving = false;
    BufferedReceiver receiver;
    receiver.onReceive = [&]
    {
        receiving = true;
        receiver.channel->stop();
        receiver.io.poll();
        EXPECT_TRUE(receiver.closed.empty());
        EXPECT_FALSE(receiver.channel->stats().stopped);
        receiving = false;
    };
    receiver.onClosed = [&] { EXPECT_FALSE(receiving); };
    std::string wire;
    for (std::uint64_t i = 1; i <= 32; ++i)
        wire += wireFrame(
            MultiplexFrameKind::Request,
            i,
            "normal-stop"
        );
    receiver.write(wire);
    receiver.channel->start();
    ASSERT_TRUE(receiver.until(
        [&] { return receiver.channel->stats().stopped; }
    ));
    ASSERT_EQ(receiver.frames.size(), 1u);
    EXPECT_EQ(receiver.frames.front().callId, 1u);
    EXPECT_EQ(receiver.closed.size(), 1u);
}
} // namespace
