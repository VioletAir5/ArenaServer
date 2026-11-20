#include "rpc/MultiplexedChannel.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/error.hpp>
#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>
#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/post.hpp>
#include <gtest/gtest.h>

namespace arena::internal_rpc
{
namespace
{
using namespace std::chrono_literals;
using Tcp = boost::asio::ip::tcp;
using Clock = std::chrono::steady_clock;
using Limits = MultiplexedChannel::Limits;

/** @brief Owns one actual loopback pair and its io_context. */
struct ConnectedChannels
{
    boost::asio::io_context io;
    std::vector<MultiplexFrame> requests, responses;
    std::vector<boost::system::error_code> clientClosed, serverClosed;
    std::function<void(const MultiplexFrame&)> receiveRequest,
        receiveResponse;
    std::unique_ptr<MultiplexedChannel> client, server;

    explicit ConnectedChannels(Limits limits = {128, 128, 18048})
    {
        Tcp::acceptor listener(
            io,
            {boost::asio::ip::address_v4::loopback(), 0}
        );
        Tcp::socket front(io), back(io);
        front.connect(listener.local_endpoint());
        listener.accept(back);
        // There is no listener or connection factory after this one
        // accept. Every request, reply and Cancel uses this socket
        // pair.
        listener.close();
        client = std::make_unique<MultiplexedChannel>(
            std::move(front),
            MultiplexSide::Client,
            limits,
            [this](MultiplexFrame frame)
            {
                responses.push_back(std::move(frame));
                if (receiveResponse)
                    receiveResponse(responses.back());
            },
            [this](auto error) { clientClosed.push_back(error); }
        );
        server = std::make_unique<MultiplexedChannel>(
            std::move(back),
            MultiplexSide::Server,
            limits,
            [this](MultiplexFrame frame)
            {
                requests.push_back(std::move(frame));
                if (receiveRequest)
                    receiveRequest(requests.back());
            },
            [this](auto error) { serverClosed.push_back(error); }
        );
    }

    template <class Function> void onOwner(Function function)
    {
        boost::asio::post(io, std::move(function));
        io.restart();
        io.poll();
    }
    bool until(
        const std::function<bool()>& condition,
        std::chrono::milliseconds timeout = 2s
    )
    {
        const auto end = Clock::now() + timeout;
        while (!condition() && Clock::now() < end)
        {
            io.restart();
            io.run_for(1ms);
        }
        return condition();
    }
    void start()
    {
        onOwner(
            [this]
            {
                client->start();
                server->start();
            }
        );
    }
    void stopBoth()
    {
        onOwner(
            [this]
            {
                client->stop();
                server->stop();
            }
        );
    }
    void expectStopped()
    {
        ASSERT_TRUE(until(
            [&]
            {
                return client->stats().stopped &&
                       server->stats().stopped &&
                       clientClosed.size() == 1 &&
                       serverClosed.size() == 1;
            }
        ));
        for (const auto* channel : {client.get(), server.get()})
        {
            EXPECT_FALSE(channel->stats().accepting);
            EXPECT_TRUE(channel->stats().stopped);
            EXPECT_EQ(channel->stats().pendingFrames, 0u);
            EXPECT_EQ(channel->stats().pendingBytes, 0u);
        }
        EXPECT_EQ(
            clientClosed.front(),
            boost::asio::error::operation_aborted
        );
        EXPECT_EQ(
            serverClosed.front(),
            boost::asio::error::operation_aborted
        );
    }
    ~ConnectedChannels()
    {
        stopBoth();
        expectStopped();
        client.reset();
        server.reset();
        io.restart();
        io.poll();
    }
};
} // namespace

TEST(MultiplexedChannel, ManyCallIdsShareOneAcceptedSocket)
{
    ConnectedChannels pair;
    pair.receiveRequest = [&](const MultiplexFrame& frame)
    {
        EXPECT_EQ(frame.kind, MultiplexFrameKind::Request);
        const auto sent = pair.server->trySend(
            MultiplexFrameKind::Response,
            frame.callId,
            frame.payload
        );
        EXPECT_TRUE(sent);
    };
    pair.start();
    constexpr std::uint64_t first = std::uint64_t{1} << 40;
    constexpr std::size_t count = 64;
    pair.onOwner(
        [&]
        {
            for (std::size_t i = 0; i < count; ++i)
            {
                std::string payload = "request/" + std::to_string(i);
                const auto sent = pair.client->trySend(
                    MultiplexFrameKind::Request,
                    first + i,
                    payload
                );
                EXPECT_TRUE(sent) << i;
                // The input view must not escape successful
                // admission.
                payload.assign(payload.size(), 'x');
            }
        }
    );
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.requests.size() == count &&
                   pair.responses.size() == count;
        }
    ));
    for (std::size_t i = 0; i < count; ++i)
    {
        EXPECT_EQ(pair.requests[i].kind, MultiplexFrameKind::Request);
        EXPECT_EQ(pair.requests[i].callId, first + i);
        EXPECT_EQ(
            pair.requests[i].payload,
            "request/" + std::to_string(i)
        );
        EXPECT_EQ(
            pair.responses[i].kind,
            MultiplexFrameKind::Response
        );
        EXPECT_EQ(pair.responses[i].callId, first + i);
        EXPECT_EQ(
            pair.responses[i].payload,
            "request/" + std::to_string(i)
        );
    }
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.client->stats().pendingFrames == 0 &&
                   pair.server->stats().pendingFrames == 0;
        }
    ));
    EXPECT_TRUE(pair.clientClosed.empty());
    EXPECT_TRUE(pair.serverClosed.empty());
}

