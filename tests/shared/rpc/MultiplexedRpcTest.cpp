#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/ip/tcp.hpp>
#include <gtest/gtest.h>

#include "logging/StructuredLog.h"
#include "rpc/MultiplexedClient.h"
#include "rpc/MultiplexedServer.h"
#include "tracing/Tracer.h"

namespace arena::internal_rpc
{
namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;

arena::rpc::Response success(std::string payload)
{
    arena::rpc::Response result;
    result.set_status(arena::rpc::OK);
    result.set_payload(std::move(payload));
    return result;
}

struct ReceivedCall
{
    arena::rpc::Request request;
    Context context;
    Clock::time_point entered;
};

/** @brief Keeps one authenticated native pair and all business
 * completions alive through drain. */
struct NativePair
{
    boost::asio::io_context io;
    std::vector<ReceivedCall> received;
    std::vector<arena::rpc::Response> replies;
    std::vector<Server::Completion> held;
    std::size_t cancellationSignals{0};
    std::unique_ptr<MultiplexedClient> client;
    std::unique_ptr<MultiplexedServer> server;

    explicit NativePair(
        std::size_t maxServerActive = 4,
        std::size_t resultWindow = 0,
        std::size_t offerWindow = 0,
        std::shared_ptr<logging::StructuredLog> diagnostics = {},
        std::shared_ptr<arena::metrics::Registry> clientMetrics = {},
        std::shared_ptr<arena::metrics::Registry> serverMetrics = {},
        std::shared_ptr<arena::tracing::Tracer> tracer = {}
    )
    {
        Tcp::acceptor listener(
            io,
            {boost::asio::ip::address_v4::loopback(), 0}
        );
        Tcp::socket front(io), back(io);
        front.connect(listener.local_endpoint());
        listener.accept(back);
        listener.close();
        const MultiplexedChannel::Limits limits{4096, 32, 131488};
        Server::Config config;
        config.service = "auth";
        config.callerTokens = {{"lobby", std::string(32, 's')}};
        config.maxActive = maxServerActive;
        config.maxFrame = 4096;
        config.maxBudget = 1000ms;
        config.diagnostics = std::move(diagnostics);
        config.metrics = std::move(serverMetrics);
        config.tracer = std::move(tracer);
        Server::Handlers handlers{
            {"auth.echo",
             [this](auto request, Context context, auto complete)
                 -> Server::Cancellation
             {
                 auto admission = std::move(context.resultAdmission);
                 received.push_back(
                     {std::move(request),
                      std::move(context),
                      Clock::now()}
                 );
                 const auto payload = received.back().request.payload(
                 );
                 if (admission)
                 {
                     if (!admission->reserve())
                     {
                         arena::rpc::Response response;
                         response.set_status(arena::rpc::OVERLOADED);
                         complete(std::move(response));
                         return {};
                     }
                     admission->accepted();
                 }
                 if (payload.starts_with("held/"))
                 {
                     held.push_back(std::move(complete));
                     return [this] { ++cancellationSignals; };
                 }
                 complete(success(payload));
                 return {};
             }}};
        client = std::make_unique<MultiplexedClient>(
            std::move(front),
            MultiplexedClient::Config{
                offerWindow ? maxServerActive : 8,
                limits,
                offerWindow,
                std::move(clientMetrics)}
        );
        server = std::make_unique<MultiplexedServer>(
            std::move(back),
            std::move(config),
            std::move(handlers),
            limits,
            resultWindow
        );
        client->start();
        server->start();
        io.poll();
    }

    bool until(
        const std::function<bool()>& predicate,
        std::chrono::milliseconds timeout = 2s
    )
    {
        const auto end = Clock::now() + timeout;
        while (!predicate() && Clock::now() < end)
        {
            io.restart();
            io.run_for(1ms);
        }
        return predicate();
    }

