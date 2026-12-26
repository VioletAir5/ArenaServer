#include <unistd.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <memory>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>

#include "net/ArenaProtocol.h"
#include "net/ConnectionHost.h"
#include "net/RemoteLobbyRoutes.h"
#include "protocol/EnvelopeCodec.hpp"
#include "protocol/PacketCodec.hpp"

#include "auth.pb.h"
#include "lobby/LobbyService.h"
#include "logging/StructuredLog.h"
#include "room/RoomWorker.h"
#include "rpc/Server.h"
#include "security/SecureErase.h"

namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;
using Server = arena::internal_rpc::Server;
using Lobby = service::lobby::LobbyService;
namespace gw = service::gateway;
namespace wire = arena::protocol;
constexpr std::string_view
    credential = "PASSWORD_CANARY_TRACE37_0123456789";

class Qualification : public std::runtime_error
{
public:
    using std::runtime_error::runtime_error;
};
void require(bool value, const char* stage = "fixture qualification")
{
    if (!value)
        throw Qualification(stage);
}
std::int64_t civilNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
    )
        .count();
}
void save(const std::filesystem::path& path, std::string_view bytes)
{
    std::ofstream out(path, std::ios::binary);
    out.write(
        bytes.data(),
        static_cast<std::streamsize>(bytes.size())
    );
    require(bool(out));
}

struct MemoryTransport : gw::ITransport
{
    explicit MemoryTransport(std::uint64_t id)
        : identity(id)
    {
    }
    std::uint64_t identity;
    bool open{true};
    std::string output;
    std::uint64_t id() const noexcept override
    {
        return identity;
    }
    void send(std::span<const std::byte> bytes) override
    {
        require(
            output.size() + bytes.size() <= 256 * 1024,
            "public output bound"
        );
        output.append(
            reinterpret_cast<const char*>(bytes.data()),
            bytes.size()
        );
    }
    void shutdown() override
    {
    }
    void close() override
    {
        open = false;
    }
    bool connected() const noexcept override
    {
        return open;
    }
    void pauseRead() override
    {
    }
    void resumeRead() override
    {
    }
    std::size_t pendingBytes() const noexcept override
    {
        return 0;
    }
};

struct Gateway
{
    std::shared_ptr<MemoryTransport> transport;
    gw::ConnectionContext::Ptr context;
    std::vector<std::function<void()>> posts, deadlines;
    std::shared_ptr<gw::ConnectionHost> host;
    Gateway(
        std::uint64_t id,
        const std::shared_ptr<gw::LobbyClient>& client
    )
        : transport(std::make_shared<MemoryTransport>(id))
        , context(std::make_shared<gw::ConnectionContext>(
              id,
              gw::InetAddress("127.0.0.1", 1),
              arena::runtime::OwnerClock::now(),
              std::make_shared<gw::RejectionCounters>()
          ))
    {
        host = std::make_shared<gw::ConnectionHost>(
            transport,
            context,
            arena::runtime::OwnerScheduler{
                [this](auto task)
                { posts.push_back(std::move(task)); },
                [this](auto, auto task)
                {
                    deadlines.push_back(std::move(task));
                    return arena::runtime::OwnerTimer{};
                }},
            gw::makeArenaProtocolHandler(
                context,
                gw::makeRemoteLobbyMessageRegistry(client)
            )
        );
        host->start();
    }
    void flush()
    {
        auto ready = std::exchange(posts, {});
        for (auto& task : ready)
            task();
    }
    void login(std::string account, char operation)
    {
        wire::Envelope message;
        message.set_request_id(17);
        message.set_msg_id(wire::MSG_LOGIN_REQUEST);
        auto* login = message.mutable_login_request();
        login->set_account(std::move(account));
        login->set_credential(std::string(credential));
        login->set_credential_kind(wire::CREDENTIAL_PASSWORD);
        login->set_operation_key(std::string(32, operation));
        const auto payload = service::protocol::EnvelopeCodec::encode(
            message
        );
        require(bool(payload));
        const auto frame = service::protocol::PacketCodec::encode(
            1,
            7,
            std::as_bytes(std::span(*payload))
        );
        require(bool(frame));
        host->received(std::as_bytes(
            std::span(frame->peek(), frame->readableBytes())
        ));
    }
    bool accepted()
    {
        bool result = false;
        service::protocol::PacketCodec decoder;
        decoder.feed(
            std::as_bytes(std::span(transport->output)),
            [&](const auto&, auto bytes)
            {
                wire::Envelope reply;
                require(service::protocol::EnvelopeCodec::decode(
                    std::as_bytes(std::span(bytes)),
                    reply
                ));
                require(reply.request_id() == 17);
                require(
                    reply.has_login_response() &&
                    reply.login_response().accepted()
                );
                result = true;
                return true;
            }
        );
        return result;
    }
};

