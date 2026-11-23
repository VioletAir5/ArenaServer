#include "lobby/ActivityAdmin.h"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "activity_admin.pb.h"
#include "persistence/AtomicJournal.h"

namespace
{
using namespace std::chrono_literals;
using arena::internal_rpc::Client;
using arena::persistence::AtomicJournal;
using service::lobby::ActivityAdminServer;
namespace dto = arena::lobby::activity;
namespace rpc = arena::rpc;

const std::string operatorToken(48, 'o'), approverToken(48, 'a');

struct PrivateDirectory
{
    std::filesystem::path path;
    PrivateDirectory()
    {
        char pattern[] = "/tmp/arena-activity-admin-XXXXXX";
        if (!::mkdtemp(pattern))
            throw std::runtime_error(
                "private activity test directory failed"
            );
        path = pattern;
    }
    ~PrivateDirectory()
    {
        std::error_code ignored;
        std::filesystem::remove_all(path, ignored);
    }
};

struct Listener
{
    PrivateDirectory directory;
    boost::asio::io_context io;
    std::unique_ptr<ActivityAdminServer> server;
    std::unique_ptr<Client> client;

    Listener()
    {
        start();
    }
    ~Listener()
    {
        close();
    }

    void start()
    {
        server = std::make_unique<ActivityAdminServer>(
            io.get_executor(),
            ActivityAdminServer::Config{
                0,
                directory.path,
                operatorToken,
                approverToken}
        );
        client = std::make_unique<Client>(
            io.get_executor(),
            boost::asio::ip::tcp::endpoint{
                boost::asio::ip::address_v4::loopback(),
                server->port()}
        );
    }

    bool pump(const auto& done)
    {
        const auto limit = std::chrono::steady_clock::now() + 6s;
        while (!done() && std::chrono::steady_clock::now() < limit)
        {
            if (io.stopped())
                io.restart();
            io.run_for(5ms);
        }
        return done();
    }

    void close()
    {
        if (!server)
            return;
        client->stop();
        server->stop();
        EXPECT_TRUE(pump(
            [&]
            { return server->stopped() && client->stats().stopped; }
        ));
        client.reset();
        server.reset();
    }

    rpc::Response call(
        std::string_view method,
        bool approver,
        const google::protobuf::Message& body
    )
    {
        rpc::Request request;
        request.set_method(std::string(method));
        request.set_payload(body.SerializeAsString());
        request.set_caller_service(std::string(
            approver ? ActivityAdminServer::approverId
                     : ActivityAdminServer::operatorId
        ));
        request.set_target_service(
            std::string(ActivityAdminServer::serviceId)
        );
        request.set_service_token(
            approver ? approverToken : operatorToken
        );
        using Result = std::expected<rpc::Response, rpc::Status>;
        std::optional<Result> response;
        auto accepted = client->call(
            std::move(request),
            {5s, {}},
            [&](Result value) { response.emplace(std::move(value)); }
        );
        if (!accepted ||
            !pump([&] { return response.has_value(); }) || !*response)
            throw std::runtime_error(
                "activity RPC did not return a response"
            );
        return std::move(**response);
    }