    std::expected<MultiplexedClient::Cancellation, arena::rpc::Status>
    call(
        std::string payload,
        std::string correlation,
        Clock::time_point deadline,
        std::chrono::milliseconds timeout = 1000ms,
        std::optional<arena::tracing::TraceParent> traceParent = {}
    )
    {
        arena::rpc::Request request;
        request.set_protocol_version(protocolVersion);
        request.set_method("auth.echo");
        request.set_service_token(std::string(32, 's'));
        request.set_caller_service("lobby");
        request.set_target_service("auth");
        request.add_service_path("gateway");
        request.add_service_path("lobby");
        request.set_payload(std::move(payload));
        Options options;
        options.timeout = timeout;
        options.context = Context{
            deadline,
            std::move(correlation),
            {"gateway", "lobby"},
            {},
            traceParent};
        return client->call(
            std::move(request),
            std::move(options),
            [this](arena::rpc::Response reply)
            { replies.push_back(std::move(reply)); }
        );
    }

    void release(std::size_t index, std::string payload)
    {
        ASSERT_LT(index, held.size());
        ASSERT_TRUE(held[index]);
        auto complete = std::move(held[index]);
        complete(success(std::move(payload)));
    }

    void stopAndDrain()
    {
        client->stop();
        server->stop();
        // Cancellation retires a response, but only real Completion
        // ends business ownership.
        for (auto& completion : held)
            if (completion)
            {
                auto complete = std::move(completion);
                complete(success("normal-teardown"));
            }
        EXPECT_TRUE(until(
            [this] {
                return client->stats().stopped &&
                       server->stats().stopped;
            }
        ));
        EXPECT_EQ(client->stats().active, 0u);
        EXPECT_EQ(server->stats().active, 0u);
    }

    ~NativePair()
    {
        stopAndDrain();
        client.reset();
        server.reset();
        io.restart();
        io.poll();
    }
};
} // namespace

TEST(
    MultiplexedRpc,
    BothSidesCountTerminalResultsAndOnlyClientCountsLocalRefusal
)
{
    using arena::metrics::Registry;
    using arena::metrics::Service;
    auto clientMetrics = std::make_shared<Registry>(Service::Lobby);
    auto serverMetrics = std::make_shared<Registry>(Service::Auth);
    NativePair pair(4, 2, 1, {}, clientMetrics, serverMetrics);
    const auto deadline = Clock::now() + 800ms;
    ASSERT_TRUE(pair.call("first", "first", deadline));
    const auto refused = pair.call("second", "second", deadline);
    ASSERT_FALSE(refused);
    ASSERT_EQ(refused.error(), arena::rpc::OVERLOADED);
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 1; }));
    ASSERT_EQ(pair.replies.front().status(), arena::rpc::OK);
    pair.stopAndDrain();

    const auto client = clientMetrics->expose();
    const auto server = serverMetrics->expose();
    EXPECT_NE(
        client.find("arena_rpc_client_duration_seconds_count{service="
                    "\"lobby\"} 2\n"),
        std::string::npos
    );
    EXPECT_NE(
        client.find("arena_rpc_client_results_total{service="
                    "\"lobby\",status=\"4\"} 1\n"),
        std::string::npos
    );
    EXPECT_NE(
        server.find("arena_rpc_server_duration_seconds_count{service="
                    "\"auth\"} 1\n"),
        std::string::npos
    );
    EXPECT_NE(
        server.find("arena_rpc_server_results_total{service=\"auth\","
                    "status=\"0\"} 1\n"),
        std::string::npos
    );
}