class Fixture
{
public:
    boost::asio::io_context io;
    std::filesystem::path directory, output;
    std::string gatewayBytes, lobbyBytes;
    std::shared_ptr<arena::logging::StructuredLog> gatewayLog,
        lobbyLog;
    std::unique_ptr<Server> auth, endpoint;
    std::array<std::unique_ptr<service::room::RoomWorker>, 2> workers;
    std::shared_ptr<Lobby> lobby;
    std::shared_ptr<gw::LobbyClient> client;
    std::vector<std::unique_ptr<Gateway>> gateways;
    std::vector<std::string> roots;
    std::vector<std::uint64_t> revisions, lobbyHops;
    std::vector<arena::rpc::Status> selectedStatuses;
    std::uint64_t authorityCommitsAtLogin{0};
    bool closed{false};

    bool until(const std::function<bool()>& ready)
    {
        const auto end = Clock::now() + 10s;
        do
        {
            for (auto& gateway : gateways)
                gateway->flush();
            io.restart();
            io.run_for(2ms);
            if (gatewayLog)
                gatewayLog->drain(64);
            if (lobbyLog)
                lobbyLog->drain(64);
            if (ready())
                return true;
        } while (Clock::now() < end);
        return ready();
    }
    Fixture(std::filesystem::path work, std::filesystem::path out)
        : directory(std::move(work))
        , output(std::move(out))
    {
    }
    void start(std::uint16_t storagePort)
    {
        std::filesystem::create_directories(directory);
        std::filesystem::create_directories(output);
        const auto makeLog =
            [](arena::logging::Service role, std::string& bytes)
        {
            return std::make_shared<arena::logging::StructuredLog>(
                arena::logging::StructuredLog::Config{role, 256, 1},
                [&bytes](std::string_view data)
                {
                    require(
                        bytes.size() + data.size() <= 2 * 1024 * 1024,
                        "diagnostic output bound"
                    );
                    bytes.append(data);
                    return arena::logging::WriteResult{
                        data.size(),
                        arena::logging::WriteState::Progress};
                }
            );
        };
        gatewayLog = makeLog(
            arena::logging::Service::Gateway,
            gatewayBytes
        );
        lobbyLog = makeLog(
            arena::logging::Service::Lobby,
            lobbyBytes
        );
        Server::Config authConfig;
        authConfig.service = "auth";
        authConfig.callerTokens = {{"lobby", std::string(48, 'a')}};
        Server::Handlers authHandlers;
        authHandlers.emplace(
            "health.ready",
            [](auto, auto, auto done)
            {
                done({});
                return Server::Cancellation{};
            }
        );
        // Auth is explicitly a collaborator fixture, not a production
        // signer.
        authHandlers.emplace(
            "auth.authenticate",
            [](auto request, auto, auto done)
            {
                arena::auth::AuthenticateRequest input;
                const bool parsed = input.ParseFromString(
                    request.payload()
                );
                arena::security::eraseSecret(*request.mutable_payload(
                ));
                arena::rpc::Response response;
                if (!parsed || input.credential() != credential ||
                    (input.account() != "alice" &&
                     input.account() != "bob"))
                    response.set_status(arena::rpc::UNAUTHENTICATED);
                else
                {
                    arena::auth::AuthenticateReply reply;
                    reply.set_player_id(
                        input.account() == "alice" ? 42 : 43
                    );
                    reply.set_epoch(input.proposed_epoch());
                    reply.set_expires_at_unix(civilNow() + 300);
                    reply.set_session_token(
                        "TOKEN_CANARY_TRACE37.Claims.Signature"
                    );
                    reply.SerializeToString(response.mutable_payload()
                    );
                    arena::security::eraseSecret(
                        *reply.mutable_session_token()
                    );
                }
                arena::security::eraseSecret(
                    *input.mutable_credential()
                );
                done(std::move(response));
                return Server::Cancellation{};
            }
        );
        auth = std::make_unique<Server>(
            io.get_executor(),
            authConfig,
            std::move(authHandlers)
        );
        Lobby::Config config;
        config.authority.wallNow = civilNow;
        config.authority.journal.directory = directory / "authority";
        std::filesystem::create_directories(
            config.authority.journal.directory
        );
        config.authority.bootId = "rpc-trace-business-fixture";
        config.auth.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            auth->port()};
        config.auth.token = std::string(48, 'a');
        config.storage.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            storagePort};
        config.storage.token = std::string(48, 's');
        config.storage.diagnostics = lobbyLog;
        config.rooms.token = std::string(48, 'r');
        for (std::size_t i = 0; i != workers.size(); ++i)
        {
            service::room::RoomWorker::Config worker;
            worker.nodeId = i ? "room-b" : "room-a";
            worker.token = config.rooms.token;
            worker.directory = directory / worker.nodeId;
            workers[i] = std::make_unique<service::room::RoomWorker>(
                io.get_executor(),
                worker
            );
            config.rooms.nodes.push_back(
                {worker.nodeId,
                 {boost::asio::ip::address_v4::loopback(),
                  workers[i]->port()}}
            );
        }
        require(until(
            [&] {
                return workers[0]->stats().ready &&
                       workers[1]->stats().ready;
            }
        ));
        lobby = std::make_shared<Lobby>(io.get_executor(), config);
        require(until(
            [&]
            { return lobby->stats().ready || lobby->stats().failed; }
        ));
        require(lobby->stats().ready && !lobby->stats().failed);
        Server::Config endpointConfig;
        endpointConfig.service = "lobby";
        endpointConfig.callerTokens = {
            {"gateway", std::string(48, 'g')}};
        endpointConfig.diagnostics = lobbyLog;
        Server::Handlers handlers;
        handlers.emplace(
            "health.ready",
            [this](auto, auto, auto done)
            {
                arena::rpc::Response response;
                if (!lobby->stats().ready)
                    response.set_status(arena::rpc::UNAVAILABLE);
                done(std::move(response));
                return Server::Cancellation{};
            }
        );
        handlers.emplace(
            "lobby.execute",
            forward<arena::lobby::ExecuteRequest>(&Lobby::execute)
        );
        handlers.emplace(
            "lobby.detach",
            forward<arena::lobby::DetachRequest>(&Lobby::detach)
        );
        handlers.emplace(
            "lobby.heartbeat",
            forward<arena::lobby::HeartbeatRequest>(&Lobby::heartbeat)
        );
        endpoint = std::make_unique<Server>(
            io.get_executor(),
            endpointConfig,
            std::move(handlers)
        );
        gw::LobbyClient::Config clientConfig;
        clientConfig.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            endpoint->port()};
        clientConfig.serviceToken = std::string(48, 'g');
        clientConfig.gatewayInstance = std::string(32, 'a');
        clientConfig.diagnostics = gatewayLog;
        client = std::make_shared<gw::LobbyClient>(
            io.get_executor(),
            clientConfig
        );
        require(until([&] { return client->stats().dependencyReady; })
        );
    }
    template <class Request, class Method>
    Server::Handler forward(Method method)
    {
        return [this, method](auto request, auto context, auto done)
        {
            Request typed;
            const bool parsed = typed.ParseFromString(request.payload(
            ));
            arena::security::eraseSecret(*request.mutable_payload());
            if (!parsed)
            {
                arena::rpc::Response response;
                response.set_status(arena::rpc::INVALID_ARGUMENT);
                done(std::move(response));
                return Server::Cancellation{};
            }
            if constexpr (std::is_same_v<
                              Request,
                              arena::lobby::ExecuteRequest>)
            {
                const auto root = arena::logging::readTraceId(
                    context.correlationId
                );
                require(bool(root));
                require(
                    context.servicePath ==
                        std::vector<std::string>{"gateway", "lobby"},
                    "Lobby parent service path"
                );
                roots.emplace_back(root->view());
                lobbyHops.push_back(request.request_id());
                require(
                    lobbyHops.back() != 0,
                    "Lobby physical hop ID"
                );
                require(
                    typed.message().request_id() == 17,
                    "client ID preserved"
                );
            }
            auto accepted = (lobby.get()->*method)(
                std::move(typed),
                std::move(context),
                [this, done](auto result)
                {
                    arena::rpc::Response response;
                    if (!result)
                        response.set_status(result.error());
                    else
                    {
                        if constexpr (std::is_same_v<
                                          Request,
                                          arena::lobby::
                                              ExecuteRequest>)
                        {
                            require(
                                result->message().has_login_response(
                                ) &&
                                result->message()
                                    .login_response()
                                    .accepted()
                            );
                            revisions.push_back(
                                result->committed_revision()
                            );
                        }
                        if (!result->SerializeToString(
                                response.mutable_payload()
                            ))
                            response.set_status(arena::rpc::INTERNAL);
                    }
                    if constexpr (std::is_same_v<
                                      Request,
                                      arena::lobby::ExecuteRequest>)
                        selectedStatuses.push_back(response.status());
                    done(std::move(response));
                }
            );
            if (accepted)
                return std::move(*accepted);
            arena::rpc::Response response;
            response.set_status(accepted.error());
            done(std::move(response));
            return Server::Cancellation{};
        };
    }
    void run()
    {
        for (unsigned i = 0; i != 2; ++i)
        {
            gateways.push_back(
                std::make_unique<Gateway>(i + 1, client)
            );
            gateways.back()->login(
                i ? "bob" : "alice",
                i ? 'b' : 'a'
            );
            require(until([&] { return gateways.back()->accepted(); })
            );
            require(
                roots.size() == i + 1 && revisions.size() == i + 1 &&
                revisions.back() > 0
            );
        }
        require(
            roots[0] != roots[1],
            "distinct roots for repeated client ID"
        );
        require(
            revisions[1] > revisions[0],
            "ordered durable login revisions"
        );
        require(
            selectedStatuses ==
                std::vector<arena::rpc::Status>{
                    arena::rpc::OK,
                    arena::rpc::OK},
            "selected Lobby statuses"
        );
        authorityCommitsAtLogin = lobby->stats().authority.committed;
        require(
            authorityCommitsAtLogin > 0,
            "real Authority WAL commits"
        );
        close();
        gatewayLog->drain(4096);
        lobbyLog->drain(4096);
        require(
            gatewayLog->stats().pending == 0 &&
            lobbyLog->stats().pending == 0
        );
        require(
            gatewayLog->stats().dropped == 0 &&
            lobbyLog->stats().dropped == 0 &&
            gatewayLog->stats().suppressed == 0 &&
            lobbyLog->stats().suppressed == 0 &&
            gatewayLog->stats().healthy &&
            lobbyLog->stats().healthy &&
            !gatewayLog->stats().counterOverflow &&
            !lobbyLog->stats().counterOverflow
        );
        save(output / "gateway.ndjson", gatewayBytes);
        save(output / "lobby.ndjson", lobbyBytes);
        const std::string report =
            "{\"passed\":true,\"client_request_id\":17,\"roots\":["
            "\"" +
            roots[0] + "\",\"" + roots[1] +
            "\"],\"physical_closed\":true,\"committed_revisions\":[" +
            std::to_string(revisions[0]) + "," +
            std::to_string(revisions[1]) + "],\"lobby_hops\":[" +
            std::to_string(lobbyHops[0]) + "," +
            std::to_string(lobbyHops[1]) +
            "],\"selected_rpc_statuses\":[0,0],\"authority_commits_"
            "at_login\":" +
            std::to_string(authorityCommitsAtLogin) +
            ",\"native_pid\":" + std::to_string(::getpid()) +
            ",\"auth_boundary\":\"collaborator fixture, not "
            "production signer\",\"gateway_transport\":\"memory "
            "transport; real dispatcher/routes\"}\n";
        save(output / "probe.json", report);
    }
    void close()
    {
        if (closed)
            return;
        for (auto& gateway : gateways)
            gateway->host->close();
        if (client)
        {
            require(until(
                [&]
                {
                    return client->stats().businessInflight == 0 &&
                           client->stats().heartbeatInflight == 0;
                }
            ));
            client->stop();
            require(until([&] { return client->stats().stopped; }));
        }
        gateways.clear();
        client.reset();
        if (endpoint)
        {
            endpoint->stop();
            require(until([&] { return endpoint->stats().stopped; }));
            endpoint.reset();
        }
        if (lobby)
        {
            lobby->stop();
            require(until([&] { return lobby->stats().stopped; }));
            require(
                lobby->stats().authority.journal.closed &&
                lobby->stats().active == 0
            );
            lobby.reset();
        }
        for (auto& worker : workers)
            if (worker)
                worker->stop();
        require(until(
            [&]
            {
                return std::all_of(
                    workers.begin(),
                    workers.end(),
                    [](const auto& worker)
                    { return !worker || worker->stats().stopped; }
                );
            }
        ));
        for (auto& worker : workers)
        {
            if (worker)
                require(
                    worker->stats().journalClosed &&
                    worker->stats().activeJobs == 0
                );
            worker.reset();
        }
        if (auth)
        {
            auth->stop();
            require(until([&] { return auth->stats().stopped; }));
            auth.reset();
        }
        io.restart();
        io.poll();
        closed = true;
    }
    ~Fixture()
    {
        try
        {
            close();
        }
        catch (...)
        {
            std::cerr
                << "business trace fixture cleanup incomplete\n";
        }
    }
};
} // namespace

int main(int argc, char** argv)
{
    try
    {
        if (argc != 4)
            return 2;
        const auto port = std::stoul(argv[1]);
        require(port > 0 && port <= 65535);
        Fixture fixture(argv[2], argv[3]);
        fixture.start(static_cast<std::uint16_t>(port));
        fixture.run();
        return 0;
    }
    catch (const Qualification& error)
    {
        // Only fixture-authored stage labels can reach diagnostics.
        std::cerr << "business trace fixture failed: " << error.what()
                  << '\n';
        return 3;
    }
    catch (...)
    {
        std::cerr << "business trace fixture failed with an "
                     "unclassified exception\n";
        return 3;
    }
}
