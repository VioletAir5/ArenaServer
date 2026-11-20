#include "lobby/RoomClient.h"

#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <future>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/post.hpp>
#include <gtest/gtest.h>

#include "logging/StructuredLog.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"
#include "rpc/Server.h"

namespace
{
using namespace std::chrono_literals;
using Client = service::lobby::RoomClient;
namespace proto = arena::room;
namespace rw = service::room::wire;
template <class F> bool until(F f)
{
    const auto end = std::chrono::steady_clock::now() + 5s;
    while (!f() && std::chrono::steady_clock::now() < end)
        std::this_thread::sleep_for(1ms);
    return f();
}
struct Stack
{
    boost::asio::io_context io;
    std::filesystem::path directory;
    std::unique_ptr<service::room::RoomWorker> a, b;
    std::unique_ptr<Client> client;
    std::shared_ptr<arena::runtime::ConfigStore> config;
    std::thread runner;
    Stack(
        std::shared_ptr<arena::logging::StructuredLog>
            clientDiagnostics = {},
        std::shared_ptr<arena::logging::StructuredLog>
            workerDiagnostics = {}
    )
    {
        std::array<char, 80> name{};
        const std::string pattern = "/tmp/arena-room-client-XXXXXX";
        std::copy(pattern.begin(), pattern.end(), name.begin());
        if (!::mkdtemp(name.data()))
            throw std::runtime_error("temporary Room directory failed"
            );
        directory = name.data();
        service::room::RoomWorker::Config c;
        c.nodeId = "room-a";
        c.token = std::string(32, 'r');
        c.directory = directory / "a";
        c.diagnostics = std::move(workerDiagnostics);
        a = std::make_unique<service::room::RoomWorker>(
            io.get_executor(),
            c
        );
        c.nodeId = "room-b";
        c.directory = directory / "b";
        b = std::make_unique<service::room::RoomWorker>(
            io.get_executor(),
            c
        );
        auto snapshot = arena::runtime::ConfigSnapshot::parse(
            json(1, true, false)
        );
        if (!snapshot)
            throw std::runtime_error("Room discovery fixture rejected"
            );
        config = std::make_shared<arena::runtime::ConfigStore>(
            *snapshot
        );
        Client::Config cc;
        cc.nodes = {
            {"room-a",
             {boost::asio::ip::address_v4::loopback(), a->port()}},
            {"room-b",
             {boost::asio::ip::address_v4::loopback(), b->port()}}};
        cc.token = std::string(32, 'r');
        cc.runtime = config;
        cc.diagnostics = std::move(clientDiagnostics);
        client = std::make_unique<Client>(io.get_executor(), cc);
        runner = std::thread([this] { io.run(); });
        if (!until([&]
                   { return a->stats().ready && b->stats().ready; }))
        {
            client->stop();
            a->stop();
            b->stop();
            until(
                [&]
                {
                    return !client->inflight() &&
                           a->stats().stopped && b->stats().stopped;
                }
            );
            io.stop();
            runner.join();
            std::filesystem::remove_all(directory);
            throw std::runtime_error(
                "real Room workers did not become ready"
            );
        }
    }
    ~Stack()
    {
        client->stop();
        a->stop();
        b->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return !client->inflight() && a->stats().stopped &&
                       b->stats().stopped;
            }
        ));
        io.stop();
        if (runner.joinable())
            runner.join();
        client.reset();
        a.reset();
        b.reset();
        std::filesystem::remove_all(directory);
    }
    std::string
    json(unsigned version, bool includeB, bool poisonB) const
    {
        std::string text =
            "{\"version\":\"" + std::to_string(version) +
            "\",\"desiredReady\":true,\"drainGraceMs\":0,\"nodes\":["
            "{\"service\":\"room\",\"nodeId\":\"room-a\",\"host\":"
            "\"127.0.0.1\",\"port\":" +
            std::to_string(a->port()) + ",\"ready\":true}";
        if (includeB)
            text += ",{\"service\":\"room\",\"nodeId\":\"room-b\","
                    "\"host\":\"127.0.0.1\",\"port\":" +
                    std::to_string(poisonB ? a->port() : b->port()) +
                    ",\"ready\":true}";
        return text + "]}";
    }
    void reload(unsigned version, bool includeB, bool poisonB = false)
    {
        const auto next = arena::runtime::ConfigSnapshot::parse(
            json(version, includeB, poisonB)
        );
        if (!next || !config->publish(*next))
            throw std::runtime_error("Room discovery reload failed");
    }
    arena::internal_rpc::Context context() const
    {
        return {
            std::chrono::steady_clock::now() + 1s,
            "room-client-test",
            {"lobby"}};
    }
    template <class Reply, class Send>
    Client::Result<Reply> call(Send send)
    {
        auto result = std::make_shared<
            std::promise<Client::Result<Reply>>>();
        auto future = result->get_future();
        const auto admitted = send(
            [result](Client::Result<Reply> r)
            { result->set_value(std::move(r)); }
        );
        if (!admitted)
            return std::unexpected(admitted.error());
        if (future.wait_for(3s) != std::future_status::ready)
            throw std::runtime_error(
                "Room typed client completion timed out"
            );
        return future.get();
    }
    proto::CreateRequest createRequest(const std::string& worker
    ) const
    {
        proto::CreateRequest request;
        request.set_version(1);
        request.set_worker_id(worker);
        request.set_room_id(7);
        request.set_incarnation(19);
        auto* p = request.mutable_policy();
        p->set_max_commands(256);
        p->set_battle_duration_ticks(100);
        p->set_ready_timeout_ticks(600);
        p->set_result_retention_nanos(60'000'000'000);
        p->mutable_actor()->set_max_members(64);
        p->mutable_actor()->set_max_inputs_per_tick(256);
        p->mutable_actor()->set_history_ticks(200);
        p->mutable_actor()->set_position_limit(1000000);
        return request;
    }
    proto::ExecuteRequest execution(
        const std::string& worker,
        std::uint64_t epoch,
        const proto::Image& base,
        bool input
    ) const
    {
        service::room::RuntimeAuthorization auth{
            {service::room::PlayerId{42},
             service::room::SessionId{142},
             1},
            7,
            2,
            true};
        service::room::RuntimeCommand command;
        command
            .kind = input
                        ? service::room::RuntimeCommandKind::Input
                        : service::room::RuntimeCommandKind::Snapshot;
        command.caller = auth;
        command.incarnation = 19;
        command.sequence = input ? 1 : 0;
        command.dx = input ? 1 : 0;
        service::room::RuntimeCutoff cutoff;
        cutoff.roster = {auth};
        cutoff.currentAuthorizations = {auth};
        cutoff.nowNanos = static_cast<std::int64_t>(
                              base.logical_tick() + 1
                          ) *
                          50'000'000;
        cutoff.wallMillis = 1000 + base.logical_tick() * 50;
        const auto cmd = rw::encodeCommand(command),
                   tick = rw::encodeCutoff(cutoff);
        if (!cmd || !tick)
            throw std::runtime_error(
                "Room wire fixture encoding failed"
            );
        proto::ExecuteRequest request;
        request.set_version(1);
        request.set_worker_id(worker);
        request.set_owner_epoch(epoch);
        *request.mutable_base() = base;
        auto* op = request.add_operations();
        op->set_cursor(base.cursor() + 1);
        op->set_kind(proto::OP_COMMAND);
        op->set_payload(*cmd);
        op = request.add_operations();
        op->set_cursor(base.cursor() + 2);
        op->set_kind(proto::OP_TICK);
        op->set_logical_tick(base.logical_tick() + 1);
        op->set_payload(*tick);
        return request;
    }
    Client::Result<proto::CacheReceipt> activate(
        const std::string& worker,
        std::uint64_t epoch,
        std::uint64_t revision,
        const proto::Image& image,
        std::string transfer = {}
    )
    {
        proto::ActivateRequest request;
        request.set_version(1);
        request.set_worker_id(worker);
        request.set_owner_epoch(epoch);
        request.set_directory_revision(revision);
        request.set_transfer_id(std::move(transfer));
        *request.mutable_image() = image;
        return call<proto::CacheReceipt>(
            [&](auto cb)
            { return client->activate(request, context(), cb); }
        );
    }
};
TEST(
    RoomClientTest,
    KnownContextCorrelatesRealWorkerCreateActivateAndExecute
)
{
    namespace logging = arena::logging;
    std::string lobbyRecords, roomRecords;
    const auto logger =
        [](logging::Service service, std::string& records)
    {
        return std::make_shared<logging::StructuredLog>(
            logging::StructuredLog::Config{service, 64, 1},
            [&records](std::string_view record)
            {
                records.append(record);
                return logging::WriteResult{
                    record.size(),
                    logging::WriteState::Progress};
            }
        );
    };
    auto lobby = logger(logging::Service::Lobby, lobbyRecords);
    auto room = logger(logging::Service::Room, roomRecords);
    const auto trace = logging::makeTraceId(1, 2, 4242);
    ASSERT_TRUE(trace);
    {
        Stack s(lobby, room);
        // A caller-supplied canonical context, not a Gateway parent.
        const auto context = [&]
        {
            return arena::internal_rpc::Context{
                std::chrono::steady_clock::now() + 1s,
                std::string(trace->view()),
                {"lobby"}};
        };
        const auto worker = s.a->stats().workerId;
        const auto created = s.call<proto::CreateReply>(
            [&](auto cb) {
                return s.client
                    ->create(s.createRequest(worker), context(), cb);
            }
        );
        ASSERT_TRUE(created);
        proto::ActivateRequest activate;
        activate.set_version(1);
        activate.set_worker_id(worker);
        activate.set_owner_epoch(1);
        activate.set_directory_revision(1);
        *activate.mutable_image() = created->image();
        ASSERT_TRUE(s.call<proto::CacheReceipt>(
            [&](auto cb)
            { return s.client->activate(activate, context(), cb); }
        ));
        const auto executed = s.call<proto::ExecuteReply>(
            [&](auto cb)
            {
                return s.client->execute(
                    s.execution(worker, 1, created->image(), false),
                    context(),
                    cb
                );
            }
        );
        ASSERT_TRUE(executed);
        EXPECT_EQ(executed->image().physical_tick(), 1);
    }
    // Physical endpoint teardown precedes the final diagnostic drain.
    for (const auto& log : {lobby, room})
    {
        log->close();
        EXPECT_EQ(log->drain(4096).records, 3U);
        const auto stats = log->stats();
        EXPECT_EQ(stats.seen, 3U);
        EXPECT_EQ(stats.emitted, 3U);
        EXPECT_EQ(stats.pending, 0U);
        EXPECT_EQ(stats.dropped, 0U);
        EXPECT_EQ(stats.sinkFailures, 0U);
    }
    const auto check =
        [&](std::string_view records, std::string_view service)
    {
        std::size_t begin = 0;
        for (unsigned hop = 1; hop <= 3; ++hop)
        {
            const auto end = records.find('\n', begin);
            ASSERT_NE(end, std::string_view::npos);
            const auto line = records.substr(begin, end - begin);
            EXPECT_NE(
                line.find(
                    "\"service\":\"" + std::string(service) + "\""
                ),
                std::string_view::npos
            );
            EXPECT_NE(
                line.find(
                    "\"trace_id\":\"" + std::string(trace->view()) +
                    "\""
                ),
                std::string_view::npos
            );
            EXPECT_NE(
                line.find("\"request_id\":4242,"),
                std::string_view::npos
            );
            EXPECT_NE(
                line.find(
                    "\"rpc_request_id\":" + std::to_string(hop) + ","
                ),
                std::string_view::npos
            );
            EXPECT_NE(
                line.find("\"error_code\":0,"),
                std::string_view::npos
            );
            EXPECT_NE(
                line.find("\"player_hash\":null,"),
                std::string_view::npos
            );
            begin = end + 1;
        }
        EXPECT_EQ(begin, records.size());
    };
    check(lobbyRecords, "lobby");
    check(roomRecords, "room");
    const auto hex = [](std::string_view records)
    {
        constexpr char digits[] = "0123456789abcdef";
        std::string encoded;
        encoded.reserve(records.size() * 2);
        for (const unsigned char byte : records)
        {
            encoded.push_back(digits[byte >> 4]);
            encoded.push_back(digits[byte & 15]);
        }
        return encoded;
    };
    ::testing::Test::RecordProperty(
        "known_context_lobby_ndjson_hex",
        hex(lobbyRecords)
    );
    ::testing::Test::RecordProperty(
        "known_context_room_ndjson_hex",
        hex(roomRecords)
    );
}
TEST(RoomClientTest, ResolvesExactNodeAndNeverFallsBackToReadySibling)
{
    Stack s;
    const auto b = s.call<proto::HealthReply>(
        [&](auto cb)
        { return s.client->probe("room-b", s.context(), cb); }
    );
    ASSERT_TRUE(b);
    EXPECT_EQ(b->worker_id(), s.b->stats().workerId);
    s.reload(2, false);
    std::atomic<unsigned> callbacks{0};
    const auto missing = s.client->create(
        s.createRequest(b->worker_id()),
        s.context(),
        [&](auto) { ++callbacks; }
    );
    ASSERT_FALSE(missing);
    EXPECT_EQ(missing.error(), arena::rpc::UNAVAILABLE);
    EXPECT_EQ(callbacks, 0);
    EXPECT_EQ(s.client->inflight(), 0);
    const auto a = s.call<proto::HealthReply>(
        [&](auto cb)
        { return s.client->probe("room-a", s.context(), cb); }
    );
    ASSERT_TRUE(a);
    EXPECT_EQ(a->worker_id(), s.a->stats().workerId);
}
TEST(
    RoomClientTest,
    CapturesEndpointBeforeOwnerQueueAndRejectsWrongInstanceReply
)
{
    Stack s;
    std::promise<void> entered, go;
    auto release = go.get_future().share();
    boost::asio::post(
        s.io,
        [&]
        {
            entered.set_value();
            release.wait();
        }
    );
    const bool blocked = entered.get_future().wait_for(1s) ==
                         std::future_status::ready;
    if (!blocked)
    {
        go.set_value();
        FAIL() << "owner barrier did not enter";
    }
    auto reply = std::make_shared<
        std::promise<Client::Result<proto::HealthReply>>>();
    auto future = reply->get_future();
    const auto admitted = s.client->probe(
        "room-b",
        s.context(),
        [reply](auto r) { reply->set_value(std::move(r)); }
    );
    s.reload(2, true, true);
    go.set_value();
    ASSERT_TRUE(admitted);
    ASSERT_EQ(future.wait_for(2s), std::future_status::ready);
    const auto old = future.get();
    ASSERT_TRUE(old);
    EXPECT_EQ(old->worker_id(), s.b->stats().workerId);
    const auto wrong = s.call<proto::HealthReply>(
        [&](auto cb)
        { return s.client->probe("room-b", s.context(), cb); }
    );
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error(), arena::rpc::INTERNAL);
}
TEST(
    RoomClientTest,
    RealWorkerTransferPreservesSequenceAndVolatileTickCache
)
{
    Stack s;
    const auto aid = s.a->stats().workerId,
               bid = s.b->stats().workerId;
    const auto created = s.call<proto::CreateReply>(
        [&](auto cb) {
            return s.client
                ->create(s.createRequest(aid), s.context(), cb);
        }
    );
    ASSERT_TRUE(created);
    ASSERT_TRUE(s.activate(aid, 1, 1, created->image()));
    const auto first = s.call<proto::ExecuteReply>(
        [&](auto cb)
        {
            return s.client->execute(
                s.execution(aid, 1, created->image(), false),
                s.context(),
                cb
            );
        }
    );
    ASSERT_TRUE(first);
    EXPECT_EQ(first->image().physical_tick(), 1);
    const auto before = s.a->stats().journalFileBytes;
    ASSERT_TRUE(s.activate(aid, 1, 2, first->image()));
    EXPECT_EQ(s.a->stats().journalFileBytes, before);
    proto::HintRequest hint;
    hint.set_version(1);
    hint.set_worker_id(aid);
    hint.set_owner_epoch(1);
    hint.set_directory_revision(3);
    hint.set_room_id(7);
    hint.set_incarnation(19);
    ASSERT_TRUE(s.call<proto::CacheReceipt>(
        [&](auto cb)
        { return s.client->freeze(hint, s.context(), cb); }
    ));
    const auto frozen = s.call<proto::ExecuteReply>(
        [&](auto cb)
        {
            return s.client->execute(
                s.execution(aid, 1, first->image(), true),
                s.context(),
                cb
            );
        }
    );
    EXPECT_FALSE(frozen);
    proto::StageRequest stage;
    stage.set_version(1);
    stage.set_worker_id(bid);
    stage.set_transfer_id("move-7");
    stage.set_owner_epoch(2);
    *stage.mutable_image() = first->image();
    const auto staged = s.call<proto::StageReceipt>(
        [&](auto cb)
        { return s.client->stage(stage, s.context(), cb); }
    );
    ASSERT_TRUE(staged);
    EXPECT_EQ(staged->fingerprint(), first->image().fingerprint());
    ASSERT_TRUE(s.activate(bid, 2, 4, first->image(), "move-7"));
    const auto next = s.call<proto::ExecuteReply>(
        [&](auto cb)
        {
            return s.client->execute(
                s.execution(bid, 2, first->image(), true),
                s.context(),
                cb
            );
        }
    );
    ASSERT_TRUE(next);
    const auto final = rw::unpackImage(next->image());
    ASSERT_TRUE(final);
    ASSERT_EQ(final->actor.players.size(), 1);
    EXPECT_EQ(final->actor.players[0].x, 1);
    EXPECT_EQ(final->actor.players[0].sequence, 1);
    EXPECT_EQ(final->logicalCutoff, 2);
}
TEST(
    RoomClientTest, InvalidWorkerAndExpiredBudgetDoNotCreateTransport
)
{
    Stack s;
    std::atomic<unsigned> callbacks{0};
    auto request = s.createRequest("room-a:not-an-instance");
    const auto bad = s.client->create(
        request,
        s.context(),
        [&](auto) { ++callbacks; }
    );
    ASSERT_FALSE(bad);
    EXPECT_EQ(bad.error(), arena::rpc::INVALID_ARGUMENT);
    auto expired = s.context();
    expired.deadline = std::chrono::steady_clock::now() - 1ms;
    const auto timed = s.client->probe(
        "room-a",
        expired,
        [&](auto) { ++callbacks; }
    );
    ASSERT_FALSE(timed);
    EXPECT_EQ(timed.error(), arena::rpc::DEADLINE_EXCEEDED);
    EXPECT_EQ(callbacks, 0);
    EXPECT_EQ(s.client->inflight(), 0);
}
struct ProbeNetwork
{
    using Server = arena::internal_rpc::Server;
    boost::asio::io_context io;
    std::array<std::unique_ptr<Server>, 2> servers;
    std::unique_ptr<Client> client;
    std::array<bool, 2> hold{};
    std::vector<std::pair<arena::rpc::Response, Server::Completion>>
        held;
    std::array<std::vector<bool>, 2> requestedReuse;
    explicit ProbeNetwork(
        arena::internal_rpc::Client::Config cache = {}
    )
    {
        for (unsigned index = 0; index != 2; ++index)
        {
            const std::string node = index ? "room-b" : "room-a";
            Server::Config config;
            config.service = "room";
            config.callerTokens.emplace(
                "lobby",
                std::string(32, 'r')
            );
            config.allowConnectionReuse = true;
            config.readTimeout = 1000ms;
            Server::Handlers handlers;
            handlers.emplace(
                "health.ready",
                [this, index, node](auto request, auto, auto complete)
                    -> Server::Cancellation
                {
                    requestedReuse[index].push_back(
                        request.keep_alive()
                    );
                    proto::HealthReply reply;
                    reply.set_version(1);
                    reply.set_node_id(node);
                    reply.set_worker_id(
                        node + ":" +
                        std::string(32, index ? 'b' : 'a')
                    );
                    reply.set_ready(true);
                    reply.mutable_stats();
                    arena::rpc::Response result;
                    const auto encoded = rw::serializeMessage(reply);
                    if (!encoded)
                        throw std::runtime_error(
                            "health reply encoding failed"
                        );
                    result.set_payload(*encoded);
                    if (hold[index])
                        held.emplace_back(
                            std::move(result),
                            std::move(complete)
                        );
                    else
                        complete(std::move(result));
                    return {};
                }
            );
            servers[index] = std::make_unique<Server>(
                io.get_executor(),
                std::move(config),
                std::move(handlers)
            );
        }
        auto value = configuration();
        value.cache = cache;
        client = std::make_unique<Client>(
            io.get_executor(),
            std::move(value)
        );
    }
    Client::Config configuration() const
    {
        Client::Config value;
        value.token = std::string(32, 'r');
        value.maxInflight = 2;
        for (unsigned index = 0; index != 2; ++index)
            value.nodes.push_back(
                {index ? "room-b" : "room-a",
                 {boost::asio::ip::address_v4::loopback(),
                  servers[index]->port()}}
            );
        return value;
    }
    template <class Predicate> bool pumpUntil(Predicate predicate)
    {
        const auto deadline = std::chrono::steady_clock::now() + 2s;
        do
        {
            io.restart();
            io.poll();
            if (predicate())
                return true;
            std::this_thread::sleep_for(1ms);
        } while (std::chrono::steady_clock::now() < deadline);
        return predicate();
    }
    static arena::internal_rpc::Context context()
    {
        return {
            std::chrono::steady_clock::now() + 900ms,
            "typed-cache",
            {"lobby"}};
    }
    Client::Result<proto::HealthReply> probe(const std::string& node)
    {
        auto result = std::make_shared<
            std::optional<Client::Result<proto::HealthReply>>>();
        auto accepted = client->probe(
            node,
            context(),
            [result](auto reply)
            { result->emplace(std::move(reply)); }
        );
        if (!accepted)
            return std::unexpected(accepted.error());
        if (!pumpUntil([&] { return result->has_value(); }))
            throw std::runtime_error(
                "typed cached probe did not complete"
            );
        return std::move(**result);
    }
    void release()
    {
        auto pending = std::exchange(held, {});
        for (auto& [reply, complete] : pending)
            complete(std::move(reply));
    }
    ~ProbeNetwork()
    {
        client->stop();
        release();
        for (auto& server : servers)
            server->stop();
        EXPECT_TRUE(pumpUntil(
            [&]
            {
                return client->stats().stopped &&
                       servers[0]->stats().stopped &&
                       servers[1]->stats().stopped;
            }
        ));
    }
};