TEST(MultiplexedRpc, PlayerPseudonymStaysInTheServerResultLog)
{
    std::string records;
    auto logger = std::make_shared<logging::StructuredLog>(
        logging::StructuredLog::Config{logging::Service::Auth},
        [&](std::string_view bytes)
        {
            records.append(bytes);
            return logging::WriteResult{
                bytes.size(),
                logging::WriteState::Progress};
        }
    );
    std::array<unsigned char, 32> key{};
    key.fill(0x47);
    const auto player = logging::PlayerHasher(key).hash(42);
    ASSERT_TRUE(player);
    NativePair pair(4, 0, 0, logger);
    const auto trace = logging::makeTraceId(46, 56, 1201);
    ASSERT_TRUE(trace);
    ASSERT_TRUE(pair.call(
        "held/player",
        std::string(trace->view()),
        Clock::now() + 800ms
    ));
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 1; }));
    auto complete = std::move(pair.held.front());
    complete(Server::Reply{success("original reply"), *player});
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 1; }));
    ASSERT_EQ(pair.replies.front().status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies.front().payload(), "original reply");
    EXPECT_EQ(
        pair.replies.front().SerializeAsString().find(player->view()),
        std::string::npos
    );
    ASSERT_TRUE(
        pair.call("anonymous", "anonymous", Clock::now() + 800ms)
    );
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 2; }));
    logger->drain();
    const auto firstEnd = records.find('\n');
    ASSERT_NE(firstEnd, std::string::npos);
    EXPECT_NE(
        records.substr(0, firstEnd).find(player->view()),
        std::string::npos
    );
    EXPECT_EQ(
        records.substr(firstEnd + 1).find(player->view()),
        std::string::npos
    );
    EXPECT_NE(
        records.substr(firstEnd + 1).find("\"player_hash\":null"),
        std::string::npos
    );
}

TEST(
    MultiplexedRpc,
    AuthenticatedCallsKeepTheirContextAndCompleteOutOfOrder
)
{
    NativePair pair;
    const auto parentDeadline = Clock::now() + 800ms;
    constexpr auto parent =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const auto first = pair.call(
        "held/first",
        "multiplex-first",
        parentDeadline,
        1000ms,
        arena::tracing::parseTraceParent(parent)
    );
    const auto second = pair.call(
        "second",
        "multiplex-second",
        parentDeadline
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.received.size() == 2 &&
                   pair.replies.size() == 1 &&
                   pair.server->stats().active == 1 &&
                   pair.server->stats().completed == 1;
        }
    ));
    EXPECT_EQ(pair.received[0].request.payload(), "held/first");
    EXPECT_EQ(pair.received[1].request.payload(), "second");
    EXPECT_EQ(pair.received[0].request.traceparent(), parent);
    ASSERT_TRUE(pair.received[0].context.traceParent);
    EXPECT_EQ(pair.received[0].context.traceParent->view(), parent);
    EXPECT_TRUE(pair.received[1].request.traceparent().empty());
    EXPECT_FALSE(pair.received[1].context.traceParent);
    const auto firstId = pair.received[0].request.request_id();
    const auto secondId = pair.received[1].request.request_id();
    EXPECT_NE(firstId, 0u);
    EXPECT_NE(secondId, 0u);
    EXPECT_NE(firstId, secondId);
    for (const auto& call : pair.received)
    {
        EXPECT_TRUE(call.request.service_token().empty());
        EXPECT_EQ(call.request.protocol_version(), protocolVersion);
        EXPECT_EQ(call.request.caller_service(), "lobby");
        EXPECT_EQ(call.request.target_service(), "auth");
        EXPECT_EQ(
            call.context.correlationId,
            call.request.correlation_id()
        );
        EXPECT_EQ(
            call.context.servicePath,
            (std::vector<std::string>{"gateway", "lobby", "auth"})
        );
        EXPECT_GT(call.context.deadline, call.entered);
        // The absolute wire clock is millisecond-granular; it cannot
        // grant a fresh full second.
        EXPECT_LE(call.context.deadline, parentDeadline + 5ms);
        EXPECT_LE(call.context.deadline - call.entered, 805ms);
    }
    EXPECT_EQ(pair.replies[0].status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies[0].request_id(), secondId);
    EXPECT_EQ(pair.replies[0].correlation_id(), "multiplex-second");
    EXPECT_EQ(pair.replies[0].protocol_version(), protocolVersion);
    EXPECT_EQ(pair.replies[0].payload(), "second");
    EXPECT_EQ(pair.server->stats().active, 1u);
    EXPECT_EQ(pair.server->stats().completed, 1u);

    pair.release(0, "first-released");
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 2 &&
                   pair.server->stats().active == 0;
        }
    ));
    EXPECT_EQ(pair.replies[1].status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies[1].request_id(), firstId);
    EXPECT_EQ(pair.replies[1].correlation_id(), "multiplex-first");
    EXPECT_EQ(pair.replies[1].protocol_version(), protocolVersion);
    EXPECT_EQ(pair.replies[1].payload(), "first-released");
    EXPECT_EQ(pair.server->stats().accepted, 2u);
    EXPECT_EQ(pair.server->stats().completed, 2u);
    EXPECT_EQ(pair.server->stats().cancelled, 0u);
    pair.stopAndDrain();
    EXPECT_EQ(pair.replies.size(), 2u);
}