    dto::Result
    ok(std::string_view method,
       bool approver,
       const google::protobuf::Message& body)
    {
        const auto response = call(method, approver, body);
        dto::Result result;
        EXPECT_EQ(response.status(), rpc::OK);
        EXPECT_TRUE(result.ParseFromString(response.payload()));
        return result;
    }
};

TEST(ActivityAdminTest, RealRpcAuditsApprovalRetryRollbackAndRecovery)
{
    constexpr auto approve = "lobby.activity.approve";
    constexpr auto execute = "lobby.activity.execute";
    constexpr auto status = "lobby.activity.status";
    Listener harness;

    dto::Query query;
    query.set_activity_id(17);
    EXPECT_EQ(harness.ok(status, false, query).version(), 1u);

    dto::Command publish;
    publish.set_id(11);
    publish.set_expected_epoch(1);
    publish.mutable_publish()->set_schema(1);
    publish.mutable_publish()->set_version(2);
    auto& window = *publish.mutable_publish()->add_windows();
    window.set_id(17);
    const auto now = std::chrono::floor<std::chrono::seconds>(
                         std::chrono::system_clock::now()
    )
                         .time_since_epoch()
                         .count();
    window.set_start_unix_seconds(now - 60);
    window.set_end_unix_seconds(now + 600);
    window.set_max_grants(10);
    window.set_reward_units(2);
    window.set_budget(20);
    window.set_enabled(true);

    EXPECT_EQ(
        harness.call(execute, false, publish).status(),
        rpc::UNAUTHENTICATED
    );
    EXPECT_EQ(
        harness.call(approve, false, publish).status(),
        rpc::UNAUTHENTICATED
    );
    EXPECT_EQ(
        harness.call(execute, true, publish).status(),
        rpc::UNAUTHENTICATED
    );
    auto invalid = publish;
    invalid.mutable_publish()->mutable_windows(0)->set_budget(19);
    EXPECT_EQ(
        harness.call(approve, true, invalid).status(),
        rpc::INVALID_ARGUMENT
    );
    EXPECT_EQ(harness.ok(approve, true, publish).epoch(), 1u);
    auto changed = publish;
    changed.mutable_publish()
        ->mutable_windows(0)
        ->set_end_unix_seconds(now + 601);
    EXPECT_EQ(
        harness.call(execute, false, changed).status(),
        rpc::CONFLICT
    );

    auto begin = std::chrono::steady_clock::now();
    const auto activated = harness.ok(execute, false, publish);
    const auto publishTime = std::chrono::steady_clock::now() - begin;
    EXPECT_LT(publishTime, 30s);
    EXPECT_EQ(activated.epoch(), 2u);
    EXPECT_FALSE(activated.replayed());
    const auto live = harness.ok(status, true, query);
    ASSERT_TRUE(live.has_active());
    EXPECT_EQ(live.active().id(), 17u);
    EXPECT_EQ(live.active().budget(), 20u);

    for (int repeat = 0; repeat < 100; ++repeat)
    {
        const auto replay = harness.ok(execute, false, publish);
        ASSERT_TRUE(replay.replayed());
        EXPECT_EQ(replay.epoch(), activated.epoch());
    }
    EXPECT_EQ(
        harness.ok(status, false, query).epoch(),
        activated.epoch()
    );
    harness.close();

    harness.start();
    EXPECT_TRUE(harness.ok(status, false, query).has_active());
    EXPECT_TRUE(harness.ok(execute, false, publish).replayed());
    dto::Command rollback;
    rollback.set_id(12);
    rollback.set_expected_epoch(2);
    rollback.set_rollback(true);
    EXPECT_EQ(harness.ok(approve, true, rollback).epoch(), 2u);
    begin = std::chrono::steady_clock::now();
    const auto restored = harness.ok(execute, false, rollback);
    const auto rollbackTime = std::chrono::steady_clock::now() -
                              begin;
    EXPECT_LT(rollbackTime, 30s);
    EXPECT_EQ(restored.epoch(), 3u);
    EXPECT_EQ(restored.version(), 1u);
    EXPECT_FALSE(harness.ok(status, false, query).has_active());
    harness.close();

    AtomicJournal journal(
        harness.io.get_executor(),
        {.directory = harness.directory.path}
    );
    unsigned audited{0}, replays{0}, applied{0}, badRole{0};
    for (const auto& [key, bytes] : journal.snapshot()->values)
    {
        EXPECT_EQ(bytes.find(operatorToken), std::string::npos);
        EXPECT_EQ(bytes.find(approverToken), std::string::npos);
        if (!key.starts_with("audit/"))
            continue;
        dto::Audit event;
        ASSERT_TRUE(event.ParseFromString(bytes));
        EXPECT_EQ(key, "audit/" + std::to_string(event.revision()));
        EXPECT_TRUE(
            event.actor() == ActivityAdminServer::operatorId ||
            event.actor() == ActivityAdminServer::approverId
        );
        EXPECT_GT(event.timestamp_unix_seconds(), 0);
        EXPECT_TRUE(
            event.digest().empty() || event.digest().size() == 32
        );
        ++audited;
        replays += event.replayed();
        applied += event.epoch_after() > event.epoch_before();
        badRole += event.status() == rpc::UNAUTHENTICATED;
    }
    EXPECT_EQ(audited, 110u);
    EXPECT_EQ(replays, 101u);
    EXPECT_EQ(applied, 2u);
    EXPECT_EQ(badRole, 3u);
    journal.stop();
    EXPECT_TRUE(harness.pump([&] { return journal.stats().closed; }));
    RecordProperty(
        "publish_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                publishTime
            )
                .count()
        )
    );
    RecordProperty(
        "rollback_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                rollbackTime
            )
                .count()
        )
    );
}
} // namespace