TEST(
    RoomClientTest,
    OptInCacheIsGlobalAcrossRoutesAndPhysicalStopDrainsIdleAndBusy
)
{
    ProbeNetwork n({1, 500ms});
    ASSERT_TRUE(n.probe("room-a"));
    ASSERT_TRUE(n.probe("room-a"));
    EXPECT_EQ(n.client->stats().opened, 1u);
    EXPECT_EQ(n.client->stats().reused, 1u);
    ASSERT_TRUE(n.probe("room-b"));
    ASSERT_TRUE(n.pumpUntil(
        [&] { return n.servers[0]->stats().physicalPeers == 0; }
    ));
    EXPECT_EQ(n.client->stats().idleConnections, 1u);
    ASSERT_TRUE(n.probe("room-a"));
    EXPECT_EQ(n.client->stats().opened, 3u);
    EXPECT_EQ(n.client->stats().reused, 1u);
    EXPECT_LE(n.client->stats().physicalConnections, 3u);
    n.hold[1] = true;
    auto result = std::make_shared<
        std::optional<Client::Result<proto::HealthReply>>>();
    ASSERT_TRUE(n.client->probe(
        "room-b",
        n.context(),
        [result](auto reply) { result->emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(n.pumpUntil([&] { return n.held.size() == 1; }));
    EXPECT_EQ(n.client->stats().idleConnections, 1u);
    EXPECT_EQ(n.client->stats().physicalCalls, 1u);
    n.client->stop();
    EXPECT_FALSE(n.client->stats().stopped);
    n.release();
    ASSERT_TRUE(n.pumpUntil([&] { return n.client->stats().stopped; })
    );
    ASSERT_TRUE(result->has_value());
    ASSERT_FALSE(**result);
    EXPECT_EQ(result->value().error(), arena::rpc::CANCELLED);
    EXPECT_EQ(n.client->stats().physicalCalls, 0u);
    EXPECT_EQ(n.client->stats().physicalConnections, 0u);
    EXPECT_EQ(n.client->stats().pendingIdleHandlers, 0u);
    EXPECT_EQ(n.client->stats().opened, 4u);
}

TEST(
    RoomClientTest,
    DefaultIsUnaryAndCacheBoundsUseDerivedProfileCapacity
)
{
    ProbeNetwork n;
    ASSERT_TRUE(n.probe("room-a"));
    ASSERT_TRUE(n.probe("room-a"));
    EXPECT_EQ(n.client->stats().opened, 2u);
    EXPECT_EQ(n.client->stats().reused, 0u);
    EXPECT_EQ(n.client->stats().idleConnections, 0u);
    ASSERT_EQ(n.requestedReuse[0].size(), 2u);
    EXPECT_FALSE(n.requestedReuse[0][0]);
    EXPECT_FALSE(n.requestedReuse[0][1]);
    for (const auto cache :
         {arena::internal_rpc::Client::Config{3, 100ms},
          {1, 0ms},
          {1, 1001ms}})
    {
        auto config = n.configuration();
        config.cache = cache;
        EXPECT_THROW(
            Client(n.io.get_executor(), std::move(config)),
            std::invalid_argument
        );
    }
    auto config = n.configuration();
    config.maxInflight = 256;
    config.cache = {3, 100ms};
    for (const auto& node : config.nodes)
    {
        Client::WorkerProfile profile;
        profile.nodeId = node.id;
        profile.maxInflight = 1;
        profile.computeThreads = 2;
        config.workerProfiles.push_back(std::move(profile));
    }
    auto valid = config;
    valid.cache.maxIdleConnections = 2;
    Client derived(n.io.get_executor(), std::move(valid));
    derived.stop();
    ASSERT_TRUE(n.pumpUntil([&] { return derived.stats().stopped; }));
    EXPECT_THROW(
        Client(n.io.get_executor(), std::move(config)),
        std::invalid_argument
    );
}
} // namespace