TEST(MultiplexedRpc, AuthenticatedSpanFinishesWhenHeldCallIsCancelled)
{
    auto tracer = std::make_shared<arena::tracing::Tracer>(
        arena::tracing::Service::Auth,
        [](std::string_view record)
        {
            return arena::logging::WriteResult{
                record.size(),
                arena::logging::WriteState::Progress};
        }
    );
    NativePair pair(4, 0, 0, {}, {}, {}, tracer);
    const auto parent = arena::tracing::parseTraceParent(
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    );
    ASSERT_TRUE(parent);
    const auto entered = pair.call(
        "held/traced",
        "span-cancel",
        Clock::now() + 1s,
        1s,
        parent
    );
    ASSERT_TRUE(entered);
    ASSERT_TRUE(pair.until([&] { return pair.received.size() == 1; })
    );
    ASSERT_TRUE(pair.received.front().context.traceParent);
    const auto& child = *pair.received.front().context.traceParent;
    EXPECT_EQ(child.traceId(), parent->traceId());
    EXPECT_NE(child.parentId(), parent->parentId());
    EXPECT_EQ(tracer->stats().started, 1u);
    EXPECT_EQ(tracer->stats().exported, 0u);
    (*entered)();
    ASSERT_TRUE(
        pair.until([&] { return tracer->stats().exported == 1; })
    );
    pair.release(0, "late");
    ASSERT_TRUE(
        pair.until([&] { return pair.server->stats().active == 0; })
    );
    EXPECT_EQ(tracer->stats().exported, 1u);
    EXPECT_EQ(tracer->stats().dropped, 0u);
}

TEST(
    MultiplexedRpc,
    CancelledCallRetainsServerCapacityWhileAnotherCallSucceeds
)
{
    NativePair pair(2);
    auto cancelled = pair.call(
        "held/cancelled",
        "cancelled-call",
        Clock::now() + 1s
    );
    ASSERT_TRUE(cancelled);
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 1; }));
    (*cancelled)();
    (*cancelled)();
    const auto independent = pair.call(
        "independent",
        "independent-call",
        Clock::now() + 1s
    );
    ASSERT_TRUE(independent);
    ASSERT_TRUE(pair.until(
        [&] {
            return pair.replies.size() == 2 &&
                   pair.cancellationSignals == 1;
        }
    ));
    std::size_t cancelledReplies = 0, successfulReplies = 0;
    for (const auto& reply : pair.replies)
        if (reply.correlation_id() == "cancelled-call")
        {
            ++cancelledReplies;
            EXPECT_EQ(reply.status(), arena::rpc::CANCELLED);
        }
        else
        {
            ++successfulReplies;
            EXPECT_EQ(reply.correlation_id(), "independent-call");
            EXPECT_EQ(reply.status(), arena::rpc::OK);
            EXPECT_EQ(reply.payload(), "independent");
        }
    EXPECT_EQ(cancelledReplies, 1u);
    EXPECT_EQ(successfulReplies, 1u);
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.server->stats().completed == 1 &&
                   pair.server->stats().active == 1;
        }
    ));
    EXPECT_EQ(pair.server->stats().active, 1u);

    const auto occupied = pair.call(
        "held/second",
        "second-held-call",
        Clock::now() + 1s
    );
    ASSERT_TRUE(occupied);
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 2; }));
    EXPECT_EQ(pair.server->stats().active, 2u);
    const auto full = pair.call(
        "capacity-probe",
        "capacity-probe",
        Clock::now() + 1s
    );
    ASSERT_TRUE(full);
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 3; }));
    EXPECT_EQ(pair.replies.back().correlation_id(), "capacity-probe");
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OVERLOADED);
    EXPECT_EQ(pair.received.size(), 3u);
    EXPECT_EQ(pair.server->stats().accepted, 3u);
    EXPECT_EQ(pair.server->stats().active, 2u);

    pair.release(0, "cancelled-business-ended");
    ASSERT_TRUE(
        pair.until([&] { return pair.server->stats().active == 1; })
    );
    EXPECT_EQ(pair.replies.size(), 3u);
    pair.release(1, "second-released");
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 4 &&
                   pair.server->stats().active == 0;
        }
    ));
    EXPECT_EQ(
        pair.replies.back().correlation_id(),
        "second-held-call"
    );
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies.back().payload(), "second-released");
    EXPECT_EQ(pair.server->stats().completed, 3u);
    EXPECT_EQ(pair.server->stats().cancelled, 1u);
    pair.stopAndDrain();
    EXPECT_EQ(pair.replies.size(), 4u);
    EXPECT_EQ(pair.cancellationSignals, 1u);
}