TEST(MultiplexedChannel, LaterRepliesPassAHeldEarlierCall)
{
    ConnectedChannels pair;
    bool held = false;
    pair.receiveRequest = [&](const MultiplexFrame& frame)
    {
        EXPECT_EQ(frame.kind, MultiplexFrameKind::Request);
        if (frame.callId == 11)
            held = true;
        else
        {
            EXPECT_EQ(frame.callId, 12u);
            EXPECT_TRUE(pair.server->trySend(
                MultiplexFrameKind::Response,
                frame.callId,
                "later-completed"
            ));
        }
    };
    pair.start();
    pair.onOwner(
        [&]
        {
            EXPECT_TRUE(pair.client->trySend(
                MultiplexFrameKind::Request,
                11,
                "held"
            ));
            EXPECT_TRUE(pair.client->trySend(
                MultiplexFrameKind::Request,
                12,
                "later"
            ));
        }
    );
    ASSERT_TRUE(pair.until(
        [&]
        {
            return held && pair.requests.size() == 2 &&
                   pair.responses.size() == 1;
        }
    ));
    EXPECT_EQ(pair.responses[0].callId, 12u);
    EXPECT_EQ(pair.responses[0].payload, "later-completed");
    EXPECT_TRUE(pair.clientClosed.empty());
    EXPECT_TRUE(pair.serverClosed.empty());
    pair.onOwner(
        [&]
        {
            EXPECT_TRUE(pair.server->trySend(
                MultiplexFrameKind::Response,
                11,
                "held-completed"
            ));
        }
    );
    ASSERT_TRUE(pair.until([&] { return pair.responses.size() == 2; })
    );
    EXPECT_EQ(pair.responses[1].callId, 11u);
    EXPECT_EQ(pair.responses[1].payload, "held-completed");
}

