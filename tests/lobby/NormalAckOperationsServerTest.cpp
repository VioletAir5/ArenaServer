/** @file
 * @brief Exercises the real private listener and real Service owner
 * command loan.
 */
#include "../../services/lobby/app/NormalAckOperationsServer.h"

#include <sys/stat.h>
#include <unistd.h>

#include <array>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iterator>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

namespace
{
using namespace std::chrono_literals;
using namespace service::lobby;
using namespace service::lobby::app;
namespace rpc = arena::rpc;
using Client = arena::internal_rpc::Client;
using Tcp = boost::asio::ip::tcp;
constexpr const char* nonce = "0102030405060708090a0b0c0d0e0f10";
constexpr const char* sourcePin = "0102030405060708090a0b0c0d0e0f1011"
                                  "12131415161718191a1b1c1d1e1f20";
const std::string token(48, 'O');
constexpr std::array names{
    "ARENA_NORMAL_ACK_CAPTURE",
    "ARENA_NORMAL_ACK_OPERATIONS_PORT",
    "ARENA_NORMAL_ACK_REPORT_DIR",
    "ARENA_NORMAL_ACK_RUN_NONCE",
    "ARENA_NORMAL_ACK_SOURCE_PIN",
    "ARENA_OPERATIONS_TOKEN"};
struct Environment
{
    std::map<std::string, std::optional<std::string>> saved;
    Environment()
    {
        for (auto name : names)
        {
            if (const auto* value = std::getenv(name))
                saved[name] = value;
            else
                saved[name] = std::nullopt;
            ::unsetenv(name);
        }
    }
    ~Environment()
    {
        for (const auto& [name, value] : saved)
            if (value)
                ::setenv(name.c_str(), value->c_str(), 1);
            else
                ::unsetenv(name.c_str());
    }
    void enable(const std::filesystem::path& root)
    {
        ::setenv("ARENA_NORMAL_ACK_CAPTURE", "1", 1);
        ::setenv("ARENA_NORMAL_ACK_REPORT_DIR", root.c_str(), 1);
        ::setenv("ARENA_NORMAL_ACK_RUN_NONCE", nonce, 1);
        ::setenv("ARENA_NORMAL_ACK_SOURCE_PIN", sourcePin, 1);
        ::setenv("ARENA_OPERATIONS_TOKEN", token.c_str(), 1);
    }
};
std::filesystem::path privateRoot()
{
    char path[] = "/tmp/arena-normal-ops-server-XXXXXX";
    if (!::mkdtemp(path))
        throw std::runtime_error(
            "private operations test directory failed"
        );
    return path;
}
void put(
    std::string& bytes,
    std::size_t offset,
    std::uint64_t value,
    std::size_t width = 8
)
{
    for (std::size_t i = 0; i < width; ++i)
        bytes.at(offset + i) = static_cast<char>(
            (value >> ((width - i - 1) * 8)) & 255
        );
}
std::uint64_t read(
    std::string_view bytes, std::size_t offset, std::size_t width = 8
)
{
    std::uint64_t value = 0;
    for (std::size_t i = 0; i < width; ++i)
        value = value * 256 +
                static_cast<unsigned char>(bytes[offset + i]);
    return value;
}
std::string
message(const NormalAckBinding& binding, NormalAckCommand command)
{
    // Literal independent wire builder; no production encoder builds
    // requests.
    std::string bytes(
        command == NormalAckCommand::Arm ? 16112 : 96,
        '\0'
    );
    bytes.replace(0, 8, "NACKCTL1");
    put(bytes, 8, 1, 2);
    put(bytes, 10, static_cast<unsigned>(command), 1);
    std::memcpy(bytes.data() + 16, binding.nonce.data(), 16);
    std::memcpy(bytes.data() + 32, binding.sourcePin.data(), 32);
    put(bytes, 64, binding.pid);
    put(bytes, 72, binding.birthTicks);
    put(bytes, 80, 1000, 4);
    put(bytes, 84, 1200, 4);
    put(bytes, 88, 50000000);
    if (command == NormalAckCommand::Arm)
    {
        for (std::size_t i = 0; i < 1000; ++i)
        {
            put(bytes, 96 + i * 16, i + 1);
            put(bytes, 104 + i * 16, 1);
        }
        put(bytes, 16096, 1001);
        put(bytes, 16104, 1);
    }
    return bytes;
}
std::size_t entries(const char* path)
{
    return static_cast<std::size_t>(std::distance(
        std::filesystem::directory_iterator(path),
        std::filesystem::directory_iterator{}
    ));
}
class OperationsServerTest : public testing::Test
{
protected:
    void SetUp() override
    {
        // io_context keeps reactor descriptors until its own
        // destruction. Initialize both reactors before counting
        // fixture-owned resources.
        for (auto* context : {&io, &serviceIo})
        {
            {
                Tcp::acceptor listener(
                    *context,
                    Tcp::endpoint(
                        boost::asio::ip::address_v4::loopback(),
                        0
                    )
                );
                boost::asio::steady_timer timer(*context);
                timer.expires_after(1s);
                timer.async_wait(
                    [](const boost::system::error_code&) {}
                );
                timer.cancel();
            }
            context->restart();
            context->poll();
        }
        // Let the sanitizer start its background thread before taking
        // the baseline for service-owned threads and descriptors.
        std::thread([] {}).join();
        fdBaseline = entries("/proc/self/fd");
        threadBaseline = entries("/proc/self/task");
        root = privateRoot();
        environment.enable(root);
        config = *normalAckOperationsConfig();
        // These owned inert loopback listeners prevent accidental
        // contact with another process. No Auth/Storage mock API or
        // PG process is started.
        for (auto& listener : dependencies)
            listener = std::make_unique<Tcp::acceptor>(
                serviceIo,
                Tcp::endpoint(
                    boost::asio::ip::address_v4::loopback(),
                    0
                )
            );
        LobbyService::Config settings;
        settings.normalAckObservation = true;
        settings.authority.journal.directory = root / "lobby";
        settings.authority.bootId = "normal-operations-unit";
        settings.authority.wallNow = []
        {
            return std::chrono::duration_cast<std::chrono::seconds>(
                       std::chrono::system_clock::now()
                           .time_since_epoch()
            )
                .count();
        };
        settings.authority.rooms.externalTicks = true;
        settings.authority.rooms.externalSettlement = true;
        settings.auth.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies[0]->local_endpoint().port()};
        settings.auth.token = std::string(48, 'A');
        settings.auth.maxInflight = 2;
        settings.storage.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies[1]->local_endpoint().port()};
        settings.storage.token = std::string(48, 'S');
        settings.storage.maxInflight = 2;
        settings.rooms.nodes = {
            {"room-a",
             {boost::asio::ip::address_v4::loopback(),
              dependencies[2]->local_endpoint().port()}}};
        settings.rooms.token = std::string(48, 'R');
        settings.rooms.maxInflight = 2;
        service = std::make_shared<LobbyService>(
            serviceIo.get_executor(),
            std::move(settings)
        );
        ASSERT_TRUE(until(
            [&]
            {
                const auto stats = service->stats();
                return stats.failed ||
                       (stats.initialized && stats.authority.ready);
            }
        ));
        ASSERT_FALSE(service->stats().failed);
        server = std::make_unique<NormalAckOperationsServer>(
            io.get_executor(),
            config,
            service,
            token
        );
        client = std::make_unique<Client>(
            io.get_executor(),
            endpoint(),
            4
        );
    }
    void TearDown() override
    {
        driveService = true;
        if (client)
            client->stop();
        if (server)
            server->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return (!client || client->stats().stopped) &&
                       (!server || (server->stats().stopped &&
                                    !server->commandPending()));
            }
        ));
        client.reset();
        server.reset();
        if (service)
        {
            service->stop();
            EXPECT_TRUE(until([&] { return service->stats().stopped; }
            ));
            EXPECT_TRUE(service->stats().authority.journal.closed);
            EXPECT_EQ(service->stats().authority.journal.pending, 0u);
            service.reset();
        }
        for (auto& listener : dependencies)
            listener.reset();
        io.restart();
        io.poll();
        serviceIo.restart();
        serviceIo.poll();
        std::error_code error;
        std::filesystem::remove_all(root, error);
        EXPECT_FALSE(error);
        EXPECT_TRUE(until(
            [&]
            {
                return entries("/proc/self/fd") == fdBaseline &&
                       entries("/proc/self/task") == threadBaseline;
            }
        ));
    }
    template <class Predicate>
    bool
    until(Predicate predicate, std::chrono::milliseconds budget = 4s)
    {
        const auto end = std::chrono::steady_clock::now() + budget;
        while (!predicate() && std::chrono::steady_clock::now() < end)
        {
            io.restart();
            io.run_for(1ms);
            if (driveService)
            {
                serviceIo.restart();
                serviceIo.run_for(1ms);
            }
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    Tcp::endpoint endpoint() const
    {
        return {
            boost::asio::ip::address_v4::loopback(),
            server->port()};
    }
    rpc::Request
    request(NormalAckCommand command = NormalAckCommand::Status) const
    {
        rpc::Request value;
        value.set_method(
            command == NormalAckCommand::Arm ? "lobby.normal_ack.arm"
            : command == NormalAckCommand::Stop
                ? "lobby.normal_ack.stop"
                : "lobby.normal_ack.status"
        );
        value.set_protocol_version(1);
        value.set_caller_service("operations");
        value.set_target_service("lobby");
        value.set_service_token(token);
        value.add_service_path("operations");
        value.set_correlation_id("normal-operations-unit");
        value.set_payload(message(config.binding, command));
        return value;
    }
    rpc::Response call(rpc::Request value)
    {
        auto result = std::make_shared<std::optional<rpc::Response>>(
        );
        auto admitted = client->call(
            std::move(value),
            {},
            [result](auto reply)
            { result->emplace(std::move(reply)); }
        );
        if (!admitted)
        {
            rpc::Response reply;
            reply.set_status(admitted.error());
            return reply;
        }
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error(
                "private operations reply missing"
            );
        if (!until(
                [&]
                {
                    return !server->stats().physicalPeers &&
                           !server->commandPending();
                }
            ))
            throw std::runtime_error(
                "private operations response tail missing"
            );
        return std::move(**result);
    }
    Environment environment;
    std::filesystem::path root;
    NormalAckOperationsConfig config;
    boost::asio::io_context io, serviceIo;
    std::array<std::unique_ptr<Tcp::acceptor>, 3> dependencies;
    std::shared_ptr<LobbyService> service;
    std::unique_ptr<NormalAckOperationsServer> server;
    std::unique_ptr<Client> client;
    bool driveService{true};
    std::size_t fdBaseline{0}, threadBaseline{0};
};

TEST(
    NormalAckOperationsStartup, DisabledHasNoRequiredPrivateResources
)
{
    Environment environment;
    EXPECT_FALSE(normalAckOperationsConfig());
    ::setenv("ARENA_NORMAL_ACK_CAPTURE", "0", 1);
    ::setenv("ARENA_NORMAL_ACK_REPORT_DIR", "bad-unused", 1);
    EXPECT_FALSE(normalAckOperationsConfig());
}
TEST(
    NormalAckOperationsStartup,
    RejectsGrammarAndNamesOnlyWithoutValueEcho
)
{
    Environment environment;
    for (auto value :
         {"", "-1", "+1", "2", "true", " 1", "private-sentinel"})
    {
        ::setenv("ARENA_NORMAL_ACK_CAPTURE", value, 1);
        try
        {
            (void)normalAckOperationsConfig();
            FAIL();
        }
        catch (const std::invalid_argument& error)
        {
            EXPECT_NE(
                std::string(error.what())
                    .find("ARENA_NORMAL_ACK_CAPTURE"),
                std::string::npos
            );
            EXPECT_EQ(
                std::string(error.what()).find("private-sentinel"),
                std::string::npos
            );
        }
    }
}
TEST_F(
    OperationsServerTest, StartupBindingIsCurrentAndDirectoryIsPrivate
)
{
    EXPECT_EQ(
        config.binding.pid,
        static_cast<std::uint64_t>(::getpid())
    );
    EXPECT_GT(config.binding.birthTicks, 0u);
    EXPECT_EQ(config.directory(), root.native());
    EXPECT_NE(server->port(), 0);
    EXPECT_EQ(NormalAckOperationsConfig::wireFrameBytes, 17408u);
}
TEST_F(
    OperationsServerTest,
    ActualStatusAndLocalStopHaveFixedLiveReplyAndDoNotStopService
)
{
    const auto status = call(request());
    ASSERT_EQ(status.status(), rpc::OK);
    ASSERT_EQ(status.payload().size(), 208u);
    EXPECT_EQ(read(status.payload(), 10, 1), 2u);
    EXPECT_EQ(read(status.payload(), 96, 4), 1u);
    EXPECT_EQ(read(status.payload(), 104), 1200000u);
    EXPECT_EQ(read(status.payload(), 192), 0u);
    EXPECT_EQ(read(status.payload(), 200), 0u);
    const auto stopped = call(request(NormalAckCommand::Stop));
    ASSERT_EQ(stopped.status(), rpc::OK);
    ASSERT_EQ(stopped.payload().size(), 208u);
    EXPECT_EQ(read(stopped.payload(), 96, 4) & 8, 8u);
    EXPECT_FALSE(service->stats().stopping);
    EXPECT_FALSE(service->finalNormalAckReport());
}
TEST_F(
    OperationsServerTest,
    ExistingOperationsRoleAndExactThreeMethodsAreRequired
)
{
    auto wrongRole = request();
    wrongRole.set_caller_service("gateway");
    wrongRole.set_service_path(0, "gateway");
    EXPECT_EQ(
        call(std::move(wrongRole)).status(),
        rpc::UNAUTHENTICATED
    );
    auto wrongToken = request();
    wrongToken.set_service_token(std::string(48, 'X'));
    EXPECT_EQ(
        call(std::move(wrongToken)).status(),
        rpc::UNAUTHENTICATED
    );
    auto method = request();
    method.set_method("lobby.execute");
    EXPECT_EQ(call(std::move(method)).status(), rpc::NOT_FOUND);
    EXPECT_EQ(server->stats().accepted, 0u);
    EXPECT_FALSE(server->commandPending());
}
TEST_F(
    OperationsServerTest, WrongBindingAndOpcodeCannotBeginObservation
)
{
    auto binding = request();
    (*binding.mutable_payload())[16] ^= 1;
    EXPECT_EQ(
        call(std::move(binding)).status(),
        rpc::INVALID_ARGUMENT
    );
    auto opcode = request();
    (*opcode.mutable_payload())[10] = 3;
    EXPECT_EQ(
        call(std::move(opcode)).status(),
        rpc::INVALID_ARGUMENT
    );
    EXPECT_FALSE(service->finalNormalAckReport());
    const auto status = call(request());
    ASSERT_EQ(status.status(), rpc::OK);
    EXPECT_EQ(read(status.payload(), 96, 4) & 2, 0u);
}
TEST_F(
    OperationsServerTest,
    RealServiceRejectsNonexistentCompleteArmManifest
)
{
    const auto response = call(request(NormalAckCommand::Arm));
    EXPECT_EQ(response.status(), rpc::INVALID_ARGUMENT);
    EXPECT_FALSE(service->finalNormalAckReport());
    EXPECT_EQ(server->stats().accepted, 1u);
    EXPECT_FALSE(server->commandPending());
}
TEST_F(
    OperationsServerTest,
    OnePhysicalPeerBoundsARealPendingServiceCommand
)
{
    driveService = false;
    auto result = std::make_shared<std::optional<rpc::Response>>();
    ASSERT_TRUE(client->call(
        request(),
        {},
        [result](auto reply) { result->emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(until([&] { return server->commandPending(); }));
    EXPECT_EQ(server->stats().physicalJobs, 1u);
    auto other = std::make_shared<std::optional<rpc::Response>>();
    ASSERT_TRUE(client->call(
        request(),
        {},
        [other](auto reply) { other->emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(until([&] { return other->has_value(); }, 300ms));
    EXPECT_NE((*other)->status(), rpc::OK);
    EXPECT_EQ(server->stats().physicalJobs, 1u);
    EXPECT_FALSE(result->has_value());
    driveService = true;
    ASSERT_TRUE(until(
        [&]
        { return result->has_value() && !server->commandPending(); }
    ));
    EXPECT_EQ((*result)->status(), rpc::OK);
}
TEST_F(
    OperationsServerTest,
    CancellationKeepsTheLoanUntilActualServiceCallbackRetires
)
{
    driveService = false;
    auto result = std::make_shared<std::optional<rpc::Response>>();
    auto admitted = client->call(
        request(),
        {},
        [result](auto reply) { result->emplace(std::move(reply)); }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(until([&] { return server->commandPending(); }));
    admitted->cancel();
    admitted->cancel();
    ASSERT_TRUE(until(
        [&] {
            return result->has_value() &&
                   server->stats().cancelled == 1;
        }
    ));
    EXPECT_TRUE(server->commandPending());
    EXPECT_EQ(server->stats().physicalJobs, 1u);
    server->stop();
    EXPECT_FALSE(server->stats().stopped);
    driveService = true;
    ASSERT_TRUE(until(
        [&] {
            return server->stats().stopped &&
                   !server->commandPending();
        }
    ));
    EXPECT_EQ(server->stats().physicalJobs, 0u);
    EXPECT_EQ(server->stats().physicalPeers, 0u);
    EXPECT_FALSE(service->stats().stopping);
}
TEST_F(
    OperationsServerTest,
    StopDoesNotInventCompletionForAPausedRealOwner
)
{
    driveService = false;
    auto result = std::make_shared<std::optional<rpc::Response>>();
    ASSERT_TRUE(client->call(
        request(),
        {},
        [result](auto reply) { result->emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(until([&] { return server->commandPending(); }));
    server->stop();
    ASSERT_TRUE(until([&] { return result->has_value(); }));
    EXPECT_FALSE(server->stats().stopped);
    EXPECT_TRUE(server->commandPending());
    driveService = true;
    ASSERT_TRUE(until(
        [&] {
            return server->stats().stopped &&
                   !server->commandPending();
        }
    ));
    EXPECT_FALSE(service->stats().stopping);
}
TEST_F(
    OperationsServerTest,
    OversizedPrefixIsRejectedWithoutAnObserverCommand
)
{
    Tcp::socket socket(io);
    socket.connect(endpoint());
    ASSERT_TRUE(
        until([&] { return server->stats().physicalPeers == 1; })
    );
    const std::uint32_t tooLarge = 17405;
    const std::array<unsigned char, 4> prefix{
        static_cast<unsigned char>(tooLarge >> 24),
        static_cast<unsigned char>(tooLarge >> 16),
        static_cast<unsigned char>(tooLarge >> 8),
        static_cast<unsigned char>(tooLarge)};
    boost::asio::write(socket, boost::asio::buffer(prefix));
    ASSERT_TRUE(until([&] { return !server->stats().physicalPeers; })
    );
    EXPECT_EQ(server->stats().accepted, 0u);
    EXPECT_FALSE(server->commandPending());
    boost::system::error_code ignored;
    socket.close(ignored);
}
TEST_F(
    OperationsServerTest,
    InvalidPrivatePathAndSettingsFailBeforeAnotherListener
)
{
    for (const auto& [name, bad] :
         std::vector<std::pair<const char*, std::string>>{
             {"ARENA_NORMAL_ACK_OPERATIONS_PORT", "65536"},
             {"ARENA_NORMAL_ACK_OPERATIONS_PORT", "-1"},
             {"ARENA_NORMAL_ACK_RUN_NONCE", std::string(32, '0')},
             {"ARENA_NORMAL_ACK_RUN_NONCE", "short"},
             {"ARENA_NORMAL_ACK_SOURCE_PIN", std::string(64, 'G')},
             {"ARENA_NORMAL_ACK_REPORT_DIR", "relative"}})
    {
        environment.enable(root);
        ::setenv(name, bad.c_str(), 1);
        EXPECT_THROW(
            normalAckOperationsConfig(),
            std::invalid_argument
        ) << name;
    }
    environment.enable(root);
    ASSERT_EQ(::chmod(root.c_str(), 0755), 0);
    EXPECT_THROW(normalAckOperationsConfig(), std::invalid_argument);
    ASSERT_EQ(::chmod(root.c_str(), 0700), 0);
    const auto alias = root / "alias";
    ASSERT_EQ(::symlink(root.c_str(), alias.c_str()), 0);
    ::setenv("ARENA_NORMAL_ACK_REPORT_DIR", alias.c_str(), 1);
    EXPECT_THROW(normalAckOperationsConfig(), std::invalid_argument);
}
TEST_F(
    OperationsServerTest,
    BindFailureDoesNotStealExistingListenerOrService
)
{
    Tcp::acceptor reserved(
        io,
        Tcp::endpoint(boost::asio::ip::address_v4::loopback(), 0)
    );
    auto conflicting = config;
    conflicting.port = reserved.local_endpoint().port();
    EXPECT_THROW(
        NormalAckOperationsServer(
            io.get_executor(),
            conflicting,
            service,
            token
        ),
        boost::system::system_error
    );
    EXPECT_TRUE(reserved.is_open());
    EXPECT_FALSE(service->stats().stopping);
    EXPECT_EQ(call(request()).status(), rpc::OK);
}
} // namespace