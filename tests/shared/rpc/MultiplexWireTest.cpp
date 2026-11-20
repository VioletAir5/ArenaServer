#include <algorithm>
#include <array>
#include <chrono>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

#include "rpc/MultiplexedChannel.h"

namespace
{
using namespace std::chrono_literals;
using namespace arena::internal_rpc;
using Tcp = boost::asio::ip::tcp;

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
} // namespace