TEST(MultiplexedChannel, CancelKeepsItsOrderBetweenRequests)
{
    ConnectedChannels pair;
    pair.receiveRequest = [&](const MultiplexFrame& frame)
    {
        if (frame.kind == MultiplexFrameKind::Request &&
            frame.callId == 22)
            EXPECT_TRUE(pair.server->trySend(
                MultiplexFrameKind::Response,
                22,
                "second-completed"
            ));
    };
    pair.start();
    pair.onOwner(
        [&]
        {
            EXPECT_TRUE(pair.client->trySend(
                MultiplexFrameKind::Request,
                21,
                "first"
            ));
            EXPECT_TRUE(
                pair.client->trySend(MultiplexFrameKind::Cancel, 21)
            );
            EXPECT_TRUE(pair.client->trySend(
                MultiplexFrameKind::Request,
                22,
                "second"
            ));
        }
    );
    ASSERT_TRUE(pair.until(
        [&] {
            return pair.requests.size() == 3 &&
                   pair.responses.size() == 1;
        }
    ));
    EXPECT_EQ(pair.requests[0].kind, MultiplexFrameKind::Request);
    EXPECT_EQ(pair.requests[0].callId, 21u);
    EXPECT_EQ(pair.requests[0].payload, "first");
    EXPECT_EQ(pair.requests[1].kind, MultiplexFrameKind::Cancel);
    EXPECT_EQ(pair.requests[1].callId, 21u);
    EXPECT_TRUE(pair.requests[1].payload.empty());
    EXPECT_EQ(pair.requests[2].kind, MultiplexFrameKind::Request);
    EXPECT_EQ(pair.requests[2].callId, 22u);
    EXPECT_EQ(pair.requests[2].payload, "second");
    EXPECT_EQ(pair.responses[0].callId, 22u);
    EXPECT_EQ(pair.responses[0].payload, "second-completed");
}

TEST(
    MultiplexedChannel,
    ExactQueuedFrameAndByteBoundsRecoverAndStopOnce
)
{
    // Independently exhaust frame count, then bytes. Both admit two
    // 13-byte prefixes plus two three-byte payloads, exactly 32
    // bytes.
    for (const auto limits : {Limits{64, 2, 128}, Limits{64, 8, 32}})
    {
        SCOPED_TRACE(limits.maxQueuedFrames);
        SCOPED_TRACE(limits.maxQueuedBytes);
        ConnectedChannels pair(limits);
        pair.onOwner(
            [&]
            {
                const auto beforeStart = pair.client->trySend(
                    MultiplexFrameKind::Request,
                    100,
                    "abc"
                );
                ASSERT_FALSE(beforeStart);
                EXPECT_EQ(
                    beforeStart.error(),
                    MultiplexSendError::Unavailable
                );
                pair.client->start();
                pair.server->start();
                const auto oversized = pair.client->trySend(
                    MultiplexFrameKind::Request,
                    100,
                    std::string(65, 'x')
                );
                ASSERT_FALSE(oversized);
                EXPECT_EQ(
                    oversized.error(),
                    MultiplexSendError::Invalid
                );
                EXPECT_TRUE(pair.client->trySend(
                    MultiplexFrameKind::Request,
                    101,
                    "abc"
                ));
                EXPECT_TRUE(pair.client->trySend(
                    MultiplexFrameKind::Request,
                    102,
                    "xyz"
                ));
                EXPECT_EQ(pair.client->stats().pendingFrames, 2u);
                EXPECT_EQ(pair.client->stats().pendingBytes, 32u);
                const auto full = pair.client->trySend(
                    MultiplexFrameKind::Request,
                    103,
                    "new"
                );
                ASSERT_FALSE(full);
                EXPECT_EQ(full.error(), MultiplexSendError::Capacity);
                EXPECT_EQ(pair.client->stats().pendingFrames, 2u);
                EXPECT_EQ(pair.client->stats().pendingBytes, 32u);
            }
        );
        ASSERT_TRUE(pair.until(
            [&]
            {
                return pair.requests.size() == 2 &&
                       pair.client->stats().pendingFrames == 0;
            }
        ));
        EXPECT_EQ(pair.client->stats().pendingBytes, 0u);
        pair.onOwner(
            [&]
            {
                EXPECT_TRUE(pair.client->trySend(
                    MultiplexFrameKind::Request,
                    103,
                    "new"
                ));
                EXPECT_EQ(pair.client->stats().pendingFrames, 1u);
                EXPECT_EQ(pair.client->stats().pendingBytes, 16u);
            }
        );
        ASSERT_TRUE(
            pair.until([&] { return pair.requests.size() == 3; })
        );
        EXPECT_EQ(pair.requests[2].callId, 103u);
        EXPECT_EQ(pair.requests[2].payload, "new");
        pair.stopBoth();
        pair.expectStopped();
        pair.onOwner(
            [&]
            {
                pair.client->stop();
                pair.server->stop();
                const auto afterStop = pair.client->trySend(
                    MultiplexFrameKind::Request,
                    104,
                    "after-stop"
                );
                ASSERT_FALSE(afterStop);
                EXPECT_EQ(
                    afterStop.error(),
                    MultiplexSendError::Unavailable
                );
            }
        );
        EXPECT_EQ(pair.clientClosed.size(), 1u);
        EXPECT_EQ(pair.serverClosed.size(), 1u);
        EXPECT_EQ(pair.client->stats().pendingFrames, 0u);
        EXPECT_EQ(pair.client->stats().pendingBytes, 0u);
    }
}