TEST(
    MultiplexedRpc,
    BusinessDeadlineRetainsCapacityUntilActualCompletion
)
{
    NativePair pair(1);
    const auto expired = pair.call(
        "held/deadline",
        "deadline-call",
        Clock::now() + 500ms,
        40ms
    );
    ASSERT_TRUE(expired);
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 1; }));
    EXPECT_LE(
        pair.received[0].context.deadline - pair.received[0].entered,
        45ms
    );
    ASSERT_TRUE(pair.until(
        [&] {
            return pair.replies.size() == 1 &&
                   pair.cancellationSignals == 1;
        }
    ));
    EXPECT_EQ(
        pair.replies[0].status(),
        arena::rpc::DEADLINE_EXCEEDED
    );
    EXPECT_EQ(pair.replies[0].correlation_id(), "deadline-call");
    EXPECT_EQ(pair.server->stats().active, 1u);
    EXPECT_EQ(pair.server->stats().completed, 0u);
    const auto full = pair.call(
        "capacity-probe",
        "still-full",
        Clock::now() + 1s
    );
    ASSERT_TRUE(full);
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 2; }));
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OVERLOADED);
    EXPECT_EQ(pair.received.size(), 1u);
    pair.release(0, "deadline-business-ended");
    ASSERT_TRUE(
        pair.until([&] { return pair.server->stats().active == 0; })
    );
    EXPECT_EQ(pair.replies.size(), 2u);

    const auto recovered = pair.call(
        "after-deadline",
        "after-deadline",
        Clock::now() + 1s
    );
    ASSERT_TRUE(recovered);
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 3 &&
                   pair.server->stats().active == 0;
        }
    ));
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies.back().correlation_id(), "after-deadline");
    EXPECT_EQ(pair.replies.back().payload(), "after-deadline");
    EXPECT_EQ(pair.server->stats().accepted, 2u);
    EXPECT_EQ(pair.server->stats().completed, 2u);
    EXPECT_EQ(pair.server->stats().cancelled, 1u);
    pair.stopAndDrain();
    EXPECT_EQ(pair.replies.size(), 3u);
}
TEST(
    MultiplexedRpc, AdmissionReturnsOfferWhileFinalResultKeepsItsLoan
)
{
    NativePair pair(3, 2, 1);
    const auto deadline = Clock::now() + 1s;
    ASSERT_TRUE(pair.call("held/first", "first", deadline));
    ASSERT_EQ(pair.client->stats().pendingOffers, 1u);
    const auto blocked = pair.call(
        "not sent",
        "offer-window-full",
        deadline
    );
    ASSERT_FALSE(blocked);
    EXPECT_EQ(blocked.error(), arena::rpc::OVERLOADED);
    EXPECT_EQ(pair.client->stats().offerCredits.offerFull, 1u);
    ASSERT_TRUE(pair.until(
        [&] { return pair.client->stats().admissionNotices == 1; }
    ));
    EXPECT_EQ(pair.client->stats().pendingOffers, 0u);
    EXPECT_EQ(pair.client->stats().active, 1u);
    EXPECT_EQ(pair.server->stats().reservedResults, 1u);
    EXPECT_TRUE(pair.replies.empty());

    ASSERT_TRUE(pair.call("held/second", "second", deadline));
    ASSERT_TRUE(pair.until(
        [&] { return pair.client->stats().admissionNotices == 2; }
    ));
    EXPECT_EQ(pair.server->stats().reservedResults, 2u);
    EXPECT_TRUE(pair.replies.empty());

    ASSERT_TRUE(pair.call("normal/third", "third", deadline));
    ASSERT_TRUE(pair.until([&] { return pair.replies.size() == 1; }));
    EXPECT_EQ(pair.replies.front().correlation_id(), "third");
    EXPECT_EQ(pair.replies.front().status(), arena::rpc::OVERLOADED);
    EXPECT_EQ(pair.server->stats().reservedResults, 2u);
    EXPECT_EQ(pair.client->stats().pendingOffers, 0u);

    pair.release(0, "first result");
    pair.release(1, "second result");
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 3 &&
                   pair.server->stats().active == 0;
        }
    ));
    EXPECT_EQ(pair.replies[1].correlation_id(), "first");
    EXPECT_EQ(pair.replies[1].payload(), "first result");
    EXPECT_EQ(pair.replies[2].correlation_id(), "second");
    EXPECT_EQ(pair.replies[2].payload(), "second result");

    ASSERT_TRUE(pair.call("normal/fourth", "fourth", deadline));
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 4 &&
                   pair.server->stats().active == 0;
        }
    ));
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OK);
    EXPECT_EQ(pair.replies.back().correlation_id(), "fourth");
    EXPECT_EQ(pair.client->stats().admissionNotices, 3u);
    const auto credits = pair.client->stats().offerCredits;
    EXPECT_EQ(credits.acquired, 4u);
    EXPECT_EQ(credits.decided, 4u);
    EXPECT_EQ(credits.drained, 0u);
    EXPECT_EQ(credits.peakPending, 1u);
    EXPECT_EQ(credits.activeFull, 0u);
    EXPECT_EQ(credits.outboxFull, 0u);
    EXPECT_GT(credits.maxResidenceNanos, 0u);
    EXPECT_GE(credits.residenceNanos, credits.maxResidenceNanos);
    EXPECT_EQ(pair.server->stats().admissionNotices, 3u);
    EXPECT_EQ(pair.server->stats().reservedResults, 0u);
    EXPECT_EQ(pair.client->stats().pendingOffers, 0u);
    pair.stopAndDrain();
}

TEST(MultiplexedRpc, ANewEarlierDeadlineRearmsWithoutWaitingForAReply)
{
    NativePair pair;
    ASSERT_TRUE(pair.call("held/long", "long", Clock::now() + 1s));
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 1; }));
    ASSERT_TRUE(pair.call("held/short", "short", Clock::now() + 40ms)
    );
    ASSERT_TRUE(pair.until([&] { return pair.held.size() == 2; }));
    ASSERT_TRUE(
        pair.until([&] { return pair.replies.size() == 1; }, 400ms)
    );
    EXPECT_EQ(pair.replies.front().correlation_id(), "short");
    EXPECT_EQ(
        pair.replies.front().status(),
        arena::rpc::DEADLINE_EXCEEDED
    );

    pair.release(0, "long result");
    pair.release(1, "short result");
    ASSERT_TRUE(pair.until(
        [&]
        {
            return pair.replies.size() == 2 &&
                   pair.client->stats().active == 0;
        }
    ));
    EXPECT_EQ(pair.replies.back().correlation_id(), "long");
    EXPECT_EQ(pair.replies.back().status(), arena::rpc::OK);
    pair.stopAndDrain();
}
} // namespace arena::internal_rpc