TEST(MultiplexedChannel, BatchedFramesPreserveFifoAcrossRingWrap)
{
    ConnectedChannels pair({128, 23, 4096, 250ms, 250ms});
    std::vector<MultiplexFrame> expected;
    pair.start();
    for (std::uint64_t round = 0; round < 6; ++round)
    {
        pair.onOwner(
            [&]
            {
                std::size_t bytes = 0;
                for (std::uint64_t i = 0; i < 19; ++i)
                {
                    const auto id = round * 32 + i + 1;
                    const auto
                        kind = i % 4 == 1
                                   ? MultiplexFrameKind::Cancel
                                   : MultiplexFrameKind::Request;
                    const auto
                        callId = kind == MultiplexFrameKind::Cancel
                                     ? id - 1
                                     : id;
                    const auto
                        payload = kind == MultiplexFrameKind::Cancel
                                      ? std::string{}
                                      : "ring/" + std::to_string(id);
                    ASSERT_TRUE(
                        pair.client->trySend(kind, callId, payload)
                    );
                    expected.push_back({kind, callId, payload});
                    bytes += MultiplexedChannel::framePrefixBytes +
                             payload.size();
                }
                EXPECT_EQ(pair.client->stats().pendingFrames, 19u);
                EXPECT_EQ(pair.client->stats().pendingBytes, bytes);
            }
        );
        ASSERT_TRUE(pair.until(
            [&]
            {
                return pair.requests.size() == expected.size() &&
                       !pair.client->stats().pendingFrames;
            }
        ));
        EXPECT_EQ(pair.client->stats().pendingBytes, 0u);
    }
    ASSERT_EQ(pair.requests.size(), expected.size());
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        EXPECT_EQ(pair.requests[i].kind, expected[i].kind) << i;
        EXPECT_EQ(pair.requests[i].callId, expected[i].callId) << i;
        EXPECT_EQ(pair.requests[i].payload, expected[i].payload) << i;
    }
}

TEST(
    MultiplexedChannel,
    BatchedWritesRetireEveryPhysicalLoanOutsideLock
)
{
    constexpr std::size_t count = 48;
    std::array<unsigned, count> releases{};
    std::array<std::weak_ptr<const void>, count> loans;
    ConnectedChannels pair({128, 64, 9024, 250ms, 250ms});
    struct Loan
    {
        std::function<void()> release;
        explicit Loan(std::function<void()> callback)
            : release(std::move(callback))
        {
        }
        ~Loan()
        {
            release();
        }
    };
    pair.start();
    pair.onOwner(
        [&]
        {
            for (std::size_t i = 0; i < count; ++i)
            {
                auto loan = std::make_shared<Loan>(
                    [&, i]
                    {
                        // stats takes the channel lock. Buffer
                        // retirement must release the physical loan
                        // outside that lock.
                        const auto state = pair.client->stats();
                        EXPECT_LE(state.pendingFrames, count);
                        ++releases[i];
                    }
                );
                loans[i] = loan;
                ASSERT_TRUE(pair.client->trySend(
                    MultiplexFrameKind::Request,
                    i + 1,
                    "loan/" + std::to_string(i),
                    loan
                ));
                loan.reset();
                EXPECT_FALSE(loans[i].expired());
            }
            EXPECT_EQ(pair.client->stats().pendingFrames, count);
        }
    );
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.requests.size() == count &&
                   !pair.client->stats().pendingFrames &&
                   std::all_of(
                       loans.begin(),
                       loans.end(),
                       [](const auto& loan) { return loan.expired(); }
                   );
        }
    ));
    for (std::size_t i = 0; i < count; ++i)
    {
        EXPECT_EQ(releases[i], 1u) << i;
        EXPECT_EQ(pair.requests[i].callId, i + 1) << i;
        EXPECT_EQ(
            pair.requests[i].payload,
            "loan/" + std::to_string(i)
        ) << i;
    }
    EXPECT_EQ(pair.client->stats().pendingBytes, 0u);
}

TEST(
    MultiplexedChannel, BatchedLargeHeadMakesProgressWithinByteBudget
)
{
    for (const auto size :
         {std::size_t{64 * 1024 - 13},
          std::size_t{64 * 1024 - 12},
          std::size_t{128 * 1024}})
    {
        SCOPED_TRACE(size);
        ConnectedChannels pair(
            {128 * 1024, 48, 256 * 1024, 250ms, 250ms}
        );
        std::vector<std::string> payloads{std::string(size, 'h')};
        for (std::size_t i = 0; i < 24; ++i)
            payloads.push_back("tail/" + std::to_string(i));
        pair.receiveRequest = [&](const MultiplexFrame& frame)
        {
            EXPECT_TRUE(pair.server->trySend(
                MultiplexFrameKind::Response,
                frame.callId,
                frame.payload
            ));
        };
        pair.start();
        pair.onOwner(
            [&]
            {
                for (std::size_t i = 0; i < payloads.size(); ++i)
                    ASSERT_TRUE(pair.client->trySend(
                        MultiplexFrameKind::Request,
                        i + 1,
                        payloads[i]
                    ));
                EXPECT_EQ(
                    pair.client->stats().pendingFrames,
                    payloads.size()
                );
            }
        );
        ASSERT_TRUE(pair.until(
            [&]
            {
                return pair.requests.size() == payloads.size() &&
                       pair.responses.size() == payloads.size() &&
                       !pair.client->stats().pendingFrames &&
                       !pair.server->stats().pendingFrames;
            }
        ));
        for (std::size_t i = 0; i < payloads.size(); ++i)
        {
            EXPECT_EQ(pair.requests[i].callId, i + 1) << i;
            EXPECT_EQ(pair.requests[i].payload, payloads[i]) << i;
            EXPECT_EQ(pair.responses[i].callId, i + 1) << i;
            EXPECT_EQ(pair.responses[i].payload, payloads[i]) << i;
        }
        EXPECT_EQ(pair.client->stats().pendingBytes, 0u);
        EXPECT_EQ(pair.server->stats().pendingBytes, 0u);
    }
}
TEST(
    MultiplexedChannel,
    ConcurrentProducersPreserveEveryCallOnTwoIoWorkers
)
{
    constexpr std::size_t producerCount = 4, callsPerProducer = 32;
    constexpr std::size_t total = producerCount * callsPerProducer;
    constexpr std::uint64_t first = std::uint64_t{1} << 40;
    std::atomic<std::size_t> admitted{0}, received{0};
    std::atomic<bool> rejected{false};
    ConnectedChannels pair({128, 1024, 144384});
    pair.receiveRequest = [&](const MultiplexFrame& frame)
    {
        if (frame.kind != MultiplexFrameKind::Request ||
            !pair.server->trySend(
                MultiplexFrameKind::Response,
                frame.callId,
                frame.payload
            ))
            rejected.store(true);
    };
    pair.receiveResponse = [&](const MultiplexFrame& frame)
    {
        if (frame.kind != MultiplexFrameKind::Response)
            rejected.store(true);
        if (received.fetch_add(1) + 1 == total)
        {
            // This callback owns the client strand. Close its peer
            // first, then itself before the client's EOF can run.
            // The server still drains any final write completion.
            pair.server->stop();
            pair.client->stop();
        }
    };
    pair.start();
    auto work = boost::asio::make_work_guard(pair.io);
    std::array<std::jthread, 2> owners;
    struct DrainAndJoin
    {
        ConnectedChannels& pair;
        decltype(work)& workGuard;
        std::array<std::jthread, 2>& owners;
        ~DrainAndJoin()
        {
            pair.client->stop();
            pair.server->stop();
            workGuard.reset();
            for (auto& owner : owners)
                if (owner.joinable())
                    owner.join();
        }
    } drain{pair, work, owners};
    for (auto& owner : owners)
        owner = std::jthread([&] { pair.io.run(); });
    std::array<std::jthread, producerCount> producers;
    for (std::size_t producer = 0; producer < producerCount;
         ++producer)
        producers[producer] = std::jthread(
            [&, producer]
            {
                for (std::size_t i = 0; i < callsPerProducer; ++i)
                {
                    const auto index = producer * callsPerProducer +
                                       i;
                    std::string payload = "concurrent/" +
                                          std::to_string(index);
                    if (pair.client->trySend(
                            MultiplexFrameKind::Request,
                            first + index,
                            payload
                        ))
                        admitted.fetch_add(1);
                    else
                        rejected.store(true);
                    payload.assign(payload.size(), 'x');
                }
            }
        );
    for (auto& producer : producers)
        producer.join();
    const auto end = Clock::now() + 2s;
    while ((!pair.client->stats().stopped ||
            !pair.server->stats().stopped) &&
           Clock::now() < end)
        std::this_thread::sleep_for(1ms);
    // No callback vectors are observed until both executor threads
    // have joined. Stop and join still run on every assertion path.
    const bool normallyStopped = pair.client->stats().stopped &&
                                 pair.server->stats().stopped;
    if (!normallyStopped)
    {
        pair.client->stop();
        pair.server->stop();
    }
    work.reset();
    for (auto& owner : owners)
        owner.join();
    ASSERT_TRUE(normallyStopped);
    EXPECT_FALSE(rejected.load());
    EXPECT_EQ(admitted.load(), total);
    EXPECT_EQ(received.load(), total);
    ASSERT_EQ(pair.requests.size(), total);
    ASSERT_EQ(pair.responses.size(), total);
    const auto verify = [&](const std::vector<MultiplexFrame>& frames,
                            MultiplexFrameKind kind)
    {
        std::array<bool, total> seen{};
        for (const auto& frame : frames)
        {
            EXPECT_EQ(frame.kind, kind);
            ASSERT_GE(frame.callId, first);
            ASSERT_LT(frame.callId, first + total);
            const auto index = static_cast<std::size_t>(
                frame.callId - first
            );
            EXPECT_FALSE(seen[index]);
            seen[index] = true;
            EXPECT_EQ(
                frame.payload,
                "concurrent/" + std::to_string(index)
            );
        }
        EXPECT_TRUE(std::all_of(
            seen.begin(),
            seen.end(),
            [](bool value) { return value; }
        ));
    };
    verify(pair.requests, MultiplexFrameKind::Request);
    verify(pair.responses, MultiplexFrameKind::Response);
    pair.expectStopped();
}
} // namespace arena::internal_rpc
