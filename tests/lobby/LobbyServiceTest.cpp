#include "lobby/LobbyService.h"

#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <condition_variable>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/thread_pool.hpp>
#include <boost/asio/write.hpp>
#include <google/protobuf/descriptor.h>
#include <google/protobuf/unknown_field_set.h>
#include <gtest/gtest.h>

#include "lobby/LobbyRpcHandlers.h"
#include "lobby/ReplayArchive.h"
#include "lobby/RoomClient.h"
#include "logging/StructuredLog.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"
#include "rpc/MultiplexedClient.h"
#include "rpc/MultiplexedServer.h"
#include "rpc/Server.h"
#include "security/SecureErase.h"

namespace
{
std::atomic<bool> holdLobbySync{false}, lobbySyncHeld{false},
    failLobbySync{false};
std::atomic<bool> holdProjectionSync{false},
    projectionSyncHeld{false};
std::atomic<std::size_t> projectionSyncAfter{0};
std::atomic<bool> holdCreateSync{false}, createSyncHeld{false};
std::atomic<std::size_t> createSyncAfter{0};
std::mutex lobbySyncMutex;
std::condition_variable lobbySyncChanged;
bool releaseLobbySync{true};
std::string lobbySyncMarker;
void unblockLobbySync()
{
    std::lock_guard lock(lobbySyncMutex);
    holdProjectionSync = false;
    holdCreateSync = false;
    releaseLobbySync = true;
    lobbySyncChanged.notify_all();
}
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int descriptor)
{
    std::array<char, 4096> path{};
    const auto link = "/proc/self/fd/" + std::to_string(descriptor);
    const auto count = ::readlink(
        link.c_str(),
        path.data(),
        path.size()
    );
    if (count > 0 &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/lobby/authority.wal") &&
        holdLobbySync.load())
    {
        std::unique_lock lock(lobbySyncMutex);
        if (!lobbySyncMarker.empty())
        {
            std::ifstream journal(link, std::ios::binary);
            const std::string bytes{
                std::istreambuf_iterator<char>(journal),
                {}};
            if (bytes.find(lobbySyncMarker) == std::string::npos)
                return __real_fdatasync(descriptor);
        }
        holdLobbySync = false;
        lobbySyncHeld = true;
        lobbySyncChanged.notify_all();
        lobbySyncChanged.wait(lock, [] { return releaseLobbySync; });
    }
    if (count > 0 &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/lobby/authority.wal") &&
        failLobbySync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    const auto result = __real_fdatasync(descriptor);
    if (result == 0 && count > 0 && holdProjectionSync.load() &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/lobby/authority.wal"))
    {
        std::unique_lock lock(lobbySyncMutex);
        std::ifstream journal(link, std::ios::binary | std::ios::ate);
        const auto end = static_cast<std::streamoff>(journal.tellg());
        const auto after = projectionSyncAfter.load();
        if (end >= 0 && static_cast<std::uint64_t>(end) >= after &&
            static_cast<std::uint64_t>(end) - after <=
                4 * 1024 * 1024)
        {
            journal.seekg(static_cast<std::streamoff>(after));
            std::string bytes(
                static_cast<std::size_t>(end) - after,
                '\0'
            );
            journal.read(
                bytes.data(),
                static_cast<std::streamsize>(bytes.size())
            );
            // Only a newly appended actual Apply replay extent can
            // select this successful-sync gate.
            if (journal && bytes.find("room-directory/replay/") !=
                               std::string::npos)
            {
                holdProjectionSync = false;
                projectionSyncHeld = true;
                lobbySyncChanged.notify_all();
                lobbySyncChanged.wait(
                    lock,
                    [] { return releaseLobbySync; }
                );
            }
        }
    }

    if (result == 0 && count > 0 && holdCreateSync.load() &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/lobby/authority.wal"))
    {
        std::unique_lock lock(lobbySyncMutex);
        std::ifstream journal(link, std::ios::binary | std::ios::ate);
        const auto end = static_cast<std::streamoff>(journal.tellg());
        const auto after = createSyncAfter.load();
        if (end >= 0 && static_cast<std::uint64_t>(end) >= after &&
            static_cast<std::uint64_t>(end) - after <=
                4 * 1024 * 1024)
        {
            journal.seekg(static_cast<std::streamoff>(after));
            std::string bytes(
                static_cast<std::size_t>(end) - after,
                '\0'
            );
            journal.read(
                bytes.data(),
                static_cast<std::streamsize>(bytes.size())
            );
            // The initially empty directory gains its first actual
            // Worker-validated room only in this successful WAL
            // fence.
            if (journal && bytes.find("room-directory/room/") !=
                               std::string::npos)
            {
                holdCreateSync = false;
                createSyncHeld = true;
                lobbySyncChanged.notify_all();
                lobbySyncChanged.wait(
                    lock,
                    [] { return releaseLobbySync; }
                );
            }
        }
    }
    return result;
}

namespace service::lobby
{
namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Server = arena::internal_rpc::Server;
using Context = arena::internal_rpc::Context;
namespace wire = arena::protocol;
namespace rpc = arena::rpc;
namespace dto = arena::storage;
using Execute = LobbyService::Result<arena::lobby::ExecuteReply>;
struct ResultAdmissionProbe final
    : arena::internal_rpc::ResultAdmission
{
    explicit ResultAdmissionProbe(bool available = true)
        : available(available)
    {
    }
    bool reserve() noexcept override
    {
        ++reserved;
        return available;
    }
    void accepted() noexcept override
    {
        ++admitted;
    }
    const bool available;
    std::size_t reserved{0}, admitted{0};
};
const std::string gatewayId(32, '1');
const std::string password = "lobby-private-password-fixture";

std::int64_t civilNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
    )
        .count();
}

// Auth and Storage are external collaborator fixtures. Authority,
// WAL, Queue, two RoomWorkers, clients and actual RPC sockets remain
// real in every case.
struct Dependencies
{
    struct Claims
    {
        std::uint64_t player, epoch;
        std::int64_t expires;
    };
    boost::asio::io_context& io;
    std::unique_ptr<Server> auth, storage;
    bool holdAuth{false}, holdAuthHealth{false}, authReady{true},
        storageReady{true}, holdIdAllocation{false};
    rpc::Status authError{rpc::OK}, playerError{rpc::OK},
        saveError{rpc::OK};
    bool persistUnknown{false}, holdSaveResult{false};
    unsigned authCalls{0}, playerCalls{0}, saveCalls{0},
        matchCalls{0}, receiptCalls{0};
    unsigned cancellations{0};
    std::uint64_t issued{0}, nextId{1000};
    std::map<std::string, Claims> tokens;
    std::map<std::uint64_t, dto::MatchRecord> saved;
    std::vector<std::pair<Server::Completion, arena::rpc::Response>>
        held;
    std::vector<std::string> settlementKeys;
    std::vector<std::pair<std::string, std::string>> settlementTraces;
    std::vector<std::string> settlementTraceParents;
    explicit Dependencies(boost::asio::io_context& context)
        : io(context)
    {
        Server::Config config;
        config.service = "auth";
        config.callerTokens = {{"lobby", std::string(48, 'a')}};
        Server::Handlers handlers;
        handlers.emplace(
            "health.ready",
            [this](auto, auto, auto complete)
            {
                arena::rpc::Response result;
                if (!authReady)
                    result.set_status(rpc::UNAVAILABLE);
                if (holdAuthHealth)
                    held.emplace_back(
                        std::move(complete),
                        std::move(result)
                    );
                else
                    complete(std::move(result));
                return Server::Cancellation{};
            }
        );
        handlers.emplace(
            "auth.authenticate",
            [this](auto request, auto, auto complete)
            {
                ++authCalls;
                arena::auth::AuthenticateRequest input;
                const bool parsed = input.ParseFromString(
                    request.payload()
                );
                arena::security::eraseSecret(*request.mutable_payload(
                ));
                arena::rpc::Response response;
                std::optional<Claims> prior;
                std::uint64_t player = 0;
                if (parsed &&
                    input.credential_kind() ==
                        arena::auth::AuthenticateRequest::PASSWORD &&
                    input.credential() == password)
                {
                    if (input.account() == "alice")
                        player = 42;
                    if (input.account() == "bob")
                        player = 43;
                }
                else if (parsed && input.credential_kind() == arena::auth::AuthenticateRequest::JWT)
                {
                    const auto found = tokens.find(input.credential()
                    );
                    if (found != tokens.end() &&
                        found->second.expires > civilNow() &&
                        input.proposed_epoch() > found->second.epoch)
                    {
                        prior = found->second;
                        player = prior->player;
                    }
                }
                arena::security::eraseSecret(
                    *input.mutable_credential()
                );
                if (authError != rpc::OK)
                    response.set_status(authError);
                else if (!player || !input.proposed_epoch())
                    response.set_status(rpc::UNAUTHENTICATED);
                else
                {
                    arena::auth::AuthenticateReply reply;
                    reply.set_player_id(player);
                    reply.set_epoch(input.proposed_epoch());
                    reply.set_expires_at_unix(civilNow() + 300);
                    const auto token = "aGVhZGVy.Y2xhaW1z.c2ln" +
                                       std::to_string(++issued);
                    tokens.emplace(
                        token,
                        Claims{
                            player,
                            input.proposed_epoch(),
                            reply.expires_at_unix()}
                    );
                    reply.set_session_token(token);
                    reply.set_resumed(prior.has_value());
                    if (prior)
                    {
                        reply.set_previous_epoch(prior->epoch);
                        reply.set_previous_expires_at_unix(
                            prior->expires
                        );
                    }
                    reply.SerializeToString(response.mutable_payload()
                    );
                    arena::security::eraseSecret(
                        *reply.mutable_session_token()
                    );
                }
                if (holdAuth)
                {
                    held.emplace_back(
                        std::move(complete),
                        std::move(response)
                    );
                    return Server::Cancellation([this]
                                                { ++cancellations; });
                }
                complete(std::move(response));
                return Server::Cancellation{};
            }
        );
        auth = std::make_unique<Server>(
            io.get_executor(),
            std::move(config),
            std::move(handlers)
        );
        config = {};
        config.service = "storage";
        config.callerTokens = {{"lobby", std::string(48, 's')}};
        handlers.clear();
        for (const auto* method :
             {"health.ready",
              "player.get",
              "match.allocate_ids",
              "match.save_result",
              "match.get",
              "settlement.get"})
            handlers.emplace(
                method,
                [this, method](auto request, auto, auto complete)
                {
                    auto response = handle(method, request);
                    const std::string_view operation(method);
                    if ((holdIdAllocation &&
                         operation == "match.allocate_ids") ||
                        (holdSaveResult &&
                         operation == "match.save_result"))
                    {
                        held.emplace_back(
                            std::move(complete),
                            std::move(response)
                        );
                        return Server::Cancellation{};
                    }
                    complete(std::move(response));
                    return Server::Cancellation{};
                }
            );
        storage = std::make_unique<Server>(
            io.get_executor(),
            std::move(config),
            std::move(handlers)
        );
    }
    void release()
    {
        auto replies = std::move(held);
        held.clear();
        for (auto& [complete, response] : replies)
            complete(std::move(response));
    }
    arena::rpc::Response handle(
        std::string_view method, const arena::rpc::Request& request
    )
    {
        arena::rpc::Response response;
        if (method == "health.ready")
        {
            if (!storageReady)
                response.set_status(rpc::UNAVAILABLE);
            return response;
        }
        if (method == "player.get")
        {
            ++playerCalls;
            if (playerError != rpc::OK)
            {
                response.set_status(playerError);
                return response;
            }
            dto::PlayerGetRequest input;
            if (!input.ParseFromString(request.payload()))
            {
                response.set_status(rpc::INVALID_ARGUMENT);
                return response;
            }
            dto::PlayerGetReply reply;
            auto* player = reply.mutable_player();
            player->set_player_id(input.player_id());
            player->set_account_id(input.player_id());
            player->set_state("active");
            player->set_display_name("Fixture player");
            player->set_mmr(input.player_id() == 42 ? 1100 : 1105);
            reply.SerializeToString(response.mutable_payload());
            return response;
        }
        if (method == "match.allocate_ids")
        {
            dto::AllocateIdsRequest input;
            if (!input.ParseFromString(request.payload()) ||
                !input.count())
            {
                response.set_status(rpc::INVALID_ARGUMENT);
                return response;
            }
            dto::AllocateIdsReply reply;
            reply.set_first(nextId);
            nextId += input.count();
            reply.set_last(nextId - 1);
            reply.SerializeToString(response.mutable_payload());
            return response;
        }
        if (method == "match.save_result" || method == "match.get" ||
            method == "settlement.get")
        {
            settlementTraces.emplace_back(
                method,
                request.correlation_id()
            );
            settlementTraceParents.push_back(request.traceparent());
        }
        if (method == "match.save_result")
        {
            ++saveCalls;
            settlementKeys.push_back(request.idempotency_key());
            dto::SaveResultRequest input;
            if (!input.ParseFromString(request.payload()) ||
                !input.has_match())
            {
                response.set_status(rpc::INVALID_ARGUMENT);
                return response;
            }
            if (saveError == rpc::OK ||
                (saveError == rpc::OUTCOME_UNKNOWN && persistUnknown))
                saved.insert_or_assign(
                    input.match().match_id(),
                    input.match()
                );
            if (saveError != rpc::OK)
            {
                response.set_status(saveError);
                return response;
            }
            dto::SaveResultReply reply;
            *reply.mutable_match() = input.match();
            receipt(
                input.match().match_id(),
                *reply.mutable_settlement()
            );
            reply.SerializeToString(response.mutable_payload());
            return response;
        }
        if (method == "match.get")
        {
            ++matchCalls;
            dto::MatchGetRequest input;
            if (!input.ParseFromString(request.payload()))
            {
                response.set_status(rpc::INVALID_ARGUMENT);
                return response;
            }
            const auto found = saved.find(input.match_id());
            if (found == saved.end())
            {
                response.set_status(rpc::NOT_FOUND);
                return response;
            }
            dto::MatchGetReply reply;
            *reply.mutable_match() = found->second;
            reply.SerializeToString(response.mutable_payload());
            return response;
        }
        ++receiptCalls;
        dto::SettlementGetRequest input;
        if (!input.ParseFromString(request.payload()))
        {
            response.set_status(rpc::INVALID_ARGUMENT);
            return response;
        }
        if (!saved.contains(input.settlement_id()))
        {
            response.set_status(rpc::NOT_FOUND);
            return response;
        }
        dto::SettlementGetReply reply;
        receipt(input.settlement_id(), *reply.mutable_settlement());
        reply.SerializeToString(response.mutable_payload());
        return response;
    }
    static void
    receipt(std::uint64_t id, dto::SettlementRecord& value)
    {
        value.set_settlement_id(id);
        value.set_match_id(id);
        value.set_event_id("01020304-0506-5708-890a-0b0c0d0e0f10");
        value.set_replayed(true);
    }
};

/** @brief Transparently forwards actual Worker frames while retaining
 * the first successful Create reply before Authority submission. */
class CreateReplyGate
{
    using Tcp = boost::asio::ip::tcp;
    struct Peer : std::enable_shared_from_this<Peer>
    {
        CreateReplyGate& owner;
        Tcp::socket front, back;
        std::array<unsigned char, 4> header{};
        std::string request, response, method;
        bool closed{false};
        explicit Peer(CreateReplyGate& value)
            : owner(value)
            , front(value.io)
            , back(value.io)
        {
        }
        std::uint32_t length() const
        {
            return (std::uint32_t(header[0]) << 24) |
                   (std::uint32_t(header[1]) << 16) |
                   (std::uint32_t(header[2]) << 8) | header[3];
        }
        void close()
        {
            if (std::exchange(closed, true))
                return;
            boost::system::error_code ignored;
            front.close(ignored);
            back.close(ignored);
            owner.peers.erase(shared_from_this());
        }
        void readRequest()
        {
            const auto self = shared_from_this();
            boost::asio::async_read(
                front,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    const auto size = self->length();
                    if (error || !size ||
                        size > arena::internal_rpc::Client::maxFrame)
                        return self->close();
                    self->request.resize(size);
                    boost::asio::async_read(
                        self->front,
                        boost::asio::buffer(self->request),
                        [self](auto error, auto)
                        {
                            arena::rpc::Request parsed;
                            if (error ||
                                !parsed.ParseFromString(self->request
                                ))
                                return self->close();
                            self->method = parsed.method();
                            self->back.async_connect(
                                self->owner.target,
                                [self](auto error)
                                {
                                    if (error)
                                        return self->close();
                                    self->request.insert(
                                        0,
                                        reinterpret_cast<const char*>(
                                            self->header.data()
                                        ),
                                        4
                                    );
                                    boost::asio::async_write(
                                        self->back,
                                        boost::asio::buffer(
                                            self->request
                                        ),
                                        [self](auto error, auto)
                                        {
                                            if (error)
                                                return self->close();
                                            self->readResponse();
                                        }
                                    );
                                }
                            );
                        }
                    );
                }
            );
        }
        void readResponse()
        {
            const auto self = shared_from_this();
            boost::asio::async_read(
                back,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    const auto size = self->length();
                    if (error || !size ||
                        size > arena::internal_rpc::Client::maxFrame)
                        return self->close();
                    self->response.resize(size);
                    boost::asio::async_read(
                        self->back,
                        boost::asio::buffer(self->response),
                        [self](auto error, auto)
                        {
                            if (error)
                                return self->close();
                            arena::rpc::Response parsed;
                            if (self->owner.hold &&
                                self->method == "room.create" &&
                                parsed.ParseFromString(self->response
                                ) &&
                                parsed.status() == rpc::OK)
                            {
                                if (self->owner.held)
                                {
                                    ADD_FAILURE()
                                        << "unexpected second Create";
                                    return self->close();
                                }
                                self->owner.held = self;
                                return;
                            }
                            self->send();
                        }
                    );
                }
            );
        }
        void send()
        {
            const auto self = shared_from_this();
            response.insert(
                0,
                reinterpret_cast<const char*>(header.data()),
                4
            );
            boost::asio::async_write(
                front,
                boost::asio::buffer(response),
                [self](auto, auto) { self->close(); }
            );
        }
    };
    boost::asio::io_context& io;
    Tcp::acceptor acceptor;
    Tcp::endpoint target;
    std::set<std::shared_ptr<Peer>> peers;
    std::shared_ptr<Peer> held;
    bool hold{true};
    void accept()
    {
        const auto peer = std::make_shared<Peer>(*this);
        acceptor.async_accept(
            peer->front,
            [this, peer](auto error)
            {
                if (!error)
                {
                    peers.insert(peer);
                    peer->readRequest();
                    accept();
                }
            }
        );
    }

public:
    CreateReplyGate(
        boost::asio::io_context& context, std::uint16_t port
    )
        : io(context)
        , acceptor(
              context, {boost::asio::ip::address_v4::loopback(), 0}
          )
        , target(boost::asio::ip::address_v4::loopback(), port)
    {
        accept();
    }
    std::uint16_t port() const
    {
        return acceptor.local_endpoint().port();
    }
    bool waiting() const
    {
        return bool(held);
    }
    arena::room::CreateReply reply() const
    {
        arena::rpc::Response envelope;
        arena::room::CreateReply result;
        if (!held || !envelope.ParseFromString(held->response) ||
            envelope.status() != rpc::OK ||
            !result.ParseFromString(envelope.payload()))
            throw std::runtime_error(
                "missing actual Worker Create reply"
            );
        return result;
    }
    void release()
    {
        hold = false;
        if (const auto peer = std::exchange(held, {}))
            peer->send();
    }
    ~CreateReplyGate()
    {
        boost::system::error_code ignored;
        acceptor.close(ignored);
        held.reset();
        while (!peers.empty())
            (*peers.begin())->close();
    }
};

struct Harness
{
    enum class RoomOwners
    {
        Shared,
        Dedicated
    };
    struct RoomExecutors
    {
        boost::asio::thread_pool coordinator{1};
        std::array<boost::asio::thread_pool, 2> workers{
            boost::asio::thread_pool{1}, boost::asio::thread_pool{1}};
    };

    boost::asio::io_context io;
    Dependencies dependencies{io};
    std::optional<RoomExecutors> roomExecutors;
    std::filesystem::path directory;
    LobbyService::Config config;
    std::unique_ptr<LobbyService> service;
    std::array<std::unique_ptr<::service::room::RoomWorker>, 2>
        workers;
    std::uint64_t requestId{0};
    explicit Harness(
        bool startNow = true, RoomOwners owners = RoomOwners::Shared
    )
    {
        if (owners == RoomOwners::Dedicated)
        {
            // Initialize shared reflection state before the room
            // owners begin handling RPC and WAL publications.
            (void)google::protobuf::DescriptorPool::generated_pool();
            (void
            )google::protobuf::UnknownFieldSet::default_instance();
            roomExecutors.emplace();
        }
        std::string pattern = (std::filesystem::temp_directory_path(
                               ) /
                               "arena-lobby-service-XXXXXX")
                                  .string();
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error(
                "cannot create private Lobby journal directory"
            );
        directory = pattern;
        config.authority.journal.directory = directory / "lobby";
        std::filesystem::create_directories(
            config.authority.journal.directory
        );
        config.authority.bootId = "lobby-service-test-boot";
        config.authority.wallNow = civilNow;
        config.authority.rooms.externalTicks = true;
        config.authority.rooms.externalSettlement = true;
        config.authority.rooms.battleDurationTicks = 6;
        config.authority.rooms.readyTimeoutTicks = 200;
        config.authority.rooms.resultRetention = 5s;
        config.authority.registry.grace = 1s;
        config.auth.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies.auth->port()};
        config.auth.token = std::string(48, 'a');
        config.auth.maxInflight = 16;
        config.storage.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies.storage->port()};
        config.storage.token = std::string(48, 's');
        config.storage.maxInflight = 16;
        config.maxJobs = 16;
        config.transportLease = 5s;
        config.receiptRetention = 10s;
        config.settlementMaxElapsed = 2s;
        config.settlementMaxAttempts = 4;
        config.retryBase = 10ms;
        config.retryMax = 20ms;
        config.rooms.token = std::string(48, 'r');
        config.rooms.maxInflight = 32;
        config.rooms.timeout = 1s;
        for (std::size_t index = 0; index != workers.size(); ++index)
        {
            ::service::room::RoomWorker::Config worker;
            worker.nodeId = index ? "room-b" : "room-a";
            worker.token = config.rooms.token;
            worker.directory = directory / worker.nodeId;
            const boost::asio::any_io_executor workerExecutor =
                roomExecutors
                    ? boost::asio::any_io_executor(
                          roomExecutors->workers[index].get_executor()
                      )
                    : boost::asio::any_io_executor(io.get_executor());
            workers[index] = std::make_unique<
                service::room::RoomWorker>(workerExecutor, worker);
            config.rooms.nodes.push_back(
                {worker.nodeId,
                 {boost::asio::ip::address_v4::loopback(),
                  workers[index]->port()}}
            );
        }
        if (!until(
                [&] {
                    return workers[0]->stats().ready &&
                           workers[1]->stats().ready;
                }
            ))
            throw std::runtime_error(
                "real Room workers did not become ready"
            );
        if (startNow)
            start();
    }
    ~Harness()
    {
        unblockLobbySync();
        stop();
        for (auto& worker : workers)
            worker->stop();
        EXPECT_TRUE(until(
            [&] {
                return workers[0]->stats().stopped &&
                       workers[1]->stats().stopped;
            }
        ));
        for (auto& worker : workers)
        {
            EXPECT_TRUE(worker->stats().journalClosed);
            EXPECT_EQ(worker->stats().activeJobs, 0u);
            EXPECT_EQ(worker->stats().journalPending, 0u);
            EXPECT_EQ(worker->stats().rpcActive, 0u);
            EXPECT_EQ(worker->stats().rpcPeers, 0u);
            worker.reset();
        }
        roomExecutors.reset();
        dependencies.release();
        dependencies.auth->stop();
        dependencies.storage->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return dependencies.auth->stats().stopped &&
                       dependencies.storage->stats().stopped;
            }
        ));
        dependencies.auth.reset();
        dependencies.storage.reset();
        io.restart();
        io.poll();
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);
    }
    template <class Predicate>
    bool
    until(Predicate predicate, std::chrono::milliseconds budget = 4s)
    {
        const auto end = Clock::now() + budget;
        while (!predicate() && Clock::now() < end)
        {
            io.restart();
            io.run_for(1ms);
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    void pump(std::chrono::milliseconds duration)
    {
        const auto end = Clock::now() + duration;
        while (Clock::now() < end)
        {
            io.restart();
            io.run_for(1ms);
        }
    }
    void start()
    {
        const boost::asio::any_io_executor coordinatorExecutor =
            roomExecutors
                ? boost::asio::any_io_executor(
                      roomExecutors->coordinator.get_executor()
                  )
                : boost::asio::any_io_executor{};
        service = std::make_unique<LobbyService>(
            io.get_executor(),
            config,
            coordinatorExecutor
        );
        if (!until(
                [&] {
                    return service->stats().initialized ||
                           service->stats().failed;
                }
            ) ||
            service->stats().failed)
            throw std::runtime_error("Lobby initialization failed");
        if (!until([&] { return service->stats().ready; }))
            throw std::runtime_error("Lobby readiness timed out");
    }
    void stop()
    {
        if (!service)
            return;
        service->stop();
        dependencies.release();
        EXPECT_TRUE(until([&] { return service->stats().stopped; }));
        EXPECT_EQ(service->stats().active, 0u);
        EXPECT_EQ(service->stats().authInflight, 0u);
        EXPECT_EQ(service->stats().storageInflight, 0u);
        EXPECT_EQ(service->stats().roomInflight, 0u);
        EXPECT_EQ(service->stats().coordinatorPending, 0u);
        service.reset();
        io.restart();
        io.poll();
    }
    void restart()
    {
        stop();
        start();
    }
    static Context context(std::chrono::milliseconds budget = 2s)
    {
        return {
            Clock::now() + budget,
            "gateway-lobby-fixture",
            {"gateway", "lobby"}};
    }
    arena::lobby::ExecuteRequest request(
        std::uint64_t connection,
        const arena::lobby::ExecuteReply* session = nullptr
    )
    {
        arena::lobby::ExecuteRequest value;
        value.set_gateway_instance(gatewayId);
        value.set_connection_id(connection);
        value.mutable_message()->set_request_id(++requestId);
        if (session)
        {
            value.set_player_id(session->session().player_id());
            value.set_session_epoch(session->session().epoch());
        }
        return value;
    }
    Execute execute(
        arena::lobby::ExecuteRequest request,
        Context parent = context()
    )
    {
        std::optional<Execute> result;
        auto accepted = service->execute(
            std::move(request),
            std::move(parent),
            [&](auto reply) { result.emplace(std::move(reply)); }
        );
        if (!accepted)
            return std::unexpected(accepted.error());
        if (!until([&] { return result.has_value(); }))
            throw std::runtime_error("Lobby execution timed out");
        return std::move(*result);
    }
    arena::lobby::ExecuteRequest loginRequest(
        std::string account,
        std::uint64_t connection,
        std::string operation,
        std::string credential = password,
        bool jwt = false
    )
    {
        auto value = request(connection);
        value.mutable_message()->set_msg_id(wire::MSG_LOGIN_REQUEST);
        auto* login = value.mutable_message()->mutable_login_request(
        );
        login->set_account(std::move(account));
        login->set_credential(std::move(credential));
        login->set_operation_key(std::move(operation));
        login->set_credential_kind(
            jwt ? wire::CREDENTIAL_JWT : wire::CREDENTIAL_PASSWORD
        );
        return value;
    }
    arena::lobby::ExecuteReply login(
        std::string account,
        std::uint64_t connection,
        std::string operation,
        std::string credential = password,
        bool jwt = false
    )
    {
        auto result = execute(loginRequest(
            std::move(account),
            connection,
            std::move(operation),
            std::move(credential),
            jwt
        ));
        if (!result || !result->message().has_login_response() ||
            !result->message().login_response().accepted())
            throw std::runtime_error("fixture login failed");
        return std::move(*result);
    }
    Execute state(
        std::uint64_t connection,
        const arena::lobby::ExecuteReply& session
    )
    {
        auto value = request(connection, &session);
        value.mutable_message()->mutable_session_state_request();
        return execute(std::move(value));
    }
    Execute roomStatus(
        std::uint64_t connection,
        const arena::lobby::ExecuteReply& session
    )
    {
        auto value = request(connection, &session);
        value.mutable_message()->mutable_room_status_request();
        return execute(std::move(value));
    }
    void joinRoom(
        std::uint64_t connection,
        const arena::lobby::ExecuteReply& session,
        std::uint64_t room
    )
    {
        auto value = request(connection, &session);
        value.mutable_message()
            ->mutable_room_join_request()
            ->set_room_id(room);
        auto result = execute(std::move(value));
        ASSERT_TRUE(result);
        ASSERT_TRUE(result->message().has_room_join_response());
    }
    arena::lobby::HeartbeatReply
    heartbeat(std::vector<std::uint64_t> ids)
    {
        arena::lobby::HeartbeatRequest request;
        request.set_gateway_instance(gatewayId);
        for (const auto id : ids)
            request.add_connection_ids(id);
        std::optional<
            LobbyService::Result<arena::lobby::HeartbeatReply>>
            reply;
        auto accepted = service->heartbeat(
            request,
            context(),
            [&](auto r) { reply.emplace(std::move(r)); }
        );
        if (!accepted || !until([&] { return reply.has_value(); }) ||
            !*reply)
            throw std::runtime_error("heartbeat failed");
        return std::move(**reply);
    }
    void detach(
        std::uint64_t connection,
        const arena::lobby::ExecuteReply& session
    )
    {
        arena::lobby::DetachRequest request;
        request.set_gateway_instance(gatewayId);
        request.set_connection_id(connection);
        request.set_player_id(session.session().player_id());
        request.set_session_epoch(session.session().epoch());
        std::optional<LobbyService::Result<arena::lobby::DetachReply>>
            reply;
        auto accepted = service->detach(
            request,
            context(),
            [&](auto r) { reply.emplace(std::move(r)); }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(until([&] { return reply.has_value(); }));
        ASSERT_TRUE(*reply);
        EXPECT_GT((**reply).committed_revision(), 0u);
    }
    struct Match
    {
        std::uint64_t id, room, incarnation, aliceEpoch, bobEpoch;
        arena::lobby::ExecuteReply alice, bob;
    };
    Match match(
        std::array<std::string_view, 2> joinTraces = {},
        std::array<std::string_view, 2> joinTraceParents = {}
    )
    {
        auto alice = login("alice", 1, "match-alice-00000001");
        auto bob = login("bob", 2, "match-bob-0000000001");
        for (const auto* session : {&alice, &bob})
        {
            auto value = request(session == &alice ? 1 : 2, session);
            value.mutable_message()
                ->mutable_match_join_request()
                ->set_join_key(9);
            auto parent = context();
            const auto slot = session == &alice ? 0 : 1;
            const auto trace = joinTraces[slot];
            if (!trace.empty())
                parent.correlationId = trace;
            parent.traceParent = arena::tracing::parseTraceParent(
                joinTraceParents[slot]
            );
            auto joined = execute(
                std::move(value),
                std::move(parent)
            );
            if (!joined ||
                !joined->message().has_match_join_response())
                throw std::runtime_error("match join failed");
            EXPECT_EQ(
                joined->message().match_join_response().state().mmr(),
                session == &alice ? 1100u : 1105u
            );
        }
        std::optional<arena::protocol::RoomStatus> status;
        if (!until(
                [&]
                {
                    auto result = roomStatus(1, alice);
                    if (result &&
                        result->message().has_room_status_response())
                        status = result->message()
                                     .room_status_response()
                                     .state();
                    return status.has_value();
                }
            ))
            throw std::runtime_error("managed room not allocated");
        if (status->members_size() != 2)
            throw std::runtime_error("incomplete match cohort");
        Match result{
            status->match_id(),
            status->snapshot().room_id(),
            status->snapshot().incarnation(),
            0,
            0,
            std::move(alice),
            std::move(bob)};
        for (const auto& member : status->members())
            (member.player_id() == 42
                 ? result.aliceEpoch
                 : result.bobEpoch) = member.member_epoch();
        return result;
    }
    void ready(const Match& match)
    {
        for (unsigned i = 0; i != 2; ++i)
        {
            const auto& session = i ? match.bob : match.alice;
            auto value = request(i + 1, &session);
            auto* ready = value.mutable_message()
                              ->mutable_room_ready_request();
            ready->set_ready(true);
            ready->set_actor_incarnation(match.incarnation);
            ready->set_membership_epoch(
                i ? match.bobEpoch : match.aliceEpoch
            );
            auto result = execute(std::move(value));
            ASSERT_TRUE(result);
            ASSERT_TRUE(result->message().has_room_ready_response());
        }
    }
};
struct DurableRooms
{
    CoreCheckpoint core;
    std::map<RoomIdentity, service::room::RuntimeImage> images;
    std::map<RoomIdentity, RoomRouteLifecycle> lifecycle;
};
arena::lobby_meta::Metadata
durableMetadata(Harness& fixture, DurableRooms* rooms = nullptr)
{
    fixture.stop();
    arena::lobby_meta::Metadata metadata;
    {
        AtomicJournal reader(
            fixture.io.get_executor(),
            fixture.config.authority.journal
        );
        const auto snapshot = reader.snapshot();
        const auto found = snapshot->values.find("authority/meta");
        if (found == snapshot->values.end() ||
            !metadata.ParseFromString(found->second))
            throw std::runtime_error("durable metadata missing");
        const auto core = decodeCoreCheckpoint(
            snapshot->values.at("authority/core")
        );
        EXPECT_TRUE(core);
        if (core)
        {
            EXPECT_TRUE(core->distributedRooms);
            EXPECT_TRUE(core->rooms.actors.empty());
            EXPECT_TRUE(core->rooms.matches.empty());
        }
        if (rooms)
        {
            if (!core)
                throw std::runtime_error("missing durable core");
            rooms->core = *core;
            RoomMigration migration(
                fixture.config.authority.directoryLimits,
                fixture.config.authority.bootId
            );
            const auto directory = migration.load(reader);
            if (!directory)
                throw std::runtime_error("invalid durable directory");
            for (const auto id : (*directory)->ids())
            {
                const auto* route = (*directory)->find(id);
                auto image = service::room::wire::decodeImage(
                    route->image.checkpoint
                );
                if (!image)
                    throw std::runtime_error(
                        "invalid durable room image"
                    );
                rooms->images.emplace(id, std::move(*image));
                rooms->lifecycle.emplace(id, route->lifecycle);
            }
        }
        const auto archives = assembleReplayArchives(*snapshot);
        EXPECT_TRUE(archives);
        reader.stop();
        EXPECT_TRUE(fixture.until([&]
                                  { return reader.stats().closed; }));
    }
    return metadata;
}

TEST(LobbyService, RefillsTicketIdsWhileOldTicketsRemain)
{
    for (const std::uint64_t gap : {0u, 17u})
    {
        SCOPED_TRACE(gap);
        Harness h(false);
        h.config.authority.autoTicks = false;
        h.start();
        auto metadata = durableMetadata(h);
        const auto oldLast = metadata.ticket_last();
        ASSERT_GT(oldLast, 31U);
        const auto oldNext = oldLast - 31;
        metadata.set_ticket_next(oldNext);
        {
            AtomicJournal writer(
                h.io.get_executor(),
                h.config.authority.journal
            );
            const auto snapshot = writer.snapshot();
            std::optional<AtomicJournal::Result> acknowledged;
            ASSERT_TRUE(writer.commit(
                snapshot->revision,
                {{"authority/meta", metadata.SerializeAsString()}},
                [&](auto result) { acknowledged.emplace(result); }
            ));
            ASSERT_TRUE(
                h.until([&] { return acknowledged.has_value(); })
            );
            ASSERT_TRUE(*acknowledged);
            writer.stop();
            ASSERT_TRUE(h.until([&] { return writer.stats().closed; })
            );
        }

        const auto replacement = h.dependencies.nextId + gap;
        h.dependencies.nextId = replacement;
        h.dependencies.holdIdAllocation = true;
        h.start();
        ASSERT_TRUE(h.until(
            [&] { return !h.dependencies.held.empty(); },
            700ms
        ));
        EXPECT_TRUE(h.service->stats().ready);
        const auto session = h.login(
            "alice",
            1,
            "refill-alice-000001"
        );
        auto request = h.request(1, &session);
        request.mutable_message()
            ->mutable_match_join_request()
            ->set_join_key(1);
        const auto joined = h.execute(std::move(request));
        ASSERT_TRUE(joined);
        ASSERT_TRUE(joined->message().has_match_join_response());
        EXPECT_EQ(
            joined->message().match_join_response().state().ticket_id(
            ),
            oldNext
        );
        EXPECT_TRUE(h.service->stats().ready);
        const auto before = h.service->stats().authority.committed;

        h.dependencies.holdIdAllocation = false;
        h.dependencies.release();
        ASSERT_TRUE(h.until(
            [&] {
                return h.service->stats().authority.committed >
                       before;
            }
        ));
        EXPECT_TRUE(h.service->stats().ready);
        const auto after = durableMetadata(h);
        EXPECT_EQ(after.ticket_last(), replacement + 255);
        EXPECT_EQ(
            after.ticket_next(),
            gap ? replacement : oldNext + 1
        );
    }
}

/** @brief Recovers genuine public aggregate/codec/WAL values for the
 * exact production cohort. This is a seam test fixture, not a public
 * deployment run. */
NormalAckManifest seedNormalAckRooms(Harness& h)
{
    constexpr auto count = NormalAckManifest::roomCount + 1;
    h.config.authority.rooms.maxRooms = count;
    h.config.authority.rooms.battleDurationTicks = 20'000;
    h.config.authority.directoryLimits.maxCommands = 2048;
    h.start();
    h.stop();
    // The recovered directory names this live process generation; a
    // stable node name would correctly trigger owner recovery.
    const auto owner = h.workers[0]->stats().workerId;
    if (owner.empty())
        throw std::runtime_error("NORMAL fixture owner is not ready");
    NormalAckManifest manifest;
    {
        AtomicJournal store(
            h.io.get_executor(),
            h.config.authority.journal
        );
        const auto durable = store.snapshot();
        auto core = decodeCoreCheckpoint(
            durable->values.at("authority/core")
        );
        arena::lobby_meta::Metadata metadata;
        if (!core || !metadata.ParseFromString(
                         durable->values.at("authority/meta")
                     ))
            throw std::runtime_error(
                "cannot recover NORMAL fixture roots"
            );
        metadata.clear_transports();
        metadata.set_reserved_epoch(count * 2);
        metadata.set_transport_high_water(count * 2);
        metadata.set_incarnation_high_water(count);
        metadata.set_ticket_next(10000);
        metadata.set_ticket_last(20000);
        core->registry.epochWatermark = count * 2;
        core->registry.sessionWatermark = count * 2;
        core->rooms.incarnationHighWater = count;
        core->distributedRooms = true;
        const auto now = Clock::now().time_since_epoch().count();
        const auto wall = civilNow();
        std::vector<RoomDirectoryCommand> creates;
        RoomMigration migration(
            h.config.authority.directoryLimits,
            h.config.authority.bootId
        );
        auto loaded = migration.load(store);
        if (!loaded)
            throw std::runtime_error(
                "cannot load NORMAL fixture directory"
            );
        auto directory = *loaded;
        auto publish = [&]
        {
            const auto registry = OnlineRegistry::validateCheckpoint(
                core->registry,
                h.config.authority.registry
            );
            if (!registry)
                throw std::runtime_error(
                    "invalid NORMAL fixture registry"
                );
            auto candidate = migration.plan(*directory, creates, now);
            const auto encoded = encodeCoreCheckpoint(*core);
            if (!candidate || !encoded)
                throw std::runtime_error(
                    "invalid NORMAL fixture candidate"
                );
            std::string encodedMetadata;
            if (!metadata.SerializeToString(&encodedMetadata))
                throw std::runtime_error(
                    "cannot encode NORMAL fixture metadata"
                );
            auto mutations = candidate->mutations();
            mutations.push_back({"authority/core", *encoded});
            mutations.push_back(
                {"authority/meta", std::move(encodedMetadata)}
            );
            std::optional<AtomicJournal::Result> acknowledged;
            if (!store.commit(
                    candidate->expectedRevision(),
                    std::move(mutations),
                    [&](auto value) { acknowledged.emplace(value); }
                ) ||
                !h.until([&] { return acknowledged.has_value(); }) ||
                !*acknowledged)
                throw std::runtime_error(
                    "NORMAL fixture WAL was not acknowledged"
                );
            auto published = migration.publish(
                std::move(*candidate),
                store,
                **acknowledged
            );
            if (!published)
                throw std::runtime_error(
                    "NORMAL fixture publication rejected"
                );
            directory = std::move(*published);
            creates.clear();
        };
        constexpr std::size_t commandsPerRoom = 7;
        for (std::size_t index = 0; index != count; ++index)
        {
            const auto match = index + 1;
            const RoomIdentity identity{
                (std::uint64_t{1} << 63) | match,
                match};
            if (index < manifest.normal.size())
                manifest.normal[index] = identity;
            else
                manifest.hot = identity;
            const auto firstId = index * 2 + 1;
            const auto secondId = firstId + 1;
            const service::room::Member first{
                arena::domain::PlayerId{firstId},
                arena::domain::SessionId{firstId},
                1};
            const service::room::Member second{
                arena::domain::PlayerId{secondId},
                arena::domain::SessionId{secondId},
                1};
            const service::room::RuntimeAllocation allocation{
                match,
                {first, second},
                {1500, 1500}};
            const ManagedRoom managed{
                match,
                arena::domain::RoomId{identity.room},
                {{{first.playerId,
                   first.sessionId,
                   first.epoch,
                   1500},
                  {second.playerId,
                   second.sessionId,
                   second.epoch,
                   1500}}}};
            RegistryRoomCheckpoint registryRoom{
                managed.roomId,
                {},
                {}};
            service::room::RuntimeCutoff cutoff;
            cutoff.nowNanos = now;
            cutoff.wallMillis = static_cast<std::uint64_t>(wall) *
                                1000;
            for (std::size_t slot = 0; slot != 2; ++slot)
            {
                const auto& member = allocation.members[slot];
                const auto player = member.playerId;
                const auto session = member.sessionId;
                const auto id = player.value();
                registryRoom.players.push_back(player);
                core->registry.entries.push_back(
                    {{player,
                      session,
                      id,
                      id,
                      Presence::Online,
                      managed.roomId,
                      {},
                      1},
                     {player, id, id},
                     wall + 3600,
                     true}
                );
                auto* transport = metadata.add_transports();
                transport->set_gateway_instance(gatewayId);
                transport->set_connection_id(id);
                transport->set_handle(id);
                transport->set_player_id(id);
                transport->set_epoch(id);
                transport->set_token_expires_at_unix(wall + 3600);
                transport->set_lease_deadline_nanos(
                    now + 3'600'000'000'000LL
                );
                cutoff.roster.push_back({member, id, id, true});
                cutoff.currentAuthorizations.push_back(
                    cutoff.roster.back()
                );
                service::room::RuntimeCommand ready;
                ready.kind = service::room::RuntimeCommandKind::Ready;
                ready.caller = cutoff.roster.back();
                ready.incarnation = identity.incarnation;
                ready.ready = true;
                cutoff.commands.push_back(ready);
            }
            registryRoom.managed = managed;
            core->registry.rooms.push_back(std::move(registryRoom));
            const service::room::RuntimePolicy policy{
                h.config.authority.rooms.actor,
                h.config.authority.rooms.maxPendingPerRoom,
                h.config.authority.rooms.battleDurationTicks,
                h.config.authority.rooms.readyTimeoutTicks,
                h.config.authority.rooms.resultRetention.count() *
                    1'000'000};
            auto initial = service::room::RoomRuntime::create(
                managed.roomId,
                identity.incarnation,
                policy,
                allocation,
                cutoff.wallMillis
            );
            if (!initial)
                throw std::runtime_error(
                    "cannot create NORMAL fixture room"
                );
            const auto
                initialBytes = service::room::wire::encodeImage(
                    *initial
                );
            if (!initialBytes)
                throw std::runtime_error(
                    "cannot encode NORMAL initial image"
                );
            creates.push_back(RoomCreate{
                identity,
                owner,
                {initial->actor.tick,
                 initial->actor.checksum,
                 0,
                 *initialBytes,
                 initial->logicalCutoff}});
            // Accept the actual Ready commands before their original
            // cutoff.
            for (std::size_t slot = 0; slot != cutoff.commands.size();
                 ++slot)
            {
                const auto
                    command = service::room::wire::encodeCommand(
                        cutoff.commands[slot]
                    );
                if (!command)
                    throw std::runtime_error(
                        "cannot encode NORMAL Ready command"
                    );
                creates.push_back(RoomAccept{
                    identity,
                    1,
                    {"normal-seed/ready/" + std::to_string(slot + 1),
                     RoomIngressKind::Ready,
                     0,
                     *command}});
            }
            auto acceptTick =
                [&](const service::room::RuntimeCutoff& value,
                    std::uint64_t tick)
            {
                auto context = value;
                context.commands.clear();
                const auto
                    encoded = service::room::wire::encodeCutoff(
                        context
                    );
                if (!encoded)
                    throw std::runtime_error(
                        "cannot encode NORMAL seed cutoff"
                    );
                creates.push_back(RoomAccept{
                    identity,
                    1,
                    {"tick/" + std::to_string(tick),
                     RoomIngressKind::Tick,
                     tick,
                     *encoded}});
            };
            auto apply =
                [&](const service::room::RuntimeImage& before,
                    const service::room::RuntimeProposal& proposal,
                    std::uint64_t cursor,
                    std::vector<RoomAppliedReply> replies)
            {
                if (!proposal.replay ||
                    proposal.replay->tick != before.actor.tick + 1)
                    throw std::runtime_error(
                        "NORMAL seed step lacks its actual replay"
                    );
                const auto image = service::room::wire::encodeImage(
                    proposal.image
                );
                const auto
                    replay = service::room::wire::encodeReplayLog(
                        {before.policy.actor,
                         before.actor,
                         {*proposal.replay}}
                    );
                if (!image || !replay)
                    throw std::runtime_error(
                        "cannot encode NORMAL seed Apply"
                    );
                creates.push_back(RoomApply{
                    identity,
                    owner,
                    1,
                    {proposal.image.actor.tick,
                     proposal.image.actor.checksum,
                     cursor,
                     *image,
                     proposal.image.logicalCutoff},
                    std::move(replies),
                    RoomReplayExtent{
                        proposal.replay->tick,
                        proposal.replay->tick,
                        *replay}});
            };
            acceptTick(cutoff, 1);
            auto ready = service::room::RoomRuntime::step(
                *initial,
                cutoff
            );
            if (!ready)
                throw std::runtime_error(
                    "cannot ready NORMAL fixture room"
                );
            if (ready->results.size() != 2 ||
                ready->results[0].error || ready->results[1].error)
                throw std::runtime_error(
                    "NORMAL seed Ready command was rejected"
                );
            apply(*initial, *ready, 3, {{1, {}}, {2, {}}, {3, {}}});
            cutoff.commands.clear();
            cutoff.nowNanos += 50'000'000;
            cutoff.wallMillis += 50;
            acceptTick(cutoff, 2);
            auto playing = service::room::RoomRuntime::step(
                ready->image,
                cutoff
            );
            if (!playing || !playing->image.managed ||
                playing->image.managed->phase !=
                    service::room::RuntimePhase::Playing)
                throw std::runtime_error(
                    "NORMAL fixture did not enter Playing"
                );
            apply(ready->image, *playing, 4, {{4, {}}});
            // Keep every original seed command within the configured
            // public planner bound, and publish roots with each
            // complete room group.
            if (index + 1 == count ||
                creates.size() + commandsPerRoom >
                    h.config.authority.directoryLimits.maxCommands)
                publish();
        }
        const auto histories = inspectReplayArchives(
            *store.snapshot(),
            {},
            h.config.authority.journal.maxKeys
        );
        if (!histories)
            throw std::runtime_error(
                "NORMAL seed replay inspection rejected: " +
                std::to_string(static_cast<int>(histories.error().code
                ))
            );
        if (histories->size() != count)
            throw std::runtime_error("NORMAL seed replay history "
                                     "count differs from exact cohort"
            );
        // Recovered same-process ownership includes the real private
        // cache. Install canonical images through the production RPC
        // before starting the observer; this creates no NORMAL ACK.
        RoomClient installer(h.io.get_executor(), h.config.rooms);
        for (const auto& tail : *histories)
        {
            const auto* route = directory->find(
                {tail.roomId, tail.incarnation}
            );
            if (!route || route->initialTick != 0 ||
                route->image.tick != 2 || tail.firstTick != 1 ||
                tail.lastTick != 2 ||
                tail.checksum != route->image.checksum)
                throw std::runtime_error(
                    "NORMAL seed replay does not link tick0 to "
                    "Playing tick2"
                );
            const auto image = service::room::wire::decodeImage(
                route->image.checkpoint
            );
            if (!image ||
                !service::room::RoomRuntime::validate(*image) ||
                !image->managed ||
                image->managed->phase !=
                    service::room::RuntimePhase::Playing)
                throw std::runtime_error("NORMAL seed replay tail is "
                                         "not a valid Playing image");
            const auto packed = service::room::wire::packImage(
                *image,
                route->image.cursor
            );
            if (!packed ||
                packed->opaque() != route->image.checkpoint ||
                packed->physical_tick() != route->image.tick ||
                packed->logical_tick() != route->image.logicalTick ||
                packed->checksum() != route->image.checksum ||
                route->owner != owner)
                throw std::runtime_error(
                    "NORMAL canonical activation image differs"
                );
            arena::room::ActivateRequest request;
            request.set_version(1);
            request.set_worker_id(owner);
            request.set_owner_epoch(route->ownerEpoch);
            request.set_directory_revision(directory->revision());
            *request.mutable_image() = *packed;
            auto installed = std::make_shared<std::optional<
                RoomClient::Result<arena::room::CacheReceipt>>>();
            const auto accepted = installer.activate(
                std::move(request),
                {Clock::now() + 1s,
                 "normal-seed-activate",
                 {"lobby"}},
                [installed](auto value)
                { installed->emplace(std::move(value)); }
            );
            if (!accepted ||
                !h.until([&] { return installed->has_value(); }) ||
                !**installed)
                throw std::runtime_error(
                    "NORMAL actual Worker activation was not "
                    "acknowledged"
                );
            const auto& receipt = ***installed;
            // The real CacheReceipt carries the image fingerprint,
            // which binds physical tick/checksum and all opaque
            // bytes.
            if (receipt.version() != 1 ||
                receipt.worker_id() != owner || !receipt.active() ||
                receipt.owner_epoch() != route->ownerEpoch ||
                receipt.directory_revision() !=
                    directory->revision() ||
                receipt.room_id() != route->identity.room ||
                receipt.incarnation() !=
                    route->identity.incarnation ||
                receipt.cursor() != route->image.cursor ||
                receipt.logical_tick() != route->image.logicalTick ||
                receipt.fingerprint() != packed->fingerprint())
                throw std::runtime_error("NORMAL Worker receipt "
                                         "differs from canonical seed"
                );
        }
        installer.stop();
        if (!h.until(
                [&]
                {
                    return !installer.inflight() &&
                           !h.workers[0]->stats().activeJobs &&
                           !h.workers[0]->stats().journalPending &&
                           !h.workers[0]->stats().rpcActive &&
                           !h.workers[0]->stats().rpcPeers;
                }
            ) ||
            h.workers[0]->stats().activeRoutes != count)
            throw std::runtime_error(
                "NORMAL exact Worker cache did not physically settle"
            );
        store.stop();
        if (!h.until([&] { return store.stats().closed; }))
            throw std::runtime_error(
                "NORMAL fixture journal did not physically close"
            );
    }
    return manifest;
}
NormalAckStatus normalAckStatus(Harness& h)
{
    std::optional<LobbyService::Result<NormalAckStatus>> reply;
    auto accepted = h.service->normalAckStatus(
        [&](auto value) { reply.emplace(std::move(value)); }
    );
    if (!accepted || !h.until([&] { return reply.has_value(); }) ||
        !*reply)
        throw std::runtime_error("NORMAL status failed");
    return **reply;
}

void businessError(const Execute& result, wire::ErrorCode code)
{
    ASSERT_TRUE(result);
    ASSERT_TRUE(result->message().has_error());
    EXPECT_EQ(
        result->message().error().code(),
        static_cast<unsigned>(code)
    );
    EXPECT_GT(result->committed_revision(), 0u);
}

/** @brief Uses public policy to archive a small real 20 Hz history.
 */
void configureArchive(Harness& h)
{
    h.config.archive.emplace();
    h.config.archive->store.directory = h.directory / "lobby" /
                                        "archives";
    h.config.archive->archiver.minRecords = 1;
    h.config.archive->archiver.pollInterval = 5ms;
    h.config.archive->archiver.maxDeferral = 20ms;
}

TEST(LobbyServiceTest, NormalAckObservationIsDisabledByDefault)
{
    std::uint64_t callbacks = 0;
    Harness h(false);
    h.config.authority.onAutoAck = [&](const auto&) { ++callbacks; };
    h.start();
    bool invoked = false;
    auto complete = [&](auto) { invoked = true; };
    const auto status = h.service->normalAckStatus(complete);
    const auto arm = h.service->armNormalAck({}, complete);
    const auto stop = h.service->stopNormalAck(complete);
    ASSERT_FALSE(status);
    ASSERT_FALSE(arm);
    ASSERT_FALSE(stop);
    EXPECT_EQ(status.error(), rpc::UNAVAILABLE);
    EXPECT_EQ(arm.error(), rpc::UNAVAILABLE);
    EXPECT_EQ(stop.error(), rpc::UNAVAILABLE);
    const auto alice = h.login("alice", 1, "normal-default-off-01");
    h.joinRoom(1, alice, 19);
    ASSERT_TRUE(h.until([&] { return callbacks > 0; }));
    EXPECT_FALSE(invoked);
    EXPECT_FALSE(h.service->finalNormalAckReport());
    EXPECT_FALSE(h.service->stats().stopping);
}
TEST(
    LobbyServiceTest,
    NormalAckControlHasOneOwnerSlotThroughCallbackReturn
)
{
    Harness h(false);
    h.config.normalAckObservation = true;
    h.start();
    std::optional<LobbyService::Result<NormalAckStatus>> first;
    bool reentrantAccepted = true;
    auto admitted = h.service->normalAckStatus(
        [&](auto reply)
        {
            first.emplace(std::move(reply));
            reentrantAccepted = h.service->normalAckStatus([](auto) {}
            ).has_value();
        }
    );
    ASSERT_TRUE(admitted);
    const auto overloaded = h.service->stopNormalAck([](auto) {});
    ASSERT_FALSE(overloaded);
    EXPECT_EQ(overloaded.error(), rpc::OVERLOADED);
    ASSERT_TRUE(h.until([&] { return first.has_value(); }));
    ASSERT_TRUE(*first);
    EXPECT_TRUE((**first).enabled);
    EXPECT_FALSE(reentrantAccepted);
    auto progress = normalAckStatus(h);
    EXPECT_FALSE(progress.begun);
    std::optional<LobbyService::Result<NormalAckStatus>> cancelled;
    auto pending = h.service->armNormalAck(
        {},
        [&](auto value) { cancelled.emplace(std::move(value)); }
    );
    ASSERT_TRUE(pending);
    (*pending)();
    ASSERT_TRUE(h.until([&] { return cancelled.has_value(); }));
    ASSERT_FALSE(*cancelled);
    EXPECT_EQ(cancelled->error(), rpc::CANCELLED);
    EXPECT_FALSE(normalAckStatus(h).begun);
    std::optional<LobbyService::Result<NormalAckStatus>> next;
    auto fresh = h.service->normalAckStatus(
        [&](auto value) { next.emplace(std::move(value)); }
    );
    ASSERT_TRUE(fresh);
    // Retaining/calling completed generations cannot cancel a later
    // command.
    (*admitted)();
    (*pending)();
    ASSERT_TRUE(h.until([&] { return next.has_value(); }));
    ASSERT_TRUE(*next);
}
TEST(
    LobbyServiceTest,
    NormalAckInvalidManifestDoesNotConsumeLifetimeAndStopIsLocal
)
{
    Harness h(false);
    h.config.normalAckObservation = true;
    h.start();
    std::optional<LobbyService::Result<NormalAckStatus>> arm;
    ASSERT_TRUE(h.service->armNormalAck(
        {},
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_FALSE(*arm);
    EXPECT_EQ(arm->error(), rpc::INVALID_ARGUMENT);
    EXPECT_FALSE(normalAckStatus(h).begun);
    std::optional<LobbyService::Result<NormalAckStatus>> stopped;
    ASSERT_TRUE(h.service->stopNormalAck(
        [&](auto value) { stopped.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return stopped.has_value(); }));
    ASSERT_TRUE(*stopped);
    EXPECT_TRUE((**stopped).stopRequested);
    EXPECT_FALSE(h.service->stats().stopping);
    EXPECT_TRUE(h.service->stats().ready);
    arm.reset();
    ASSERT_TRUE(h.service->armNormalAck(
        {},
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_FALSE(*arm);
    EXPECT_EQ(arm->error(), rpc::CONFLICT);
}
TEST(LobbyServiceTest, MatchStatusBatchesAStableFifoPrefixOnRealWal)
{
    std::array<std::optional<Execute>, 8> results;
    std::function<void()> cancelLast;
    Harness h(false);
    h.config.authority.autoTicks = false;
    h.start();
    const auto alice = h.login("alice", 1, "status-batch-alice-01");
    const auto bob = h.login("bob", 2, "status-batch-bob-0001");
    auto join = h.request(1, &alice);
    join.mutable_message()
        ->mutable_match_join_request()
        ->set_join_key(19);
    const auto joined = h.execute(std::move(join));
    ASSERT_TRUE(joined);
    ASSERT_TRUE(joined->message().has_match_join_response());
    const auto ticket = joined->message()
                            .match_join_response()
                            .state()
                            .ticket_id();
    ASSERT_NE(ticket, 0u);
    const auto oldRevision = joined->committed_revision();

    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    auto first = std::make_shared<std::optional<Heartbeat>>();
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(heartbeat),
        Harness::context(),
        [first](auto value) { first->emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    for (std::size_t i = 0; i < results.size(); ++i)
    {
        auto request = i == 1 || i == results.size() - 1
                           ? h.request(2, &bob)
                           : h.request(1, &alice);
        if (i == 5)
            request.mutable_message()->mutable_session_state_request(
            );
        else
            request.mutable_message()
                ->mutable_match_status_request()
                ->set_ticket_id(i == 2 ? 0 : ticket);
        auto submitted = h.service->execute(
            std::move(request),
            Harness::context(),
            [&, i](auto value)
            { results[i].emplace(std::move(value)); }
        );
        ASSERT_TRUE(submitted);
        if (i == results.size() - 1)
            cancelLast = std::move(*submitted);
    }
    ASSERT_TRUE(h.until(
        [&] {
            return h.service->stats().authority.pending >=
                   results.size() + 1;
        }
    ));
    EXPECT_EQ(h.service->stats().committedRevision, oldRevision);
    EXPECT_FALSE(first->has_value());
    for (const auto& result : results)
        EXPECT_FALSE(result.has_value());
    ASSERT_TRUE(cancelLast);
    cancelLast();
    const auto resumed = Clock::now();
    unblockLobbySync();
    ASSERT_TRUE(h.until(
        [&]
        {
            return first->has_value() &&
                   std::all_of(
                       results.begin(),
                       results.end(),
                       [](const auto& r) { return r.has_value(); }
                   );
        }
    ));
    ASSERT_TRUE(**first);
    for (std::size_t i = 0; i + 1 < results.size(); ++i)
        ASSERT_TRUE(*results[i]);
    ASSERT_FALSE(*results.back());
    EXPECT_EQ(results.back()->error(), rpc::CANCELLED);
    for (const auto i : {0u, 3u, 4u, 6u})
    {
        const auto& reply = (**results[i]).message();
        ASSERT_TRUE(reply.has_match_status_response());
        EXPECT_EQ(
            reply.match_status_response().state().ticket_id(),
            ticket
        );
    }
    EXPECT_EQ(
        (**results[1]).message().error().code(),
        wire::ERR_BUSINESS_FAILURE
    );
    EXPECT_EQ(
        (**results[2]).message().error().code(),
        wire::ERR_INVALID_REQUEST
    );
    EXPECT_TRUE((**results[5]).message().has_session_state_response()
    );
    const auto revision = [&](std::size_t i)
    { return (**results[i]).committed_revision(); };
    EXPECT_GT(revision(0), (***first).committed_revision());
    for (const auto i : {1u, 2u, 3u})
        EXPECT_EQ(revision(i), revision(0));
    EXPECT_GT(revision(4), revision(3));
    EXPECT_GT(revision(5), revision(4));
    EXPECT_GT(revision(6), revision(5));

    DurableRooms durable;
    const auto meta = durableMetadata(h, &durable);
    EXPECT_EQ(durable.core.queue.metrics.queued, 1u);
    ASSERT_TRUE(durable.core.queue.lastNow);
    EXPECT_GE(*durable.core.queue.lastNow, resumed);
    EXPECT_EQ(durable.core.queue.metrics.rejected, 1u);
    ASSERT_EQ(meta.transports_size(), 2);
    for (const auto& transport : meta.transports())
    {
        EXPECT_GE(
            transport.lease_deadline_nanos(),
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                (resumed + h.config.transportLease).time_since_epoch()
            )
                .count()
        );
    }
}

TEST(
    LobbyServiceTest,
    MatchJoinAndStatusShareOnlyFourAdjacentFifoControlsOnRealWal
)
{
    std::array<std::optional<Execute>, 7> results;
    std::array<std::uint64_t, 7> requestIds{};
    Harness h(false);
    h.config.authority.autoTicks = false;
    h.start();
    const auto alice = h.login("alice", 1, "match-control-alice-01");
    const auto bob = h.login("bob", 2, "match-control-bob-0001");
    auto join = h.request(1, &alice);
    join.mutable_message()
        ->mutable_match_join_request()
        ->set_join_key(19);
    const auto joined = h.execute(std::move(join));
    ASSERT_TRUE(joined);
    ASSERT_TRUE(joined->message().has_match_join_response());
    const auto aliceTicket = joined->message()
                                 .match_join_response()
                                 .state()
                                 .ticket_id();
    ASSERT_NE(aliceTicket, 0u);
    const auto oldRevision = joined->committed_revision();
    const auto playerCalls = h.dependencies.playerCalls;

    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    auto earlier = std::make_shared<std::optional<Heartbeat>>();
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(heartbeat),
        Harness::context(),
        [earlier](auto value) { earlier->emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));

    for (std::size_t i = 0; i < results.size(); ++i)
    {
        auto request = i == 1 ? h.request(2, &bob)
                              : h.request(1, &alice);
        requestIds[i] = request.message().request_id();
        if (i == 1)
            request.mutable_message()
                ->mutable_match_join_request()
                ->set_join_key(29);
        else if (i == 5)
            request.mutable_message()->mutable_session_state_request(
            );
        else
            request.mutable_message()
                ->mutable_match_status_request()
                ->set_ticket_id(aliceTicket);
        ASSERT_TRUE(h.service->execute(
            std::move(request),
            Harness::context(),
            [&, i](auto value)
            { results[i].emplace(std::move(value)); }
        ));
        // Join performs a real asynchronous Storage lookup before its
        // final Authority mutation. Establish the actual FIFO order.
        ASSERT_TRUE(h.until(
            [&]
            { return h.service->stats().authority.pending == i + 2; }
        )) << i;
    }
    EXPECT_EQ(h.dependencies.playerCalls, playerCalls + 1);
    EXPECT_EQ(h.service->stats().committedRevision, oldRevision);
    EXPECT_FALSE(earlier->has_value());
    for (const auto& result : results)
        EXPECT_FALSE(result.has_value());

    const auto resumed = Clock::now();
    unblockLobbySync();
    ASSERT_TRUE(h.until(
        [&]
        {
            return earlier->has_value() &&
                   std::all_of(
                       results.begin(),
                       results.end(),
                       [](const auto& result)
                       { return result.has_value(); }
                   );
        }
    ));
    ASSERT_TRUE(**earlier);
    for (std::size_t i = 0; i < results.size(); ++i)
    {
        ASSERT_TRUE(*results[i]) << i;
        EXPECT_EQ(
            (**results[i]).message().request_id(),
            requestIds[i]
        );
    }
    const auto revision = [&](std::size_t i)
    { return (**results[i]).committed_revision(); };
    EXPECT_GT(revision(0), (***earlier).committed_revision());
    for (const auto i : {1u, 2u, 3u})
        EXPECT_EQ(revision(i), revision(0));
    EXPECT_GT(revision(4), revision(3));
    EXPECT_GT(revision(5), revision(4));
    EXPECT_GT(revision(6), revision(5));

    const auto& bobReply = (**results[1]);
    ASSERT_TRUE(bobReply.message().has_match_join_response());
    const auto&
        bobState = bobReply.message().match_join_response().state();
    EXPECT_EQ(bobState.player_id(), bob.session().player_id());
    EXPECT_EQ(bobState.join_key(), 29u);
    EXPECT_EQ(bobState.mmr(), 1105u);
    EXPECT_GT(bobState.ticket_id(), aliceTicket);
    EXPECT_EQ(
        bobReply.session().session_id(),
        bob.session().session_id()
    );
    for (const auto i : {0u, 2u, 3u, 4u, 6u})
    {
        const auto& result = (**results[i]);
        ASSERT_TRUE(result.message().has_match_status_response());
        EXPECT_EQ(
            result.message()
                .match_status_response()
                .state()
                .ticket_id(),
            aliceTicket
        );
        EXPECT_EQ(
            result.message()
                .match_status_response()
                .state()
                .player_id(),
            alice.session().player_id()
        );
        EXPECT_EQ(
            result.session().session_id(),
            alice.session().session_id()
        );
    }
    EXPECT_TRUE((**results[5]).message().has_session_state_response()
    );

    DurableRooms durable;
    const auto meta = durableMetadata(h, &durable);
    ASSERT_EQ(durable.core.queue.entries.size(), 2u);
    EXPECT_EQ(durable.core.queue.metrics.joined, 2u);
    EXPECT_EQ(durable.core.queue.metrics.queued, 2u);
    EXPECT_EQ(durable.core.queue.metrics.rejected, 0u);
    ASSERT_TRUE(durable.core.queue.lastNow);
    EXPECT_GE(*durable.core.queue.lastNow, resumed);
    for (const auto& entry : durable.core.queue.entries)
    {
        const bool isAlice = entry.playerId.value() ==
                             alice.session().player_id();
        ASSERT_TRUE(
            isAlice ||
            entry.playerId.value() == bob.session().player_id()
        );
        EXPECT_EQ(
            entry.ticketId.value(),
            isAlice ? aliceTicket : bobState.ticket_id()
        );
        EXPECT_EQ(
            entry.sessionId.value(),
            isAlice ? alice.session().session_id()
                    : bob.session().session_id()
        );
        EXPECT_EQ(entry.joinKey, isAlice ? 19u : 29u);
        EXPECT_EQ(entry.mmr, isAlice ? 1100u : 1105u);
        EXPECT_TRUE(entry.active);
    }
    EXPECT_EQ(meta.transports_size(), 2);
}

TEST(
    LobbyServiceTest,
    NormalAckExactCohortRetainsRealAckTailsUntilPhysicalWalDrain
)
{
    std::uint64_t callbacks = 0;
    bool observe = false;
    std::uint64_t witnessErrors = 0;
    NormalAckManifest manifest;
    std::array<
        std::optional<LobbyAuthority::AutoAckObservation>,
        NormalAckManifest::roomCount>
        observed;
    Harness h(false, Harness::RoomOwners::Dedicated);
    h.config.normalAckObservation = true;
    h.config.authority.onAutoAck = [&](const auto& event)
    {
        ++callbacks;
        if (!observe || event.room == manifest.hot)
            return;
        const auto found = std::lower_bound(
            manifest.normal.begin(),
            manifest.normal.end(),
            event.room
        );
        if (found == manifest.normal.end() || *found != event.room)
        {
            witnessErrors |= 1;
            return;
        }
        auto& prior = observed[found - manifest.normal.begin()];
        if (prior)
        {
            if (prior->firstDue != event.firstDue)
                witnessErrors |= 2;
            if (event.ordinal <= prior->ordinal)
                witnessErrors |= 4;
        }
        prior = event;
    };
    manifest = seedNormalAckRooms(h);
    h.start();
    std::optional<LobbyService::Result<NormalAckStatus>> arm;
    auto wrong = manifest;
    ++wrong.normal.back().incarnation;
    ASSERT_TRUE(h.service->armNormalAck(
        wrong,
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_FALSE(*arm);
    EXPECT_EQ(arm->error(), rpc::INVALID_ARGUMENT);
    wrong = manifest;
    wrong.normal.back() = wrong.normal.front();
    arm.reset();
    ASSERT_TRUE(h.service->armNormalAck(
        wrong,
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_FALSE(*arm);
    EXPECT_EQ(arm->error(), rpc::INVALID_ARGUMENT);
    arm.reset();
    ASSERT_TRUE(h.service->armNormalAck(
        manifest,
        [&](auto value)
        {
            observe = value.has_value();
            arm.emplace(std::move(value));
        }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_TRUE(*arm
    ) << "rpc_status="
      << (arm->has_value() ? "OK" : rpc::Status_Name(arm->error()))
      << " service_ready=" << h.service->stats().ready
      << " service_failed=" << h.service->stats().failed
      << " authority_ready=" << h.service->stats().authority.ready
      << " authority_failed=" << h.service->stats().authority.failed
      << " revision=" << h.service->stats().committedRevision;
    const auto frozen = **arm;
    EXPECT_EQ(frozen.start - frozen.warmStart, 10s);
    EXPECT_EQ(frozen.end - frozen.start, 60s);
    EXPECT_EQ(frozen.tailDeadline - frozen.end, 30s);
    // This Debug seam test closes early after genuine NORMAL ACKs.
    // Full warm-all and latency gates belong to the Release workload.
    ASSERT_TRUE(
        h.until([&] { return normalAckStatus(h).warmRooms > 0; }, 8s)
    );
    const auto warmed = normalAckStatus(h);
    EXPECT_GT(warmed.warmRooms, 0u);
    EXPECT_LE(warmed.warmRooms, NormalAckManifest::roomCount);
    EXPECT_EQ(warmed.expectedCount, 1'200'000u);
    EXPECT_EQ(warmed.warmStart, frozen.warmStart);
    arm.reset();
    ASSERT_TRUE(h.service->armNormalAck(
        manifest,
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_FALSE(*arm);
    EXPECT_EQ(arm->error(), rpc::CONFLICT);
    std::optional<LobbyService::Result<NormalAckStatus>> stopped;
    ASSERT_TRUE(h.service->stopNormalAck(
        [&](auto value) { stopped.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return stopped.has_value(); }));
    ASSERT_TRUE(*stopped);
    EXPECT_TRUE((**stopped).stopRequested);
    EXPECT_FALSE(h.service->stats().stopping);
    const auto beforeTail = callbacks;
    ASSERT_TRUE(h.until([&] { return callbacks > beforeTail; }));
    struct Release
    {
        ~Release()
        {
            holdLobbySync = false;
            unblockLobbySync();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto heldCallbacks = callbacks;
    h.service->stop();
    h.pump(50ms);
    EXPECT_EQ(callbacks, heldCallbacks);
    EXPECT_FALSE(h.service->stats().authority.journal.closed);
    EXPECT_FALSE(h.service->stats().stopped);
    EXPECT_FALSE(h.service->finalNormalAckReport());
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto closed = h.service->stats();
    EXPECT_EQ(witnessErrors, 0u);
    ASSERT_TRUE(closed.authority.journal.closed);
    EXPECT_TRUE(closed.authority.journal.writerStopped);
    EXPECT_EQ(closed.authority.journal.pending, 0u);
    EXPECT_EQ(closed.authority.roomPending, 0u);
    const auto report = h.service->finalNormalAckReport();
    ASSERT_TRUE(report);
    EXPECT_TRUE(report->durableDrained);
    EXPECT_TRUE(report->status.finalized);
    EXPECT_EQ(report->status.start, frozen.start);
    EXPECT_EQ(report->status.end, frozen.end);
    EXPECT_LT(report->status.seen, report->status.expectedCount);
    EXPECT_EQ(
        report->status.missing,
        report->status.expectedCount - report->status.seen
    );
    EXPECT_FALSE(report->status.cohortComplete);
    EXPECT_FALSE(report->status.p99UpperNanos);
    EXPECT_EQ(report->histogram.sampleCount, report->status.seen);
    EXPECT_EQ(report->hot, manifest.hot);
    EXPECT_EQ(report->rows.front().identity, manifest.normal.front());
    std::size_t actualWarm = 0;
    for (std::size_t index = 0; index != observed.size(); ++index)
    {
        const auto& row = report->rows[index];
        EXPECT_EQ(row.identity, manifest.normal[index]);
        EXPECT_EQ(row.warm, observed[index].has_value());
        if (observed[index])
        {
            ++actualWarm;
            EXPECT_EQ(row.firstDue, observed[index]->firstDue);
            EXPECT_EQ(row.lastOrdinal, observed[index]->ordinal);
        }
        else
            EXPECT_EQ(row.lastOrdinal, 0u);
    }
    EXPECT_GT(actualWarm, 0u);
    EXPECT_EQ(report->status.warmRooms, actualWarm);
    const auto ordinal = report->rows.front().lastOrdinal;
    const auto finalCallbacks = callbacks;
    h.service.reset();
    h.pump(50ms);
    EXPECT_EQ(callbacks, finalCallbacks);
    EXPECT_EQ(report->rows.front().lastOrdinal, ordinal);
    EXPECT_EQ(report->status.expectedCount, 1'200'000u);
}

TEST(
    LobbyServiceTest,
    NormalAckFailedPhysicalWalCannotPublishAnAckOrFastReport
)
{
    std::uint64_t callbacks = 0;
    Harness h(false, Harness::RoomOwners::Dedicated);
    h.config.normalAckObservation = true;
    h.config.authority.onAutoAck = [&](const auto&) { ++callbacks; };
    const auto manifest = seedNormalAckRooms(h);
    h.start();
    std::optional<LobbyService::Result<NormalAckStatus>> arm;
    ASSERT_TRUE(h.service->armNormalAck(
        manifest,
        [&](auto value) { arm.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until([&] { return arm.has_value(); }));
    ASSERT_TRUE(*arm);
    struct Release
    {
        ~Release()
        {
            holdLobbySync = false;
            failLobbySync = false;
            unblockLobbySync();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto heldCallbacks = callbacks;
    const auto held = normalAckStatus(h);
    h.pump(50ms);
    EXPECT_EQ(callbacks, heldCallbacks);
    EXPECT_EQ(normalAckStatus(h).warmRooms, held.warmRooms);
    EXPECT_FALSE(h.service->finalNormalAckReport());
    failLobbySync = true;
    unblockLobbySync();
    ASSERT_TRUE(
        h.until([&] { return h.service->stats().authority.failed; })
    );
    EXPECT_EQ(callbacks, heldCallbacks);
    EXPECT_GT(h.service->stats().authority.journal.ioFailures, 0u);
    EXPECT_FALSE(h.service->finalNormalAckReport());
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto report = h.service->finalNormalAckReport();
    ASSERT_TRUE(report);
    EXPECT_TRUE(report->durableDrained);
    EXPECT_TRUE(report->status.finalized);
    EXPECT_EQ(report->status.seen, 0u);
    EXPECT_EQ(report->status.missing, 1'200'000u);
    EXPECT_FALSE(report->status.p99UpperNanos);
    EXPECT_EQ(report->histogram.sampleCount, 0u);
}

TEST(
    LobbyServiceTest, SharedArchivePublishesRealRoomHistoryAndReopens
)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    const auto alice = h.login("alice", 1, "archive-login-0000001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.service->stats();
            return stats.archiver.publishedGroups > 0 &&
                   stats.archive.files > 0;
        }
    ));
    const auto archived = h.service->stats();
    EXPECT_TRUE(archived.archiveEnabled);
    EXPECT_GT(archived.archive.fileBytes, 0);
    EXPECT_FALSE(archived.archiver.failed);
    const auto snapshot = [&]
    {
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        return h.execute(std::move(query));
    };
    const auto status = snapshot();
    ASSERT_TRUE(status);
    ASSERT_TRUE(status->message().has_room_snapshot_response());
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto closed = h.service->stats();
    EXPECT_EQ(closed.active, 0);
    EXPECT_EQ(closed.archiver.pending, 0);
    EXPECT_EQ(closed.archiver.pendingBytes, 0);
    EXPECT_EQ(closed.archive.pending, 0);
    EXPECT_EQ(closed.archive.pendingBytes, 0);
    EXPECT_TRUE(closed.archive.closed);
    EXPECT_TRUE(closed.authority.journal.closed);
    h.service.reset();
    h.start();
    const auto recovered = h.service->stats();
    EXPECT_FALSE(recovered.failed);
    EXPECT_GE(recovered.roomTicks, archived.roomTicks);
    EXPECT_GE(recovered.archive.files, archived.archive.files);
    const auto current = snapshot();
    ASSERT_TRUE(current);
    ASSERT_TRUE(current->message().has_room_snapshot_response());
    EXPECT_EQ(
        current->message().room_snapshot_response().state().room_id(),
        status->message().room_snapshot_response().state().room_id()
    );
}

TEST(
    LobbyServiceTest,
    StopKeepsAuthorityAliveUntilArchiveManifestSyncCompletes
)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    struct Release
    {
        ~Release()
        {
            holdLobbySync = false;
            unblockLobbySync();
            std::lock_guard lock(lobbySyncMutex);
            lobbySyncMarker.clear();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        // This first archive namespace key is absent from all earlier
        // WAL frames. Only its actual publication fdatasync can hold.
        lobbySyncMarker = "room-directory/archive/";
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    const auto alice = h.login("alice", 1, "archive-held-00000001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto held = h.service->stats();
    ASSERT_GT(held.archive.files, 0);
    ASSERT_GT(held.archiver.pending, 0);
    ASSERT_GT(held.authority.journal.pending, 0);
    EXPECT_EQ(held.archiver.publishedGroups, 0);
    h.service->stop();
    h.pump(50ms);
    const auto stopping = h.service->stats();
    EXPECT_TRUE(stopping.stopping);
    EXPECT_FALSE(stopping.stopped);
    // Authority.stop() synchronously clears ready under its stats
    // mutex.
    EXPECT_TRUE(stopping.authority.ready);
    EXPECT_FALSE(stopping.authority.journal.closed);
    EXPECT_FALSE(stopping.archive.closed);
    EXPECT_GT(stopping.archiver.pending, 0);
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto drained = h.service->stats();
    EXPECT_EQ(drained.active, 0);
    EXPECT_TRUE(drained.archiver.stopped);
    EXPECT_EQ(drained.archiver.pending, 0);
    EXPECT_EQ(drained.archive.pending, 0);
    EXPECT_TRUE(drained.authority.stopped);
    EXPECT_TRUE(drained.authority.journal.closed);
    EXPECT_TRUE(drained.archive.closed);
}

TEST(
    LobbyServiceTest,
    MissingPublishedArchiveFailsClosedOnServiceRecovery
)
{
    Harness h(false);
    configureArchive(h);
    h.start();
    const auto alice = h.login("alice", 1, "archive-missing-00001");
    h.joinRoom(1, alice, 7);
    ASSERT_TRUE(h.until(
        [&]
        { return h.service->stats().archiver.publishedGroups > 0; }
    ));
    h.stop();
    std::size_t removed = 0;
    for (const auto& file : std::filesystem::directory_iterator(
             h.config.archive->store.directory
         ))
        if (file.path().extension() == ".pack")
        {
            ASSERT_TRUE(std::filesystem::remove(file.path()));
            ++removed;
        }
    ASSERT_GT(removed, 0);
    h.service = std::make_unique<LobbyService>(
        h.io.get_executor(),
        h.config
    );
    ASSERT_TRUE(h.until([&] { return h.service->stats().failed; }));
    EXPECT_FALSE(h.service->stats().ready);
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    EXPECT_TRUE(h.service->stats().archive.closed);
    EXPECT_TRUE(h.service->stats().authority.journal.closed);
}

TEST(
    LobbyServiceTest, InvalidArchivePolicyFailsClosedOnOwnerAndDrains
)
{
    Harness h(false);
    configureArchive(h);
    h.config.archive->archiver.minRecords = 0;
    // File-store construction succeeds; the deferred controller
    // policy is rejected asynchronously under the Service State
    // keep-alive.
    ASSERT_NO_THROW(
        h.service = std::make_unique<LobbyService>(
            h.io.get_executor(),
            h.config
        )
    );
    EXPECT_FALSE(h.service->stats().ready);
    ASSERT_TRUE(h.until([&] { return h.service->stats().failed; }));
    EXPECT_FALSE(h.service->stats().ready);
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    EXPECT_EQ(h.service->stats().active, 0);
    EXPECT_TRUE(h.service->stats().archive.closed);
    EXPECT_TRUE(h.service->stats().authority.journal.closed);
}

TEST(
    LobbyServiceTest,
    StopBeforeArchiveConstructionDrainsWithoutBorrowing
)
{
    Harness h(false);
    configureArchive(h);
    h.service = std::make_unique<LobbyService>(
        h.io.get_executor(),
        h.config
    );
    // No owner callback has run since construction queued start().
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto stopped = h.service->stats();
    EXPECT_FALSE(stopped.ready);
    EXPECT_FALSE(stopped.failed);
    EXPECT_TRUE(stopped.archiver.stopped);
    EXPECT_EQ(stopped.archiver.pending, 0);
    EXPECT_EQ(stopped.archiver.writtenPacks, 0);
    EXPECT_EQ(stopped.active, 0);
    EXPECT_TRUE(stopped.authority.journal.closed);
    EXPECT_TRUE(stopped.archive.closed);
}

TEST(LobbyServiceTest, ServiceRejectsAnExternallyInjectedArchiveStore)
{
    Harness h(false);
    ReplayArchiveStore::Config external;
    external.directory = h.directory / "external-archives";
    auto store = std::make_shared<ReplayArchiveStore>(
        h.io.get_executor(),
        external
    );
    h.config.authority.archiveStore = store;
    EXPECT_THROW(
        (void)LobbyService(h.io.get_executor(), h.config),
        std::invalid_argument
    );
    h.config.authority.archiveStore.reset();
    store->stop();
    ASSERT_TRUE(h.until([&] { return store->stats().closed; }));
}

TEST(
    LobbyServiceTest,
    ConcurrentLoginsReserveDifferentEpochsAndCommitExactSessionProjection
)
{
    Harness h;
    std::optional<Execute> alice, bob;
    auto a = h.service->execute(
        h.loginRequest("alice", 1, "alice-concurrent-0001"),
        Harness::context(),
        [&](auto r) { alice.emplace(std::move(r)); }
    );
    auto b = h.service->execute(
        h.loginRequest("bob", 2, "bob-concurrent-000001"),
        Harness::context(),
        [&](auto r) { bob.emplace(std::move(r)); }
    );
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(h.until([&] { return alice && bob; }));
    ASSERT_TRUE(*alice);
    ASSERT_TRUE(*bob);
    ASSERT_TRUE((*alice)->message().has_login_response());
    ASSERT_TRUE((*bob)->message().has_login_response());
    EXPECT_NE((*alice)->session().epoch(), (*bob)->session().epoch());
    EXPECT_NE(
        (*alice)->session().session_id(),
        (*bob)->session().session_id()
    );
    for (const auto* reply : {&**alice, &**bob})
    {
        EXPECT_GT(reply->committed_revision(), 0u);
        EXPECT_EQ(
            reply->session().player_id(),
            reply->message().login_response().player_id()
        );
        EXPECT_EQ(
            reply->session().epoch(),
            reply->message().login_response().session_epoch()
        );
        EXPECT_EQ(
            reply->session().session_id(),
            reply->message().login_response().session_id()
        );
        EXPECT_GT(reply->session().expires_at_unix(), civilNow());
    }
    EXPECT_EQ(h.dependencies.authCalls, 2u);
    EXPECT_EQ(h.dependencies.playerCalls, 2u);
    EXPECT_FALSE(h.service->stats().failed);
}

TEST(
    LobbyServiceTest,
    ManualRoutesAndInputAcknowledgementsUseTheRealRoomTick
)
{
    Harness h;
    auto alice = h.login("alice", 1, "manual-alice-00000001");
    h.joinRoom(1, alice, 7);
    auto state = h.state(1, alice);
    ASSERT_TRUE(state);
    ASSERT_TRUE(state->message().has_session_state_response());
    EXPECT_EQ(
        state->message().session_state_response().room_id(),
        7u
    );
    auto snapshotRequest = h.request(1, &alice);
    snapshotRequest.mutable_message()->mutable_room_snapshot_request(
    );
    auto snapshot = h.execute(snapshotRequest);
    ASSERT_TRUE(snapshot);
    ASSERT_TRUE(snapshot->message().has_room_snapshot_response());
    const auto
        first = snapshot->message().room_snapshot_response().state();
    ASSERT_EQ(first.players_size(), 1);
    EXPECT_GT(first.tick(), 0u);
    EXPECT_FALSE(
        snapshot->message().room_snapshot_response().has_update()
    );

    auto syncRequest = h.request(1, &alice);
    syncRequest.mutable_message()
        ->mutable_room_snapshot_request()
        ->mutable_sync();
    const auto synced = h.execute(syncRequest);
    ASSERT_TRUE(synced);
    const auto& response = synced->message().room_snapshot_response();
    ASSERT_TRUE(response.has_update());
    EXPECT_FALSE(response.has_state());
    ASSERT_TRUE(response.update().has_full());
    EXPECT_EQ(response.update().target().room_id(), first.room_id());
    EXPECT_EQ(
        response.update().target().incarnation(),
        first.incarnation()
    );
    EXPECT_EQ(
        response.update().target().snapshot_id(),
        response.update().full().tick()
    );
    EXPECT_EQ(
        response.update().target().checksum(),
        response.update().full().checksum()
    );

    auto input = h.request(1, &alice);
    auto* control = input.mutable_message()
                        ->mutable_room_input_request();
    control->set_actor_incarnation(first.incarnation());
    control->set_membership_epoch(first.players(0).member_epoch());
    control->set_seq(1);
    control->set_dx(1);
    control->set_dy(0);
    const auto requestId = input.message().request_id();
    auto applied = h.execute(input);
    ASSERT_TRUE(applied);
    ASSERT_TRUE(applied->message().has_room_input_response());
    EXPECT_EQ(applied->message().request_id(), requestId);
    EXPECT_EQ(
        applied->message().msg_id(),
        wire::MSG_ROOM_INPUT_RESPONSE
    );
    EXPECT_EQ(
        applied->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_GT(
        applied->message().room_input_response().state().tick(),
        first.tick()
    );
    EXPECT_EQ(
        applied->message()
            .room_input_response()
            .state()
            .players(0)
            .last_seq(),
        1u
    );
    input.mutable_message()->set_request_id(++h.requestId);
    auto duplicate = h.execute(input);
    ASSERT_TRUE(duplicate);
    ASSERT_TRUE(duplicate->message().has_room_input_response());
    EXPECT_EQ(
        duplicate->message().room_input_response().result(),
        wire::ROOM_INPUT_DUPLICATE
    );
    input.mutable_message()
        ->mutable_room_input_request()
        ->set_actor_incarnation(first.incarnation() + 1);
    input.mutable_message()->set_request_id(++h.requestId);
    businessError(h.execute(input), wire::ERR_BUSINESS_FAILURE);
    auto ping = h.request(1, &alice);
    ping.mutable_message()->mutable_ping()->set_nonce(99);
    auto pong = h.execute(std::move(ping));
    ASSERT_TRUE(pong);
    EXPECT_EQ(pong->message().pong().nonce(), 99u);
    auto leave = h.request(1, &alice);
    leave.mutable_message()->mutable_room_leave_request();
    auto left = h.execute(std::move(leave));
    ASSERT_TRUE(left);
    ASSERT_TRUE(left->message().has_room_leave_response());
    EXPECT_EQ(
        left->message().room_leave_response().state().room_id(),
        0u
    );
}

TEST(
    LobbyServiceTest,
    CommittedSnapshotReadsPreserveInputAckWithoutNewJournalWork
)
{
    Harness h;
    const auto alice = h.login("alice", 1, "read-snapshot-alice-01");
    h.joinRoom(1, alice, 73);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    std::optional<wire::RoomSnapshot> initial;
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto value = h.execute(query);
            if (value &&
                value->message().has_room_snapshot_response())
                initial = value->message()
                              .room_snapshot_response()
                              .state();
            return initial && initial->players_size() == 1;
        }
    ));
    auto input = h.request(1, &alice);
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(initial->incarnation());
    command->set_membership_epoch(initial->players(0).member_epoch());
    command->set_seq(1);
    command->set_dx(1);
    const auto applied = h.execute(input);
    ASSERT_TRUE(applied);
    ASSERT_TRUE(applied->message().has_room_input_response());
    ASSERT_EQ(
        applied->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    const auto acknowledged = applied->message()
                                  .room_input_response()
                                  .state();
    const auto afterAck = h.execute(query);
    ASSERT_TRUE(afterAck);
    ASSERT_TRUE(afterAck->message().has_room_snapshot_response());
    const auto& visible = afterAck->message()
                              .room_snapshot_response()
                              .state();
    ASSERT_EQ(visible.players_size(), 1);
    EXPECT_EQ(visible.players(0).last_seq(), 1u);
    EXPECT_GE(visible.tick(), acknowledged.tick());
    if (visible.tick() == acknowledged.tick())
    {
        EXPECT_EQ(visible.checksum(), acknowledged.checksum());
    }
    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
    const auto stable = h.execute(query);
    ASSERT_TRUE(stable);
    ASSERT_TRUE(stable->message().has_room_snapshot_response());
    const auto
        expected = stable->message().room_snapshot_response().state();
    arena::lobby::MigrationStatusRequest status;
    status.set_version(1);
    status.set_room_id(expected.room_id());
    status.set_incarnation(expected.incarnation());
    const auto canonical = h.service->migrationStatus(status);
    ASSERT_TRUE(canonical);
    EXPECT_EQ(expected.tick(), canonical->physical_tick());
    EXPECT_EQ(expected.checksum(), canonical->checksum());
    EXPECT_EQ(expected.players(0).last_seq(), 1u);
    const auto before = h.service->stats();
    for (unsigned index = 0; index != 24; ++index)
    {
        query.mutable_message()->set_request_id(++h.requestId);
        const auto read = h.execute(query);
        ASSERT_TRUE(read);
        ASSERT_TRUE(read->message().has_room_snapshot_response());
        EXPECT_EQ(
            read->message().request_id(),
            query.message().request_id()
        );
        EXPECT_EQ(
            read->message()
                .room_snapshot_response()
                .state()
                .SerializeAsString(),
            expected.SerializeAsString()
        );
        EXPECT_EQ(
            read->committed_revision(),
            before.committedRevision
        );
    }
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    EXPECT_EQ(h.service->stats().roomTicks, before.roomTicks);
}

TEST(
    LobbyServiceTest,
    CommittedTerminalQueriesRetainExactLogicalCohortWithoutWrites
)
{
    Harness h;
    const auto match = h.match();
    h.ready(match);
    std::optional<wire::RoomStatus> finished;
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto read = h.roomStatus(1, match.alice);
            if (read && read->message().has_room_status_response())
                finished = read->message()
                               .room_status_response()
                               .state();
            return finished &&
                   finished->phase() == wire::ROOM_PHASE_FINISHED;
        }
    ));
    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
    auto query = h.request(1, &match.alice);
    query.mutable_message()
        ->mutable_settlement_request()
        ->set_match_id(match.id);
    const auto before = h.service->stats();
    for (unsigned index = 0; index != 12; ++index)
    {
        const auto status = h.roomStatus(1, match.alice);
        ASSERT_TRUE(status);
        ASSERT_TRUE(status->message().has_room_status_response());
        EXPECT_EQ(
            status->message()
                .room_status_response()
                .state()
                .SerializeAsString(),
            finished->SerializeAsString()
        );
        EXPECT_EQ(
            status->committed_revision(),
            before.committedRevision
        );
        query.mutable_message()->set_request_id(++h.requestId);
        const auto result = h.execute(query);
        ASSERT_TRUE(result);
        ASSERT_TRUE(result->message().has_settlement_response());
        EXPECT_EQ(
            result->message()
                .settlement_response()
                .state()
                .SerializeAsString(),
            finished->settlement().SerializeAsString()
        );
        EXPECT_EQ(
            result->committed_revision(),
            before.committedRevision
        );
    }
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    EXPECT_EQ(h.service->stats().roomTicks, before.roomTicks);
    const auto fresh = h.login(
        "alice",
        3,
        "read-new-logical-session-01"
    );
    ASSERT_NE(
        fresh.session().session_id(),
        match.alice.session().session_id()
    );
    businessError(
        h.roomStatus(1, match.alice),
        wire::ERR_UNAUTHENTICATED
    );
    businessError(h.roomStatus(3, fresh), wire::ERR_BUSINESS_FAILURE);
    auto outsider = h.request(3, &fresh);
    outsider.mutable_message()
        ->mutable_settlement_request()
        ->set_match_id(match.id);
    businessError(h.execute(outsider), wire::ERR_BUSINESS_FAILURE);
}

TEST(LobbyServiceTest, CommittedReadsCannotRenewExpiredTransportOrJwt)
{
    {
        auto now = Clock::now();
        Harness h(false);
        h.config.authority.now = [&] { return now; };
        h.config.transportLease = 150ms;
        h.start();
        const auto alice = h.login(
            "alice",
            1,
            "read-lease-alice-00001"
        );
        h.joinRoom(1, alice, 74);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto seeded = h.execute(query);
        ASSERT_TRUE(seeded);
        ASSERT_TRUE(seeded->message().has_room_snapshot_response());
        ASSERT_EQ(
            seeded->message()
                .room_snapshot_response()
                .state()
                .players_size(),
            1
        );
        h.config.authority.autoTicks = false;
        h.restart();
        h.pump(150ms);
        const auto before = h.service->stats().committedRevision;
        now += 100ms;
        const auto read = h.execute(query);
        ASSERT_TRUE(read);
        ASSERT_TRUE(read->message().has_room_snapshot_response());
        EXPECT_EQ(read->committed_revision(), before);
        now += 51ms;
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        EXPECT_EQ(h.service->stats().committedRevision, before);
        EXPECT_EQ(h.dependencies.authCalls, 1u);
    }
    {
        auto wall = civilNow();
        Harness h(false);
        h.config.authority.wallNow = [&] { return wall; };
        h.config.authority.autoTicks = false;
        h.start();
        const auto alice = h.login(
            "alice",
            1,
            "read-expiry-alice-0001"
        );
        h.joinRoom(1, alice, 75);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto before = h.service->stats().committedRevision;
        wall = alice.session().expires_at_unix();
        businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
        EXPECT_EQ(h.service->stats().committedRevision, before);
        EXPECT_EQ(h.dependencies.authCalls, 1u);
    }
}

TEST(
    LobbyServiceTest,
    FirstRosterQueryWakesOnDurablePublicationBeforeServicePoll
)
{
    Harness h(false);
    h.config.pollInterval = 1000ms;
    h.start();
    const auto alice = h.login("alice", 1, "first-roster-query-01");
    const auto bob = h.login("bob", 2, "first-roster-query-02");
    auto reads = std::make_shared<
        std::array<std::optional<Execute>, 2>>();
    struct ReleaseProjection
    {
        ~ReleaseProjection()
        {
            unblockLobbySync();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        projectionSyncAfter = h.service->stats()
                                  .authority.journal.fileBytes;
        projectionSyncHeld = false;
        releaseLobbySync = false;
        holdProjectionSync = true;
    }
    for (const auto* session : {&alice, &bob})
    {
        auto join = h.request(session == &alice ? 1 : 2, session);
        join.mutable_message()
            ->mutable_match_join_request()
            ->set_join_key(9);
        const auto joined = h.execute(std::move(join));
        ASSERT_TRUE(joined);
        ASSERT_TRUE(joined->message().has_match_join_response());
    }
    ASSERT_TRUE(h.until([] { return projectionSyncHeld.load(); }));
    const auto before = h.service->stats();
    for (std::size_t index = 0; index != reads->size(); ++index)
    {
        auto query = h.request(1, &alice);
        if (index)
            query.mutable_message()->mutable_room_status_request();
        else
            query.mutable_message()->mutable_room_snapshot_request();
        const auto read = h.service->execute(
            std::move(query),
            Harness::context(),
            [reads, index](auto result)
            { (*reads)[index].emplace(std::move(result)); }
        );
        ASSERT_TRUE(read);
    }
    h.pump(20ms);
    EXPECT_FALSE((*reads)[0].has_value());
    EXPECT_FALSE((*reads)[1].has_value());
    EXPECT_EQ(
        h.service->stats().roomQueriesOnPublication,
        before.roomQueriesOnPublication
    );
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    unblockLobbySync();
    // The configured fallback is one second. Counter provenance
    // separately proves both reads were selected by publication.
    ASSERT_TRUE(h.until(
        [&] {
            return (*reads)[0].has_value() && (*reads)[1].has_value();
        },
        500ms
    ));
    ASSERT_TRUE((*reads)[0].value());
    ASSERT_TRUE((*reads)[1].value());
    const auto& snapshot = (*reads)[0].value()->message();
    const auto& status = (*reads)[1].value()->message();
    ASSERT_TRUE(snapshot.has_room_snapshot_response());
    ASSERT_TRUE(status.has_room_status_response());
    EXPECT_EQ(
        snapshot.room_snapshot_response().state().players_size(),
        2
    );
    EXPECT_EQ(
        status.room_status_response().state().snapshot().players_size(
        ),
        2
    );
    EXPECT_EQ(
        h.service->stats().roomQueriesOnPublication,
        before.roomQueriesOnPublication + 2
    );
    EXPECT_GT(
        (*reads)[0].value()->committed_revision(),
        before.committedRevision
    );
    EXPECT_GT(
        (*reads)[1].value()->committed_revision(),
        before.committedRevision
    );
}

TEST(
    LobbyServiceTest,
    MatchStatusCompletesOnExactDurableCreateWithoutSecondMutation
)
{
    std::optional<Execute> result;
    Harness h(false);
    CreateReplyGate a(h.io, h.workers[0]->port());
    CreateReplyGate b(h.io, h.workers[1]->port());
    struct ReleaseAndStopBeforeGates
    {
        Harness& harness;
        CreateReplyGate& a;
        CreateReplyGate& b;
        ~ReleaseAndStopBeforeGates()
        {
            unblockLobbySync();
            a.release();
            b.release();
            harness.stop();
        }
    } cleanup{h, a, b};
    h.config.rooms.nodes[0].endpoint.port(a.port());
    h.config.rooms.nodes[1].endpoint.port(b.port());
    h.config.pollInterval = 1000ms;
    h.config.authority.observeTimings = true;
    h.start();
    const auto alice = h.login("alice", 1, "release-status-alice-01");
    const auto bob = h.login("bob", 2, "release-status-bob-0001");
    std::array<wire::MatchTicket, 2> admitted;
    for (std::size_t i = 0; i < admitted.size(); ++i)
    {
        const auto& session = i ? bob : alice;
        auto join = h.request(i + 1, &session);
        join.mutable_message()
            ->mutable_match_join_request()
            ->set_join_key(29);
        const auto joined = h.execute(std::move(join));
        ASSERT_TRUE(joined);
        ASSERT_TRUE(joined->message().has_match_join_response());
        admitted[i] = joined->message().match_join_response().state();
        ASSERT_NE(admitted[i].ticket_id(), 0u);
    }
    ASSERT_TRUE(h.until([&] { return a.waiting() || b.waiting(); }));
    ASSERT_NE(a.waiting(), b.waiting());
    const auto created = a.waiting() ? a.reply() : b.reply();
    ASSERT_NE(created.image().room_id(), 0u);
    ASSERT_NE(created.image().incarnation(), 0u);
    ASSERT_EQ(h.service->stats().matchedPairs, 1u);
    ASSERT_EQ(h.service->stats().roomActors, 0u);
    const auto before = h.service->stats();
    constexpr auto statusIndex = static_cast<std::size_t>(
        LobbyAuthority::TimingJob::MatchStatus
    );
    ASSERT_EQ(
        before.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        0u
    );
    auto status = h.request(1, &alice);
    const auto requestId = status.message().request_id();
    status.mutable_message()
        ->mutable_match_status_request()
        ->set_ticket_id(admitted[0].ticket_id());
    ASSERT_TRUE(h.service->execute(
        std::move(status),
        Harness::context(1s),
        [&](auto value) { result.emplace(std::move(value)); }
    ));
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.service->stats();
            return stats.authority.timing.jobs[statusIndex]
                           .queuedToSelected.count == 1 &&
                   stats.committedRevision >
                       before.committedRevision &&
                   !stats.authority.pending &&
                   !stats.authority.writeInFlight;
        }
    ));
    ASSERT_FALSE(result.has_value());
    ASSERT_EQ(h.service->stats().roomActors, 0u);
    const auto waiting = h.service->stats();
    {
        std::lock_guard lock(lobbySyncMutex);
        createSyncAfter = waiting.authority.journal.fileBytes;
        createSyncHeld = false;
        releaseLobbySync = false;
        holdCreateSync = true;
    }
    a.release();
    b.release();
    ASSERT_TRUE(h.until([] { return createSyncHeld.load(); }));
    const auto unpublished = h.service->stats();
    EXPECT_EQ(
        unpublished.committedRevision,
        waiting.committedRevision
    );
    EXPECT_EQ(unpublished.roomActors, 0u);
    EXPECT_EQ(
        unpublished.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        1u
    );
    EXPECT_EQ(
        unpublished.matchStatusesOnPublication,
        before.matchStatusesOnPublication
    );
    EXPECT_FALSE(result.has_value());
    const auto releaseRevision = unpublished.committedRevision + 1;
    unblockLobbySync();
    // The one-second fallback cannot explain the source-counted wake.
    ASSERT_TRUE(h.until([&] { return result.has_value(); }, 500ms));
    ASSERT_TRUE(*result);
    ASSERT_TRUE((*result)->message().has_match_status_response());
    EXPECT_EQ((*result)->message().request_id(), requestId);
    EXPECT_EQ((*result)->committed_revision(), releaseRevision);
    EXPECT_EQ(
        (*result)->session().player_id(),
        alice.session().player_id()
    );
    EXPECT_EQ(
        (*result)->session().session_id(),
        alice.session().session_id()
    );
    EXPECT_EQ((*result)->session().epoch(), alice.session().epoch());
    const auto
        ticket = (*result)->message().match_status_response().state();
    EXPECT_EQ(ticket.player_id(), admitted[0].player_id());
    EXPECT_EQ(ticket.ticket_id(), admitted[0].ticket_id());
    EXPECT_EQ(ticket.join_key(), 29u);
    EXPECT_EQ(ticket.mmr(), 1100u);
    EXPECT_EQ(ticket.state(), wire::MATCH_TICKET_ASSIGNED);
    EXPECT_FALSE(ticket.active());
    EXPECT_EQ(ticket.remaining_ms(), 0u);
    EXPECT_NE(ticket.match_id(), 0u);
    EXPECT_EQ(ticket.room_id(), created.image().room_id());
    EXPECT_EQ(ticket.opponent_player_id(), bob.session().player_id());
    EXPECT_EQ(ticket.opponent_ticket_id(), admitted[1].ticket_id());
    const auto completed = h.service->stats();
    EXPECT_EQ(
        completed.matchStatusesOnPublication,
        before.matchStatusesOnPublication + 1
    );
    EXPECT_EQ(
        completed.authority.timing.jobs[statusIndex]
            .queuedToSelected.count,
        1u
    );
    EXPECT_EQ(
        completed.authority.timing.jobs[statusIndex]
            .cancelledOrExpired,
        0u
    );

    DurableRooms durable;
    const auto metadata = durableMetadata(h, &durable);
    ASSERT_EQ(durable.core.queue.entries.size(), 2u);
    EXPECT_EQ(durable.core.queue.metrics.matchedPairs, 1u);
    EXPECT_EQ(durable.core.queue.metrics.releasedPairs, 1u);
    EXPECT_EQ(durable.core.queue.metrics.rejected, 0u);
    const auto entry = std::find_if(
        durable.core.queue.entries.begin(),
        durable.core.queue.entries.end(),
        [&](const auto& value)
        { return value.ticketId.value() == ticket.ticket_id(); }
    );
    ASSERT_NE(entry, durable.core.queue.entries.end());
    ASSERT_TRUE(entry->finished);
    ASSERT_TRUE(entry->reclaimFrom);
    ASSERT_TRUE(entry->roomId);
    EXPECT_EQ(entry->playerId.value(), alice.session().player_id());
    EXPECT_EQ(entry->sessionId.value(), alice.session().session_id());
    EXPECT_EQ(entry->roomId->value(), ticket.room_id());
    EXPECT_EQ(entry->matchId, ticket.match_id());
    EXPECT_FALSE(entry->active);
    const auto waited = std::chrono::duration_cast<
                            std::chrono::milliseconds>(
                            *entry->finished - entry->admitted
    )
                            .count();
    ASSERT_GE(waited, 0);
    EXPECT_EQ(ticket.waited_ms(), static_cast<std::uint64_t>(waited));
    const auto& policy = durable.core.queue.policy;
    const auto steps = static_cast<std::uint64_t>(waited) /
                       static_cast<std::uint64_t>(
                           policy.expansionInterval.count()
                       );
    const auto window = std::min<std::uint64_t>(
        policy.maximumWindow,
        policy.initialWindow + steps * policy.expansionStep
    );
    EXPECT_EQ(ticket.window(), window);
    const RoomIdentity id{
        created.image().room_id(),
        created.image().incarnation()};
    const auto image = durable.images.find(id);
    ASSERT_NE(image, durable.images.end());
    ASSERT_TRUE(image->second.managed);
    const auto& allocation = image->second.managed->allocation;
    EXPECT_EQ(allocation.matchId, ticket.match_id());
    const std::array sessions{alice.session(), bob.session()};
    for (const auto& session : sessions)
    {
        EXPECT_TRUE(std::any_of(
            allocation.members.begin(),
            allocation.members.end(),
            [&](const auto& member)
            {
                return member.playerId.value() ==
                           session.player_id() &&
                       member.sessionId.value() ==
                           session.session_id();
            }
        ));
        const auto current = std::find_if(
            durable.core.registry.entries.begin(),
            durable.core.registry.entries.end(),
            [&](const auto& value) {
                return value.snapshot.playerId.value() ==
                       session.player_id();
            }
        );
        ASSERT_NE(current, durable.core.registry.entries.end());
        EXPECT_EQ(
            current->snapshot.sessionId.value(),
            session.session_id()
        );
        ASSERT_TRUE(current->snapshot.roomId);
        EXPECT_EQ(
            current->snapshot.roomId->value(),
            ticket.room_id()
        );
        EXPECT_TRUE(current->leaseValid);
        EXPECT_EQ(current->snapshot.presence, Presence::Online);
        EXPECT_TRUE(std::any_of(
            allocation.members.begin(),
            allocation.members.end(),
            [&](const auto& member)
            {
                return member.playerId ==
                           current->snapshot.playerId &&
                       member.sessionId ==
                           current->snapshot.sessionId &&
                       member.epoch == current->snapshot.roomEpoch;
            }
        ));
        const auto transport = std::find_if(
            metadata.transports().begin(),
            metadata.transports().end(),
            [&](const auto& value)
            { return value.player_id() == session.player_id(); }
        );
        ASSERT_NE(transport, metadata.transports().end());
        EXPECT_EQ(transport->epoch(), session.epoch());
        EXPECT_GT(transport->lease_deadline_nanos(), 0);
    }
}

TEST(
    LobbyServiceTest,
    RoomInputRepliesWakeOnDurablePublicationBeforeServicePoll
)
{
    std::optional<Execute> completed;
    Harness h(false);
    h.config.pollInterval = 500ms;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    const auto before = h.service->stats();
    auto input = h.request(1, &match.alice);
    const auto requestId = input.message().request_id();
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(match.incarnation);
    command->set_membership_epoch(match.aliceEpoch);
    command->set_seq(1);
    command->set_dx(1);
    command->set_dy(-1);
    ASSERT_TRUE(h.service->execute(
        std::move(input),
        Harness::context(1s),
        [&](auto response) { completed.emplace(std::move(response)); }
    ));
    // Counter provenance identifies publication even when an existing
    // fallback poll is near; no extra timer is introduced.
    ASSERT_TRUE(h.until([&] { return completed.has_value(); }, 250ms)
    );
    ASSERT_TRUE(*completed);
    ASSERT_TRUE((*completed)->message().has_room_input_response());
    EXPECT_EQ((*completed)->message().request_id(), requestId);
    const auto&
        response = (*completed)->message().room_input_response();
    EXPECT_EQ(response.result(), wire::ROOM_INPUT_APPLIED);
    EXPECT_EQ(response.state().room_id(), match.room);
    EXPECT_EQ(response.state().incarnation(), match.incarnation);
    const auto player = std::find_if(
        response.state().players().begin(),
        response.state().players().end(),
        [&](const auto& value) {
            return value.player_id() ==
                   match.alice.session().player_id();
        }
    );
    ASSERT_NE(player, response.state().players().end());
    EXPECT_EQ(
        player->session_id(),
        match.alice.session().session_id()
    );
    EXPECT_EQ(player->member_epoch(), match.aliceEpoch);
    EXPECT_EQ(player->last_seq(), 1u);
    EXPECT_GT(
        (*completed)->committed_revision(),
        before.committedRevision
    );
    const auto after = h.service->stats();
    EXPECT_EQ(
        after.roomInputsOnPublication,
        before.roomInputsOnPublication + 1
    );
    EXPECT_EQ(
        after.readyReceiptsOnPublication,
        before.readyReceiptsOnPublication
    );
    EXPECT_EQ(
        after.readyWaitCompleted.count,
        before.readyWaitCompleted.count
    );
    EXPECT_EQ(
        after.readyWaitAbandoned.count,
        before.readyWaitAbandoned.count
    );
    EXPECT_EQ(after.roomInputServiceOverloaded, 0u);
}

TEST(
    LobbyServiceTest,
    PhasedRoomInputAdmissionPrecedesDurableReceiptAndRetainsJobCredit
)
{
    std::optional<Execute> completed, nextCompleted;
    std::optional<rpc::Status> reentryError;
    bool reentryAccepted = false, refusedCallback = false;
    std::size_t activeInCallback = 0;
    auto admission = std::make_shared<ResultAdmissionProbe>();
    auto reentryAdmission = std::make_shared<ResultAdmissionProbe>();
    Harness h(false);
    h.config.maxJobs = 8;
    h.config.reservedRoomInputJobs = 1;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    const auto makeInput = [&](std::uint64_t sequence)
    {
        auto input = h.request(1, &match.alice);
        auto* command = input.mutable_message()
                            ->mutable_room_input_request();
        command->set_actor_incarnation(match.incarnation);
        command->set_membership_epoch(match.aliceEpoch);
        command->set_seq(sequence);
        command->set_dx(1);
        command->set_dy(-1);
        return input;
    };
    auto reentry = makeInput(2);
    auto reentryContext = Harness::context();
    reentryContext.resultAdmission = reentryAdmission;
    struct ReleaseProjection
    {
        ~ReleaseProjection()
        {
            unblockLobbySync();
        }
    } release;
    const auto before = h.service->stats();
    {
        std::lock_guard lock(lobbySyncMutex);
        projectionSyncAfter = before.authority.journal.fileBytes;
        projectionSyncHeld = false;
        releaseLobbySync = false;
        holdProjectionSync = true;
    }
    auto context = Harness::context();
    context.resultAdmission = admission;
    ASSERT_TRUE(h.service->execute(
        makeInput(1),
        std::move(context),
        [&,
         reentry = std::move(reentry),
         reentryContext = std::move(reentryContext)](auto response
        ) mutable
        {
            activeInCallback = h.service->stats().active;
            const auto accepted = h.service->execute(
                std::move(reentry),
                std::move(reentryContext),
                [&](auto) { refusedCallback = true; }
            );
            reentryAccepted = accepted.has_value();
            if (!accepted)
                reentryError = accepted.error();
            completed.emplace(std::move(response));
        }
    ));
    ASSERT_TRUE(h.until(
        [&] {
            return admission->admitted == 1 &&
                   projectionSyncHeld.load();
        }
    ));
    EXPECT_EQ(admission->reserved, 1u);
    EXPECT_FALSE(completed.has_value());
    EXPECT_GE(h.service->stats().active, 1u);
    h.pump(10ms);
    EXPECT_FALSE(completed.has_value());
    EXPECT_EQ(admission->admitted, 1u);
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return completed.has_value(); }));
    ASSERT_TRUE(*completed);
    ASSERT_TRUE((*completed)->message().has_room_input_response());
    EXPECT_EQ(
        (*completed)->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_GT(
        (*completed)->committed_revision(),
        before.committedRevision
    );
    EXPECT_GE(activeInCallback, 1u);
    EXPECT_FALSE(reentryAccepted);
    ASSERT_TRUE(reentryError);
    EXPECT_EQ(*reentryError, rpc::OVERLOADED);
    EXPECT_EQ(reentryAdmission->reserved, 0u);
    EXPECT_EQ(reentryAdmission->admitted, 0u);
    EXPECT_FALSE(refusedCallback);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);

    // A callback cannot refund its own live job. A later owner turn
    // can reuse the same single physical slot after all captures
    // retire.
    h.pump(5ms);
    auto nextAdmission = std::make_shared<ResultAdmissionProbe>();
    auto nextContext = Harness::context();
    nextContext.resultAdmission = nextAdmission;
    ASSERT_TRUE(h.service->execute(
        makeInput(2),
        std::move(nextContext),
        [&](auto response)
        { nextCompleted.emplace(std::move(response)); }
    ));
    ASSERT_TRUE(h.until([&] { return nextCompleted.has_value(); }));
    ASSERT_TRUE(*nextCompleted);
    ASSERT_TRUE((*nextCompleted)->message().has_room_input_response()
    );
    EXPECT_EQ(
        (*nextCompleted)->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(nextAdmission->reserved, 1u);
    EXPECT_EQ(nextAdmission->admitted, 1u);
}

TEST(
    LobbyServiceTest,
    PhasedRoomInputResultCapacityRejectsAtRealAuthorityBoundary
)
{
    std::optional<Execute> rejected, completed;
    auto admission = std::make_shared<ResultAdmissionProbe>(false);
    Harness h(false);
    h.config.reservedRoomInputJobs = 2;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    const auto makeInput = [&]
    {
        auto input = h.request(1, &match.alice);
        auto* command = input.mutable_message()
                            ->mutable_room_input_request();
        command->set_actor_incarnation(match.incarnation);
        command->set_membership_epoch(match.aliceEpoch);
        command->set_seq(1);
        command->set_dx(1);
        command->set_dy(-1);
        return input;
    };
    const auto before = h.service->stats();
    auto context = Harness::context();
    context.resultAdmission = admission;
    ASSERT_TRUE(h.service->execute(
        makeInput(),
        std::move(context),
        [&](auto response) { rejected.emplace(std::move(response)); }
    ));
    ASSERT_TRUE(h.until([&] { return rejected.has_value(); }));
    ASSERT_FALSE(*rejected);
    EXPECT_EQ(rejected->error(), rpc::OVERLOADED);
    EXPECT_EQ(admission->reserved, 1u);
    EXPECT_EQ(admission->admitted, 0u);
    const auto after = h.service->stats();
    EXPECT_EQ(
        after.authority.rejected,
        before.authority.rejected + 1
    );
    EXPECT_EQ(
        after.authority.ingressQosRejected,
        before.authority.ingressQosRejected
    );
    EXPECT_EQ(
        after.roomInputServiceOverloaded,
        before.roomInputServiceOverloaded
    );

    auto available = std::make_shared<ResultAdmissionProbe>();
    context = Harness::context();
    context.resultAdmission = available;
    ASSERT_TRUE(h.service->execute(
        makeInput(),
        std::move(context),
        [&](auto response) { completed.emplace(std::move(response)); }
    ));
    ASSERT_TRUE(h.until([&] { return completed.has_value(); }));
    ASSERT_TRUE(*completed);
    ASSERT_TRUE((*completed)->message().has_room_input_response());
    EXPECT_EQ(
        (*completed)->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(available->reserved, 1u);
    EXPECT_EQ(available->admitted, 1u);
}

TEST(
    LobbyServiceTest,
    ReservedRoomInputJobsDoNotBorrowOrdinaryPhysicalCapacity
)
{
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    std::optional<Heartbeat> heartbeatResult;
    std::optional<Execute> completed;
    bool refusedCallback = false;
    auto admission = std::make_shared<ResultAdmissionProbe>();
    Harness h(false);
    h.config.maxJobs = 2;
    h.config.reservedRoomInputJobs = 1;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    struct ReleaseSync
    {
        ~ReleaseSync()
        {
            unblockLobbySync();
        }
    } release;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        heartbeat,
        Harness::context(),
        [&](auto response)
        { heartbeatResult.emplace(std::move(response)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto ordinary = h.service->heartbeat(
        heartbeat,
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(ordinary);
    EXPECT_EQ(ordinary.error(), rpc::OVERLOADED);
    auto input = h.request(1, &match.alice);
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(match.incarnation);
    command->set_membership_epoch(match.aliceEpoch);
    command->set_seq(1);
    command->set_dx(1);
    command->set_dy(-1);
    auto context = Harness::context();
    context.resultAdmission = admission;
    ASSERT_TRUE(h.service->execute(
        std::move(input),
        std::move(context),
        [&](auto response) { completed.emplace(std::move(response)); }
    ));
    ASSERT_TRUE(h.until([&] { return admission->admitted == 1; }));
    EXPECT_EQ(admission->reserved, 1u);
    EXPECT_FALSE(heartbeatResult.has_value());
    EXPECT_FALSE(completed.has_value());
    EXPECT_FALSE(refusedCallback);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 0u);
    unblockLobbySync();
    ASSERT_TRUE(h.until(
        [&] {
            return heartbeatResult.has_value() &&
                   completed.has_value();
        }
    ));
    ASSERT_TRUE(*heartbeatResult);
    ASSERT_TRUE(*completed);
    ASSERT_TRUE((*completed)->message().has_room_input_response());
    EXPECT_EQ(
        (*completed)->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(admission->admitted, 1u);
    EXPECT_FALSE(refusedCallback);
}

TEST(LobbyServiceTest, MultiplexedRoomInputsReplyFromDurableReceipts)
{
    using arena::internal_rpc::MultiplexedClient;
    using arena::internal_rpc::MultiplexedServer;
    using Tcp = boost::asio::ip::tcp;
    std::array<std::optional<rpc::Response>, 2> replies;
    Harness h(false);
    h.config.pollInterval = 500ms;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto room = h.roomStatus(1, match.alice);
            return room &&
                   room->message().has_room_status_response() &&
                   room->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    const auto before = h.service->stats();

    Tcp::acceptor listener(
        h.io,
        {boost::asio::ip::address_v4::loopback(), 0}
    );
    Tcp::socket socket(h.io);
    socket.connect(listener.local_endpoint());
    auto peer = listener.accept();
    listener.close();

    Server::Config config;
    config.service = "lobby";
    const auto credential = std::string(48, 'g');
    config.callerTokens.emplace("gateway", credential);
    config.strictRequestWire = true;

    // The fixture owns the service until after both endpoints drain.
    auto service = std::shared_ptr<LobbyService>(
        h.service.get(),
        [](LobbyService*) {}
    );
    MultiplexedServer server(
        std::move(peer),
        std::move(config),
        {{"lobby.execute",
          ::service::lobby::makeLobbyRoomInputHandler(service)}}
    );
    MultiplexedClient client(std::move(socket), {});
    struct Drain
    {
        Harness& harness;
        MultiplexedClient& client;
        MultiplexedServer& server;
        ~Drain()
        {
            client.stop();
            server.stop();
            EXPECT_TRUE(harness.until(
                [&] {
                    return client.stats().stopped &&
                           server.stats().stopped;
                }
            ));
        }
    } drain{h, client, server};
    server.start();
    client.start();

    std::array<std::uint64_t, 2> publicIds{};
    const std::array players{&match.alice, &match.bob};
    const std::array epochs{match.aliceEpoch, match.bobEpoch};
    for (std::size_t i = 0; i < players.size(); ++i)
    {
        auto payload = h.request(i + 1, players[i]);
        publicIds[i] = payload.message().request_id();
        auto* input = payload.mutable_message()
                          ->mutable_room_input_request();
        input->set_actor_incarnation(match.incarnation);
        input->set_membership_epoch(epochs[i]);
        input->set_seq(1);
        input->set_dx(1);
        input->set_dy(-1);

        rpc::Request request;
        request.set_method("lobby.execute");
        request.set_protocol_version(
            arena::internal_rpc::protocolVersion
        );
        request.set_caller_service("gateway");
        request.set_target_service("lobby");
        request.set_service_token(credential);
        ASSERT_TRUE(payload.SerializeToString(request.mutable_payload(
        )));
        arena::internal_rpc::Options options;
        options.timeout = 1s;
        options.context = Context{
            Clock::now() + 1s,
            "mux-room-input-" + std::to_string(i),
            {"gateway"}};
        ASSERT_TRUE(client.call(
            std::move(request),
            std::move(options),
            [&, i](auto response)
            { replies[i].emplace(std::move(response)); }
        ));
    }
    ASSERT_TRUE(
        h.until([&] { return replies[0] && replies[1]; }, 750ms)
    );
    for (std::size_t i = 0; i < replies.size(); ++i)
    {
        ASSERT_EQ(replies[i]->status(), rpc::OK);
        EXPECT_EQ(
            replies[i]->correlation_id(),
            "mux-room-input-" + std::to_string(i)
        );
        arena::lobby::ExecuteReply decoded;
        ASSERT_TRUE(decoded.ParseFromString(replies[i]->payload()));
        EXPECT_EQ(decoded.message().request_id(), publicIds[i]);
        EXPECT_GT(
            decoded.committed_revision(),
            before.committedRevision
        );
        ASSERT_TRUE(decoded.message().has_room_input_response());
        const auto& result = decoded.message().room_input_response();
        EXPECT_EQ(result.result(), wire::ROOM_INPUT_APPLIED);
        EXPECT_EQ(result.state().room_id(), match.room);
        EXPECT_EQ(result.state().incarnation(), match.incarnation);
        const auto player = std::find_if(
            result.state().players().begin(),
            result.state().players().end(),
            [&](const auto& value) {
                return value.player_id() ==
                       players[i]->session().player_id();
            }
        );
        ASSERT_NE(player, result.state().players().end());
        EXPECT_EQ(player->member_epoch(), epochs[i]);
        EXPECT_EQ(player->last_seq(), 1u);
    }
    EXPECT_GT(
        h.service->stats().roomInputsOnPublication,
        before.roomInputsOnPublication
    );
    EXPECT_EQ(server.stats().accepted, 2U);
    EXPECT_EQ(server.stats().completed, 2U);
    EXPECT_TRUE(h.until(
        [&] {
            return client.stats().active == 0 &&
                   server.stats().active == 0;
        }
    ));
}

TEST(
    LobbyServiceTest,
    ChatUsesCommittedRoomMembershipAndCurrentTransport
)
{
    std::vector<ChatAudit> records;
    Harness h(false);
    h.config.chatAudit = [&](const ChatAudit& event)
    {
        records.push_back(event);
        return true;
    };
    h.start();
    const auto alice = h.login("alice", 1, "chat-test-alice-0001");
    const auto bob = h.login("bob", 2, "chat-test-bob-000001");
    h.joinRoom(1, alice, 76);
    const auto send = [&](bool room)
    {
        auto request = h.request(1, &alice);
        auto* chat = request.mutable_message()
                         ->mutable_chat_send_request();
        if (room)
            chat->set_room(true);
        else
            chat->set_recipient(bob.session().player_id());
        chat->set_body("fixture-chat-secret");
        return h.execute(std::move(request));
    };
    const auto offline = send(false);
    ASSERT_TRUE(offline);
    EXPECT_EQ(
        offline->message().chat_send_response().outcome(),
        wire::CHAT_OFFLINE
    );

    h.joinRoom(2, bob, 76);
    const auto direct = send(false);
    const auto channel = send(true);
    ASSERT_TRUE(direct && channel);
    ASSERT_EQ(
        direct->message().chat_send_response().outcome(),
        wire::CHAT_ACCEPTED
    );
    ASSERT_EQ(
        channel->message().chat_send_response().outcome(),
        wire::CHAT_ACCEPTED
    );

    auto foreignPoll = h.request(1, &bob);
    foreignPoll.mutable_message()->mutable_chat_poll_request();
    const auto forbidden = h.execute(std::move(foreignPoll));
    ASSERT_TRUE(forbidden);
    EXPECT_FALSE(forbidden->has_session());
    EXPECT_EQ(
        forbidden->message().error().code(),
        wire::ERR_UNAUTHENTICATED
    );

    auto poll = h.request(2, &bob);
    poll.mutable_message()->mutable_chat_poll_request();
    const auto received = h.execute(std::move(poll));
    ASSERT_TRUE(received);
    const auto& messages = received->message()
                               .chat_poll_response()
                               .messages();
    ASSERT_EQ(messages.size(), 2);
    EXPECT_EQ(
        messages[0].event_id(),
        direct->message().chat_send_response().event_id()
    );
    EXPECT_EQ(messages[0].sender(), alice.session().player_id());
    EXPECT_EQ(messages[0].recipient(), bob.session().player_id());
    EXPECT_EQ(messages[0].body(), "fixture-chat-secret");
    EXPECT_EQ(
        messages[1].event_id(),
        channel->message().chat_send_response().event_id()
    );
    EXPECT_EQ(messages[1].room(), 76u);
    ASSERT_EQ(records.size(), 3u);
    EXPECT_EQ(records[0].status, ChatStatus::Offline);
    EXPECT_EQ(records[1].event, messages[0].event_id());
    EXPECT_EQ(records[2].event, messages[1].event_id());
}

TEST(
    LobbyServiceTest,
    CommittedSnapshotsConvergeAfterJoinLeaveAndRejoin
)
{
    Harness h;
    const auto alice = h.login("alice", 1, "read-roster-alice-0001");
    const auto bob = h.login("bob", 2, "read-roster-bob-000001");
    h.joinRoom(1, alice, 76);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    std::optional<wire::RoomSnapshot> image;
    const auto readMembers = [&](unsigned count)
    {
        const auto read = h.execute(query);
        if (read && read->message().has_room_snapshot_response())
            image = read->message().room_snapshot_response().state();
        return image &&
               image->players_size() == static_cast<int>(count);
    };
    ASSERT_TRUE(h.until([&] { return readMembers(1); }));
    const auto oldEpoch = image->players(0).member_epoch();
    h.joinRoom(2, bob, 76);
    ASSERT_TRUE(h.until([&] { return readMembers(2); }));
    auto leave = h.request(1, &alice);
    leave.mutable_message()->mutable_room_leave_request();
    const auto left = h.execute(leave);
    ASSERT_TRUE(left);
    ASSERT_TRUE(left->message().has_room_leave_response());
    query = h.request(2, &bob);
    query.mutable_message()->mutable_room_snapshot_request();
    ASSERT_TRUE(h.until([&] { return readMembers(1); }));
    EXPECT_EQ(
        image->players(0).player_id(),
        bob.session().player_id()
    );
    h.joinRoom(1, alice, 76);
    ASSERT_TRUE(h.until([&] { return readMembers(2); }));
    const auto found = std::find_if(
        image->players().begin(),
        image->players().end(),
        [&](const auto& player)
        { return player.player_id() == alice.session().player_id(); }
    );
    ASSERT_NE(found, image->players().end());
    EXPECT_GT(found->member_epoch(), oldEpoch);
}

TEST(
    LobbyServiceTest,
    CancelledRoomWaiterDoesNotDiscardItsPhysicallyAdmittedCommand
)
{
    Harness h;
    const auto alice = h.login("alice", 1, "cancel-room-command-01");
    h.joinRoom(1, alice, 71);
    auto snapshotRequest = h.request(1, &alice);
    snapshotRequest.mutable_message()->mutable_room_snapshot_request(
    );
    const auto snapshot = h.execute(snapshotRequest);
    ASSERT_TRUE(snapshot);
    ASSERT_TRUE(snapshot->message().has_room_snapshot_response());
    const auto
        first = snapshot->message().room_snapshot_response().state();
    ASSERT_EQ(first.players_size(), 1);
    service::room::RuntimeCommand command;
    command.kind = service::room::RuntimeCommandKind::Input;
    command.caller = service::room::RuntimeAuthorization{
        {arena::domain::PlayerId{42},
         arena::domain::SessionId{alice.session().session_id()},
         first.players(0).member_epoch()},
        alice.session().epoch(),
        1,
        true};
    command.incarnation = first.incarnation();
    command.sequence = 1;
    command.dx = 1;
    command.dy = -1;
    const auto marker = service::room::wire::encodeCommand(command);
    ASSERT_TRUE(marker);
    auto input = h.request(1, &alice);
    auto* control = input.mutable_message()
                        ->mutable_room_input_request();
    control->set_actor_incarnation(first.incarnation());
    control->set_membership_epoch(first.players(0).member_epoch());
    control->set_seq(1);
    control->set_dx(1);
    control->set_dy(-1);
    const auto revision = h.service->stats().committedRevision;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker = *marker;
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    unsigned callbacks = 0;
    std::optional<Execute> result;
    auto accepted = h.service->execute(
        input,
        Harness::context(),
        [&](auto value)
        {
            ++callbacks;
            result.emplace(std::move(value));
        }
    );
    ASSERT_TRUE(accepted);
    // The hook matches this command's complete canonical payload in a
    // newly written frame; an unrelated background tick cannot
    // satisfy the hold.
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    EXPECT_FALSE(result);
    EXPECT_GE(h.service->stats().committedRevision, revision);
    (*accepted)();
    ASSERT_TRUE(h.until([&] { return result.has_value(); }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), rpc::CANCELLED);
    unblockLobbySync();
    std::optional<wire::RoomSnapshot> current;
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto recovered = h.execute(snapshotRequest);
            if (recovered &&
                recovered->message().has_room_snapshot_response())
                current = recovered->message()
                              .room_snapshot_response()
                              .state();
            return current && current->players_size() == 1 &&
                   current->players(0).last_seq() == 1;
        }
    ));
    EXPECT_EQ(current->players(0).last_dx(), 1);
    EXPECT_EQ(current->players(0).last_dy(), -1);
    const auto duplicate = h.execute(input);
    ASSERT_TRUE(duplicate);
    ASSERT_TRUE(duplicate->message().has_room_input_response());
    EXPECT_EQ(
        duplicate->message().room_input_response().result(),
        wire::ROOM_INPUT_DUPLICATE
    );
    EXPECT_EQ(callbacks, 1u);
}

TEST(
    LobbyServiceTest,
    LobbyRestartRetainsTheActualWorkerOwnerAndItsInputSequence
)
{
    Harness h;
    const std::array identities{
        h.workers[0]->stats().workerId,
        h.workers[1]->stats().workerId};
    const auto alice = h.login("alice", 1, "worker-owner-restart-01");
    h.joinRoom(1, alice, 72);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    auto before = h.execute(query);
    ASSERT_TRUE(before);
    ASSERT_TRUE(before->message().has_room_snapshot_response());
    const auto
        initial = before->message().room_snapshot_response().state();
    ASSERT_EQ(initial.players_size(), 1);
    auto input = h.request(1, &alice);
    auto* control = input.mutable_message()
                        ->mutable_room_input_request();
    control->set_actor_incarnation(initial.incarnation());
    control->set_membership_epoch(initial.players(0).member_epoch());
    control->set_seq(1);
    control->set_dx(1);
    const auto applied = h.execute(input);
    ASSERT_TRUE(applied);
    ASSERT_TRUE(applied->message().has_room_input_response());
    h.restart();
    EXPECT_EQ(h.workers[0]->stats().workerId, identities[0]);
    EXPECT_EQ(h.workers[1]->stats().workerId, identities[1]);
    const auto after = h.execute(query);
    ASSERT_TRUE(after);
    ASSERT_TRUE(after->message().has_room_snapshot_response());
    const auto&
        state = after->message().room_snapshot_response().state();
    EXPECT_EQ(state.incarnation(), initial.incarnation());
    ASSERT_EQ(state.players_size(), 1);
    EXPECT_EQ(state.players(0).last_seq(), 1u);
    EXPECT_EQ(
        state.players(0).member_epoch(),
        initial.players(0).member_epoch()
    );
    control->set_seq(2);
    const auto continued = h.execute(input);
    ASSERT_TRUE(continued);
    ASSERT_TRUE(continued->message().has_room_input_response());
    EXPECT_EQ(
        continued->message().room_input_response().result(),
        wire::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(
        continued->message()
            .room_input_response()
            .state()
            .players(0)
            .last_seq(),
        2u
    );
}

TEST(
    LobbyServiceTest,
    RejectedManualRoomJoinsCannotAllocateDurableOrWorkerState
)
{
    Harness h;
    const auto match = h.match();
    DurableRooms beforeRooms;
    const auto before = durableMetadata(h, &beforeRooms);
    h.start();
    // Readiness probes finish before cached routes are reinstalled.
    const auto recovered = h.roomStatus(1, match.alice);
    ASSERT_TRUE(recovered);
    ASSERT_TRUE(recovered->message().has_room_status_response());
    EXPECT_EQ(
        recovered->message()
            .room_status_response()
            .state()
            .snapshot()
            .room_id(),
        match.room
    );
    const auto activeWorkers = [&]
    {
        return h.workers[0]->stats().activeRoutes +
               h.workers[1]->stats().activeRoutes;
    };
    const auto activeBefore = activeWorkers();
    auto reserved = h.request(1, &match.alice);
    reserved.mutable_message()
        ->mutable_room_join_request()
        ->set_room_id((std::uint64_t{1} << 63) | 7);
    businessError(h.execute(reserved), wire::ERR_BUSINESS_FAILURE);
    auto impossible = h.request(1, &match.alice);
    impossible.mutable_message()
        ->mutable_room_join_request()
        ->set_room_id(93);
    businessError(h.execute(impossible), wire::ERR_BUSINESS_FAILURE);
    h.pump(100ms);
    EXPECT_EQ(activeWorkers(), activeBefore);
    DurableRooms afterRooms;
    const auto after = durableMetadata(h, &afterRooms);
    EXPECT_EQ(
        after.incarnation_high_water(),
        before.incarnation_high_water()
    );
    EXPECT_EQ(
        after.pending_rooms_size(),
        before.pending_rooms_size()
    );
    EXPECT_EQ(afterRooms.images.size(), beforeRooms.images.size());
    for (const auto& [id, image] : afterRooms.images)
    {
        (void)image;
        EXPECT_NE(id.room, 93u);
    }
}

TEST(
    LobbyServiceTest,
    LiveWorkerMetricsMoveToRetiredLedgerWithoutDropsOrDuplicates
)
{
    {
        Harness h;
        const auto alice = h.login(
            "alice",
            1,
            "live-metric-manual-001"
        );
        h.joinRoom(1, alice, 94);
        auto query = h.request(1, &alice);
        query.mutable_message()->mutable_room_snapshot_request();
        const auto snapshot = h.execute(query);
        ASSERT_TRUE(snapshot);
        ASSERT_TRUE(snapshot->message().has_room_snapshot_response());
        const auto actor = snapshot->message()
                               .room_snapshot_response()
                               .state();
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_GE(h.service->stats().roomTicks, actor.tick());
        auto leave = h.request(1, &alice);
        leave.mutable_message()->mutable_room_leave_request();
        const auto left = h.execute(leave);
        ASSERT_TRUE(left);
        ASSERT_TRUE(left->message().has_room_leave_response());
        ASSERT_TRUE(h.until(
            [&]
            {
                return h.workers[0]->stats().activeRoutes +
                           h.workers[1]->stats().activeRoutes ==
                       0;
            }
        ));
        const auto retired = h.service->stats();
        DurableRooms facts;
        durableMetadata(h, &facts);
        const RoomIdentity id{94, actor.incarnation()};
        ASSERT_EQ(
            facts.lifecycle.at(id),
            RoomRouteLifecycle::Retired
        );
        EXPECT_EQ(retired.roomActors, 0u);
        EXPECT_EQ(
            retired.roomTicks,
            facts.images.at(id).counters.ticks
        );
        EXPECT_EQ(
            facts.core.rooms.unattributedCounters.ticks,
            facts.images.at(id).counters.ticks
        );
        h.start();
        h.pump(100ms);
        EXPECT_EQ(h.service->stats().roomTicks, retired.roomTicks);
        EXPECT_EQ(h.service->stats().roomActors, 0u);
    }
    {
        Harness h(false);
        h.config.authority.rooms.battleDurationTicks = 1;
        h.config.authority.rooms.resultRetention = 500ms;
        h.start();
        const auto match = h.match();
        h.ready(match);
        std::optional<wire::RoomStatus> finished;
        ASSERT_TRUE(h.until(
            [&]
            {
                const auto status = h.roomStatus(1, match.alice);
                if (status &&
                    status->message().has_room_status_response() &&
                    status->message()
                            .room_status_response()
                            .state()
                            .phase() == wire::ROOM_PHASE_FINISHED)
                    finished = status->message()
                                   .room_status_response()
                                   .state();
                return finished.has_value();
            }
        ));
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
        EXPECT_GE(
            h.service->stats().roomTicks,
            finished->snapshot().tick()
        );
        ASSERT_TRUE(h.until(
            [&]
            {
                return h.workers[0]->stats().activeRoutes +
                           h.workers[1]->stats().activeRoutes ==
                       0;
            }
        ));
        EXPECT_EQ(h.service->stats().roomActors, 0u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
        h.restart();
        EXPECT_EQ(h.service->stats().settlementsCommitted, 1u);
    }
    {
        Harness h(false);
        h.config.settlementMaxAttempts = 1;
        h.dependencies.saveError = rpc::INTERNAL;
        h.start();
        const auto match = h.match();
        h.ready(match);
        ASSERT_TRUE(
            h.until([&] { return h.dependencies.saveCalls == 1; })
        );
        h.pump(150ms);
        const auto metadata = durableMetadata(h);
        ASSERT_EQ(metadata.settlements_size(), 1);
        ASSERT_EQ(
            metadata.settlements(0).phase(),
            arena::lobby_meta::SettlementDelivery::BLOCKED
        );
        h.start();
        EXPECT_TRUE(h.until(
            [&] { return h.service->stats().settlementsBlocked == 1; }
        ));
        EXPECT_EQ(h.service->stats().roomActors, 1u);
        EXPECT_GT(h.service->stats().roomTicks, 0u);
        EXPECT_EQ(h.service->stats().settlementsCommitted, 0u);
        h.restart();
        EXPECT_EQ(h.service->stats().settlementsBlocked, 1u);
    }
}

TEST(
    LobbyServiceTest,
    PasswordReceiptSurvivesRestartAndCannotStealANewerPasswordSession
)
{
    Harness h;
    const std::string operation = "password-operation-0001";
    auto first = h.login("alice", 1, operation);
    h.joinRoom(1, first, 7);
    const auto firstRevision = first.committed_revision();
    h.restart();
    auto recovered = h.login("alice", 2, operation);
    EXPECT_EQ(
        recovered.session().session_id(),
        first.session().session_id()
    );
    EXPECT_GT(recovered.session().epoch(), first.session().epoch());
    EXPECT_GT(recovered.committed_revision(), firstRevision);
    EXPECT_TRUE(recovered.message().login_response().resumed());
    EXPECT_EQ(recovered.message().login_response().room_id(), 7u);
    const auto beforeReplay = h.dependencies.authCalls;
    auto repeated = h.login("alice", 2, operation);
    EXPECT_EQ(
        repeated.session().epoch(),
        recovered.session().epoch()
    );
    EXPECT_EQ(
        repeated.session().session_id(),
        recovered.session().session_id()
    );
    EXPECT_EQ(h.dependencies.authCalls, beforeReplay + 1);
    auto fresh = h.login("alice", 3, "password-new-session-0001");
    EXPECT_NE(
        fresh.session().session_id(),
        recovered.session().session_id()
    );
    EXPECT_FALSE(fresh.message().login_response().resumed());
    businessError(
        h.execute(h.loginRequest("alice", 4, operation)),
        wire::ERR_UNAUTHENTICATED
    );
    auto current = h.state(3, fresh);
    ASSERT_TRUE(current);
    ASSERT_TRUE(current->message().has_session_state_response());
    EXPECT_EQ(
        current->message().session_state_response().session_id(),
        fresh.session().session_id()
    );
    h.stop();
    std::ifstream input(
        h.config.authority.journal.directory / "authority.wal",
        std::ios::binary
    );
    const std::string contents(
        (std::istreambuf_iterator<char>(input)),
        std::istreambuf_iterator<char>{}
    );
    ASSERT_FALSE(contents.empty());
    EXPECT_EQ(contents.find(password), std::string::npos);
    EXPECT_EQ(contents.find(std::string(48, 'a')), std::string::npos);
    EXPECT_EQ(contents.find(std::string(48, 's')), std::string::npos);
}

TEST(
    LobbyServiceTest,
    OldJwtIsRecoverableOnlyForTheExactDurableOperationReceipt
)
{
    Harness h;
    auto passwordLogin = h.login("alice", 1, "jwt-initial-pass-0001");
    h.joinRoom(1, passwordLogin, 7);
    const auto oldToken = passwordLogin.message()
                              .login_response()
                              .session_token();
    auto renewed = h.login(
        "",
        2,
        "jwt-resume-operation-01",
        oldToken,
        true
    );
    h.restart();
    auto recovered = h.login(
        "",
        3,
        "jwt-resume-operation-01",
        oldToken,
        true
    );
    EXPECT_EQ(
        recovered.session().session_id(),
        renewed.session().session_id()
    );
    EXPECT_GT(recovered.session().epoch(), renewed.session().epoch());
    EXPECT_EQ(recovered.message().login_response().room_id(), 7u);
    EXPECT_TRUE(recovered.message().login_response().resumed());
    businessError(
        h.execute(h.loginRequest(
            "",
            4,
            "jwt-other-operation-01",
            oldToken,
            true
        )),
        wire::ERR_UNAUTHENTICATED
    );
    auto current = h.state(3, recovered);
    ASSERT_TRUE(current);
    EXPECT_EQ(
        current->session().epoch(),
        recovered.session().epoch()
    );
}

TEST(
    LobbyServiceTest,
    HeartbeatAndDetachFenceOldPhysicalConnectionsAndKeepCurrentBinding
)
{
    Harness h;
    auto first = h.login("alice", 1, "transport-initial-0001");
    h.joinRoom(1, first, 7);
    auto replacement = h.login(
        "",
        2,
        "transport-resume-00001",
        first.message().login_response().session_token(),
        true
    );
    auto heartbeat = h.heartbeat({1, 2, 99});
    EXPECT_EQ(
        (std::vector<std::uint64_t>(
            heartbeat.revoked_connection_ids().begin(),
            heartbeat.revoked_connection_ids().end()
        )),
        (std::vector<std::uint64_t>{1, 99})
    );
    h.detach(1, first);
    auto stillCurrent = h.state(2, replacement);
    ASSERT_TRUE(stillCurrent);
    ASSERT_TRUE(stillCurrent->message().has_session_state_response());
    h.detach(2, replacement);
    auto detached = h.heartbeat({2});
    ASSERT_EQ(detached.revoked_connection_ids_size(), 1);
    EXPECT_EQ(detached.revoked_connection_ids(0), 2u);
    auto resumed = h.login(
        "",
        3,
        "transport-resume-00002",
        replacement.message().login_response().session_token(),
        true
    );
    EXPECT_EQ(
        resumed.session().session_id(),
        replacement.session().session_id()
    );
    EXPECT_EQ(resumed.message().login_response().room_id(), 7u);
}

TEST(
    LobbyServiceTest,
    LeaseExpiryAndExpiredGraceNeverFallBackToAFreshJwtSession
)
{
    Harness h(false);
    h.config.transportLease = 150ms;
    h.config.authority.registry.grace = 200ms;
    h.start();
    auto alice = h.login("alice", 1, "lease-alice-initial-01");
    h.pump(450ms);
    businessError(h.state(1, alice), wire::ERR_UNAUTHENTICATED);
    businessError(
        h.execute(h.loginRequest(
            "",
            2,
            "lease-expired-jwt-001",
            alice.message().login_response().session_token(),
            true
        )),
        wire::ERR_UNAUTHENTICATED
    );
}

TEST(
    LobbyServiceTest,
    ExpiredManagedMemberJwtIsRejectedWithHistoricalFinishedCohortRetained
)
{
    Harness h(false);
    h.config.authority.registry.grace = 150ms;
    h.config.authority.rooms.battleDurationTicks = 1000;
    h.start();
    const auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(2, match.bob);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    h.detach(1, match.alice);
    std::optional<wire::RoomStatus> finished;
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto response = h.roomStatus(2, match.bob);
            if (response &&
                response->message().has_room_status_response())
                finished = response->message()
                               .room_status_response()
                               .state();
            return finished &&
                   finished->phase() == wire::ROOM_PHASE_FINISHED;
        }
    ));
    ASSERT_TRUE(finished->has_settlement());
    EXPECT_EQ(
        finished->settlement().reason(),
        wire::SETTLEMENT_REASON_MEMBER_UNAVAILABLE
    );
    ASSERT_TRUE(h.dependencies.saved.contains(match.id));
    EXPECT_EQ(finished->members_size(), 2);
    const auto bobBefore = h.state(2, match.bob);
    ASSERT_TRUE(bobBefore);
    ASSERT_TRUE(bobBefore->message().has_session_state_response());
    EXPECT_EQ(
        bobBefore->message().session_state_response().room_id(),
        0u
    );

    // A failed resume still commits the candidate's maintenance
    // state. The finished actor keeps its immutable, now historical
    // cohort.
    const auto staleToken = match.alice.message()
                                .login_response()
                                .session_token();
    businessError(
        h.execute(h.loginRequest("", 3, "", staleToken, true)),
        wire::ERR_UNAUTHENTICATED
    );
    const auto bobAfter = h.state(2, match.bob);
    ASSERT_TRUE(bobAfter);
    ASSERT_TRUE(bobAfter->message().has_session_state_response());
    EXPECT_EQ(
        bobAfter->session().session_id(),
        match.bob.session().session_id()
    );
    EXPECT_EQ(
        bobAfter->session().epoch(),
        match.bob.session().epoch()
    );
    const auto metadata = durableMetadata(h);
    EXPECT_EQ(metadata.receipts_size(), 2);
    ASSERT_EQ(metadata.settlements_size(), 1);
    EXPECT_EQ(
        metadata.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    h.start();
    businessError(
        h.execute(h.loginRequest(
            "",
            4,
            "expired-managed-retry-01",
            staleToken,
            true
        )),
        wire::ERR_UNAUTHENTICATED
    );
    EXPECT_FALSE(h.service->stats().failed);
}
TEST(
    LobbyServiceTest,
    DelayedOldLoginCannotReplaceTheNewerCommittedPlayerEpoch
)
{
    Harness h;
    h.dependencies.holdAuth = true;
    std::optional<Execute> old;
    auto accepted = h.service->execute(
        h.loginRequest("alice", 1, "old-login-operation-01"),
        Harness::context(),
        [&](auto r) { old.emplace(std::move(r)); }
    );
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(h.until([&] { return h.dependencies.authCalls == 1; })
    );
    h.dependencies.holdAuth = false;
    auto latest = h.login("alice", 2, "new-login-operation-01");
    h.dependencies.release();
    ASSERT_TRUE(h.until([&] { return old.has_value(); }));
    businessError(*old, wire::ERR_UNAUTHENTICATED);
    auto current = h.state(2, latest);
    ASSERT_TRUE(current);
    EXPECT_EQ(current->session().epoch(), latest.session().epoch());
    EXPECT_EQ(h.heartbeat({1, 2}).revoked_connection_ids_size(), 1);
}

TEST(
    LobbyServiceTest,
    ReadyRepliesObserveTheAppliedDirectoryPublication
)
{
    Harness h;
    const auto match = h.match();
    EXPECT_EQ(h.service->stats().readyReceiptsOnPublication, 0u);
    h.ready(match);
    const auto stats = h.service->stats();
    EXPECT_GT(stats.readyReceiptsOnPublication, 0u);
    EXPECT_EQ(stats.readyWaitCompleted.count, 0u);
    EXPECT_EQ(stats.readyWaitAbandoned.count, 0u);
    auto response = h.roomStatus(1, match.alice);
    ASSERT_TRUE(response);
    ASSERT_TRUE(response->message().has_room_status_response());
    const auto&
        state = response->message().room_status_response().state();
    ASSERT_EQ(state.members_size(), 2);
    EXPECT_TRUE(state.members(0).ready());
    EXPECT_TRUE(state.members(1).ready());
    EXPECT_FALSE(h.service->stats().failed);
}

TEST(LobbyServiceTest, ObservedReadyWaitsReachOneFinalReplyEach)
{
    Harness h(false);
    h.config.normalAckObservation = true;
    h.start();
    const auto match = h.match();
    h.ready(match);
    const auto stats = h.service->stats();
    EXPECT_EQ(stats.readyWaitCompleted.count, 2u);
    EXPECT_EQ(stats.readyWaitAbandoned.count, 0u);
    EXPECT_GT(stats.roomDataBytesPeak, 0u);
    EXPECT_LE(stats.roomDataBytes, stats.roomDataBytesPeak);
}

TEST(
    LobbyServiceTest,
    TwoPlayersReachDurableSettlementAndReplayJournalChecksumsStayValid
)
{
    Harness h;
    auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            auto response = h.roomStatus(1, match.alice);
            return response &&
                   response->message().has_room_status_response() &&
                   response->message()
                           .room_status_response()
                           .state()
                           .phase() == wire::ROOM_PHASE_PLAYING;
        }
    ));
    for (unsigned i = 0; i != 2; ++i)
    {
        auto request = h.request(
            i + 1,
            i ? &match.bob : &match.alice
        );
        auto* input = request.mutable_message()
                          ->mutable_room_input_request();
        input->set_actor_incarnation(match.incarnation);
        input->set_membership_epoch(
            i ? match.bobEpoch : match.aliceEpoch
        );
        input->set_seq(1);
        input->set_dx(i ? -1 : 1);
        auto applied = h.execute(std::move(request));
        ASSERT_TRUE(applied);
        ASSERT_TRUE(applied->message().has_room_input_response());
        EXPECT_EQ(
            applied->message().room_input_response().result(),
            wire::ROOM_INPUT_APPLIED
        );
    }
    bool finished = false;
    std::optional<wire::RoomStatus> status;
    ASSERT_TRUE(h.until(
        [&]
        {
            auto response = h.roomStatus(1, match.alice);
            if (response &&
                response->message().has_room_status_response())
            {
                status = response->message()
                             .room_status_response()
                             .state();
                finished = status->phase() ==
                           wire::ROOM_PHASE_FINISHED;
            }
            return finished;
        }
    ));
    ASSERT_TRUE(status);
    ASSERT_TRUE(status->has_settlement());
    EXPECT_EQ(status->settlement().match_id(), match.id);
    EXPECT_EQ(
        status->played_ticks(),
        h.config.authority.rooms.battleDurationTicks
    );
    ASSERT_TRUE(h.dependencies.saved.contains(match.id));
    EXPECT_EQ(
        h.dependencies.saved.at(match.id).final_checksum(),
        status->snapshot().checksum()
    );
    EXPECT_EQ(h.dependencies.saveCalls, 1u);
    ASSERT_EQ(h.dependencies.settlementKeys.size(), 1u);
    EXPECT_EQ(
        h.dependencies.settlementKeys[0],
        "lobby-settlement/" + std::to_string(match.id)
    );
    auto current = h.state(1, match.alice);
    ASSERT_TRUE(current);
    EXPECT_EQ(
        current->message().session_state_response().room_id(),
        0u
    );
    auto receipt = h.request(1, &match.alice);
    receipt.mutable_message()
        ->mutable_settlement_request()
        ->set_match_id(match.id);
    auto result = h.execute(std::move(receipt));
    ASSERT_TRUE(result);
    ASSERT_TRUE(result->message().has_settlement_response());
    EXPECT_EQ(
        result->message()
            .settlement_response()
            .state()
            .final_checksum(),
        status->snapshot().checksum()
    );
    const auto metadata = durableMetadata(h);
    ASSERT_EQ(metadata.settlements_size(), 1);
    EXPECT_EQ(
        metadata.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    EXPECT_EQ(metadata.settlements(0).attempts(), 1u);
}

TEST(
    LobbyServiceTest,
    UnknownSettlementAcknowledgementIsReconciledWithoutResavingOrEarlyFinish
)
{
    Harness h;
    h.dependencies.saveError = rpc::OUTCOME_UNKNOWN;
    h.dependencies.persistUnknown = true;
    auto match = h.match();
    h.ready(match);
    bool finished = false;
    ASSERT_TRUE(h.until(
        [&]
        {
            auto response = h.roomStatus(1, match.alice);
            finished = response &&
                       response->message().has_room_status_response(
                       ) &&
                       response->message()
                               .room_status_response()
                               .state()
                               .phase() == wire::ROOM_PHASE_FINISHED;
            return finished;
        }
    ));
    EXPECT_EQ(h.dependencies.saveCalls, 1u);
    EXPECT_EQ(h.dependencies.matchCalls, 1u);
    EXPECT_EQ(h.dependencies.receiptCalls, 1u);
    const auto metadata = durableMetadata(h);
    ASSERT_EQ(metadata.settlements_size(), 1);
    EXPECT_EQ(metadata.settlements(0).attempts(), 2u);
    EXPECT_EQ(
        metadata.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    h.start();
    h.pump(150ms);
    EXPECT_EQ(h.dependencies.saveCalls, 1u);
    auto current = h.state(1, match.alice);
    ASSERT_TRUE(current);
    EXPECT_EQ(
        current->message().session_state_response().room_id(),
        0u
    );
}

TEST(
    LobbyServiceTest,
    SettlementTraceSurvivesRestartBeforeAcknowledgement
)
{
    Harness h(false);
    h.config.settlementMaxElapsed = 5s;
    h.start();
    h.dependencies.holdSaveResult = true;
    constexpr auto parent =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const auto match = h.match({}, {"", parent});
    h.ready(match);
    ASSERT_TRUE(h.until([&] { return h.dependencies.saveCalls == 1; })
    );
    ASSERT_TRUE(h.dependencies.saved.contains(match.id));

    const auto pending = durableMetadata(h);
    ASSERT_EQ(pending.settlements_size(), 1);
    const auto& reserved = pending.settlements(0);
    ASSERT_EQ(reserved.match_id(), match.id);
    ASSERT_EQ(
        reserved.phase(),
        arena::lobby_meta::SettlementDelivery::IN_FLIGHT
    );
    ASSERT_EQ(reserved.attempts(), 1u);
    ASSERT_TRUE(arena::logging::readTraceId(reserved.trace_id()));
    EXPECT_TRUE(reserved.first_join_traceparent().empty());
    EXPECT_EQ(reserved.second_join_traceparent(), parent);

    h.dependencies.holdSaveResult = false;
    h.start();
    ASSERT_TRUE(h.until(
        [&] { return h.service->stats().settlementsCommitted == 1; }
    ));

    const auto completed = durableMetadata(h);
    ASSERT_EQ(completed.settlements_size(), 1);
    const auto& acknowledged = completed.settlements(0);
    EXPECT_EQ(
        acknowledged.phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    EXPECT_EQ(acknowledged.attempts(), 2u);
    EXPECT_EQ(acknowledged.trace_id(), reserved.trace_id());
    EXPECT_EQ(
        acknowledged.stable_idempotency_key(),
        reserved.stable_idempotency_key()
    );
    const std::vector<std::pair<std::string, std::string>> expected{
        {"match.save_result", reserved.trace_id()},
        {"match.get", reserved.trace_id()},
        {"settlement.get", reserved.trace_id()}};
    EXPECT_EQ(h.dependencies.settlementTraces, expected);
    EXPECT_EQ(acknowledged.second_join_traceparent(), parent);
    EXPECT_EQ(
        h.dependencies.settlementTraceParents,
        (std::vector<std::string>{parent, parent, parent})
    );
}
TEST(
    LobbyServiceTest,
    SettlementKeepsBothJoinSourcesAfterTicketReclamationAndRestart
)
{
    using arena::logging::makeTraceId;
    const auto first = makeTraceId(1, 2, 3).value();
    const auto second = makeTraceId(4, 5, 6).value();
    constexpr auto firstParent =
        "00-5bf92f3577b34da6a3ce929d0e0e4736-10f067aa0ba902b7-01";
    constexpr auto secondParent =
        "00-6bf92f3577b34da6a3ce929d0e0e4736-20f067aa0ba902b7-00";
    Harness h(false);
    h.config.authority.queue.retention = 25ms;
    h.config.settlementMaxElapsed = 5s;
    h.start();
    const auto match = h.match(
        {first.view(), second.view()},
        {firstParent, secondParent}
    );
    h.pump(150ms);

    DurableRooms rooms;
    const auto before = durableMetadata(h, &rooms);
    ASSERT_TRUE(rooms.core.queue.entries.empty());
    ASSERT_EQ(rooms.images.size(), 1u);
    ASSERT_EQ(before.pending_rooms_size(), 0);
    ASSERT_EQ(before.settlements_size(), 0);

    h.start();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&] { return h.service->stats().settlementsCommitted == 1; }
    ));
    const auto after = durableMetadata(h);
    ASSERT_EQ(after.settlements_size(), 1);
    const auto& settled = after.settlements(0);
    EXPECT_EQ(settled.first_join_trace_id(), first.view());
    EXPECT_EQ(settled.second_join_trace_id(), second.view());
    EXPECT_EQ(settled.first_join_traceparent(), firstParent);
    EXPECT_EQ(settled.second_join_traceparent(), secondParent);
    EXPECT_EQ(
        h.dependencies.settlementTraceParents,
        (std::vector<std::string>{firstParent})
    );
    EXPECT_EQ(settled.trace_id(), first.view());
    EXPECT_EQ(settled.attempts(), 1u);
    ASSERT_EQ(h.dependencies.settlementTraces.size(), 1u);
    EXPECT_EQ(
        h.dependencies.settlementTraces.front().first,
        "match.save_result"
    );
    EXPECT_EQ(
        h.dependencies.settlementTraces.front().second,
        first.view()
    );
}
TEST(
    LobbyServiceTest,
    ExhaustedSettlementBudgetRemainsBlockedAcrossRealJournalRecovery
)
{
    Harness h(false);
    h.config.settlementMaxAttempts = 2;
    h.start();
    h.dependencies.saveError = rpc::UNAVAILABLE;
    auto match = h.match();
    h.ready(match);
    ASSERT_TRUE(h.until(
        [&]
        {
            return h.dependencies.saveCalls == 1 &&
                   h.dependencies.matchCalls == 1;
        }
    ));
    h.pump(150ms);
    auto metadata = durableMetadata(h);
    ASSERT_EQ(metadata.settlements_size(), 1);
    EXPECT_EQ(metadata.settlements(0).attempts(), 2u);
    EXPECT_EQ(
        metadata.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::BLOCKED
    );
    const auto deadline = metadata.settlements(0).deadline_nanos();
    h.start();
    h.pump(200ms);
    EXPECT_EQ(h.dependencies.saveCalls, 1u);
    EXPECT_EQ(h.dependencies.matchCalls, 1u);
    auto status = h.roomStatus(1, match.alice);
    ASSERT_TRUE(status);
    ASSERT_TRUE(status->message().has_room_status_response());
    EXPECT_EQ(
        status->message().room_status_response().state().phase(),
        wire::ROOM_PHASE_SETTLING
    );
    EXPECT_FALSE(status->message()
                     .room_status_response()
                     .state()
                     .has_settlement());
    metadata = durableMetadata(h);
    EXPECT_EQ(metadata.settlements(0).attempts(), 2u);
    EXPECT_EQ(metadata.settlements(0).deadline_nanos(), deadline);
}

TEST(
    LobbyServiceTest,
    DependencyOutageConsumesFrozenElapsedBudgetEvenBeforeFirstSubmission
)
{
    Harness h(false);
    h.config.authority.rooms.battleDurationTicks = 20;
    h.config.settlementMaxElapsed = 1s;
    h.start();
    auto match = h.match();
    h.ready(match);
    h.dependencies.storageReady = false;
    h.pump(2300ms);
    auto metadata = durableMetadata(h);
    ASSERT_EQ(metadata.settlements_size(), 1);
    EXPECT_EQ(metadata.settlements(0).attempts(), 0u);
    EXPECT_EQ(
        metadata.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::BLOCKED
    );
    EXPECT_EQ(h.dependencies.saveCalls, 0u);
    h.dependencies.storageReady = true;
    h.start();
    h.pump(150ms);
    EXPECT_EQ(h.dependencies.saveCalls, 0u);
}

TEST(
    LobbyServiceTest,
    CancellationOverloadAndTypedDependencyErrorsDoNotLeakJobsOrReplaceAuthority
)
{
    Harness h(false);
    h.config.maxJobs = 1;
    h.start();
    h.dependencies.holdAuth = true;
    std::optional<Execute> cancelled;
    std::size_t activeWhenNotified = 0;
    auto accepted = h.service->execute(
        h.loginRequest("alice", 1, "cancel-login-operation-01"),
        Harness::context(),
        [&](auto r)
        {
            activeWhenNotified = h.service->stats().active;
            cancelled.emplace(std::move(r));
        }
    );
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(h.until([&] { return h.dependencies.authCalls == 1; })
    );
    bool called = false;
    auto overload = h.service->execute(
        h.loginRequest("bob", 2, "overload-operation-001"),
        Harness::context(),
        [&](auto) { called = true; }
    );
    ASSERT_FALSE(overload);
    EXPECT_EQ(overload.error(), rpc::OVERLOADED);
    (*accepted)();
    (*accepted)();
    ASSERT_TRUE(h.until([&] { return cancelled.has_value(); }));
    ASSERT_FALSE(*cancelled);
    EXPECT_EQ(cancelled->error(), rpc::CANCELLED);
    EXPECT_GE(activeWhenNotified, 1u);
    EXPECT_FALSE(called);
    ASSERT_TRUE(
        h.until([&] { return h.service->stats().authInflight == 0; })
    );
    h.dependencies.holdAuth = false;
    h.dependencies.release();
    for (const auto status :
         {rpc::INCOMPATIBLE_VERSION,
          rpc::CALL_CYCLE,
          rpc::OUTCOME_UNKNOWN})
    {
        h.dependencies.authError = status;
        auto result = h.execute(
            h.loginRequest("alice", 1, "dependency-failure-001")
        );
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), status);
    }
    h.dependencies.authError = rpc::OK;
    auto alice = h.login("alice", 1, "after-cancel-login-001");
    ASSERT_TRUE(alice.message().has_login_response());
    EXPECT_FALSE(h.service->stats().failed);
}

TEST(LobbyServiceTest, RoomInputServiceOverloadCountsOnlyTheJobLimit)
{
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    std::optional<Heartbeat> heartbeatResult;
    bool refusedCallback = false;
    Harness h(false);
    h.config.maxJobs = 1;
    h.config.authority.autoTicks = false;
    h.start();
    const auto alice = h.login("alice", 1, "input-capacity-alice-01");
    ASSERT_EQ(h.service->stats().roomInputServiceOverloaded, 0u);
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.set_gateway_instance(gatewayId);
    heartbeat.add_connection_ids(1);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(heartbeat),
        Harness::context(),
        [&](auto result)
        { heartbeatResult.emplace(std::move(result)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    const auto before = h.service->stats();
    ASSERT_EQ(before.authority.pending, 1u);

    auto ready = h.request(1, &alice);
    ready.mutable_message()->mutable_room_ready_request()->set_ready(
        true
    );
    const auto other = h.service->execute(
        std::move(ready),
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(other);
    EXPECT_EQ(other.error(), rpc::OVERLOADED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 0u);

    // Admission precedes room authorization: only the validated
    // RoomInput shape reaches this full Service job-limit boundary.
    auto input = h.request(1, &alice);
    auto* command = input.mutable_message()
                        ->mutable_room_input_request();
    command->set_actor_incarnation(1);
    command->set_membership_epoch(1);
    command->set_seq(1);
    command->set_dx(1);
    const auto full = h.service->execute(
        input,
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(full);
    EXPECT_EQ(full.error(), rpc::OVERLOADED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);

    auto invalid = input;
    invalid.set_session_epoch(0);
    const auto malformed = h.service->execute(
        std::move(invalid),
        Harness::context(),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(malformed);
    EXPECT_EQ(malformed.error(), rpc::INVALID_ARGUMENT);
    auto expired = Harness::context();
    expired.deadline = Clock::now() - 1ms;
    const auto late = h.service->execute(
        std::move(input),
        std::move(expired),
        [&](auto) { refusedCallback = true; }
    );
    ASSERT_FALSE(late);
    EXPECT_EQ(late.error(), rpc::DEADLINE_EXCEEDED);
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);
    EXPECT_EQ(
        h.service->stats().authority.pending,
        before.authority.pending
    );
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    EXPECT_FALSE(heartbeatResult.has_value());
    EXPECT_FALSE(refusedCallback);
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return heartbeatResult.has_value(); }));
    ASSERT_TRUE(*heartbeatResult);
    EXPECT_GT(
        (*heartbeatResult)->committed_revision(),
        before.committedRevision
    );
    EXPECT_EQ(h.service->stats().roomInputServiceOverloaded, 1u);
    EXPECT_FALSE(refusedCallback);
}

TEST(
    LobbyServiceTest,
    InvalidInputRejectsBeforeWorkAndStoppedServiceReleasesPhysicalDescriptors
)
{
    const auto descriptors = []
    {
        return std::distance(
            std::filesystem::directory_iterator("/proc/self/fd"),
            std::filesystem::directory_iterator{}
        );
    };
    const auto baseline = descriptors();
    {
        Harness h;
        bool called = false;
        auto request = h.loginRequest(
            "alice",
            1,
            "valid-operation-key-01"
        );
        request.set_gateway_instance("invalid");
        auto rejected = h.service->execute(
            request,
            Harness::context(),
            [&](auto) { called = true; }
        );
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), rpc::INVALID_ARGUMENT);
        request = h.loginRequest("alice", 1, "short");
        EXPECT_FALSE(h.service->execute(
            request,
            Harness::context(),
            [&](auto) { called = true; }
        ));
        request = h.loginRequest(
            "alice",
            1,
            "valid-operation-key-02"
        );
        request.mutable_message()->set_msg_id(
            wire::MSG_ROOM_INPUT_REQUEST
        );
        EXPECT_FALSE(h.service->execute(
            request,
            Harness::context(),
            [&](auto) { called = true; }
        ));
        arena::lobby::HeartbeatRequest heartbeat;
        heartbeat.set_gateway_instance(gatewayId);
        for (unsigned i = 1; i <= 513; ++i)
            heartbeat.add_connection_ids(i);
        EXPECT_FALSE(h.service->heartbeat(
            heartbeat,
            Harness::context(),
            [&](auto) { called = true; }
        ));
        EXPECT_FALSE(called);
        EXPECT_EQ(h.dependencies.authCalls, 0u);
        h.stop();
    }
    EXPECT_EQ(descriptors(), baseline);
}
TEST(
    LobbyServiceTest,
    CorruptJournalSurfacesFatalInitializationWithoutReadiness
)
{
    Harness h(false);
    {
        std::ofstream corrupted(
            h.config.authority.journal.directory / "authority.wal",
            std::ios::binary
        );
        corrupted << "invalid-private-journal";
    }
    h.service = std::make_unique<LobbyService>(
        h.io.get_executor(),
        h.config
    );
    ASSERT_TRUE(h.until([&] { return h.service->stats().failed; }));
    EXPECT_FALSE(h.service->stats().ready);
    h.stop();
}
TEST(
    LobbyServiceTest,
    ReceiptExpiresExactlyAtItsFrozenCutoffBeforeTickGarbageCollection
)
{
    auto now = Clock::now();
    const auto admitted = now;
    Harness h(false);
    h.config.authority.autoTicks = false;
    h.config.authority.now = [&] { return now; };
    h.config.receiptRetention = 1s;
    h.start();
    const std::string operation = "exact-receipt-expiry-01";
    const auto original = h.login("alice", 1, operation);
    now = admitted + 1s - 1ns;
    auto before = h.execute(h.loginRequest("alice", 1, operation));
    ASSERT_TRUE(before);
    ASSERT_TRUE(before->message().has_login_response());
    EXPECT_EQ(before->session().epoch(), original.session().epoch());
    EXPECT_EQ(
        before->session().session_id(),
        original.session().session_id()
    );
    now = admitted + 1s;
    const auto authentications = h.dependencies.authCalls;
    auto expired = h.execute(h.loginRequest("alice", 1, operation));
    businessError(expired, wire::ERR_UNAUTHENTICATED);
    // The original password still must be checked once. The expired
    // receipt must never cause a second authentication using its
    // retained bearer token.
    EXPECT_EQ(h.dependencies.authCalls, authentications + 1);
    const auto beforeReconnect = h.dependencies.authCalls;
    auto expiredReconnect = h.execute(
        h.loginRequest("alice", 2, operation)
    );
    businessError(expiredReconnect, wire::ERR_UNAUTHENTICATED);
    EXPECT_EQ(h.dependencies.authCalls, beforeReconnect + 1);
    auto current = h.state(1, original);
    ASSERT_TRUE(current);
    ASSERT_TRUE(current->message().has_session_state_response());
    EXPECT_EQ(current->session().epoch(), original.session().epoch());
    EXPECT_EQ(
        current->session().session_id(),
        original.session().session_id()
    );
}

TEST(
    LobbyServiceProbeFence,
    ChangedDiscoveryCannotReusePreviousReadyObservation
)
{
    Harness h(false);
    auto snapshot = [&](unsigned version)
    {
        const auto name = version == 1 ? "old" : "replacement";
        const std::string
            document = "{\"version\":\"" + std::to_string(version) +
                       "\",\"desiredReady\":true,\"drainGraceMs\":"
                       "100,\"nodes\":["
                       "{\"service\":\"auth\",\"nodeId\":\"" +
                       name + "\",\"host\":\"127.0.0.1\",\"port\":" +
                       std::to_string(h.dependencies.auth->port()) +
                       ",\"ready\":true},"
                       "{\"service\":\"storage\",\"nodeId\":\"" +
                       name + "\",\"host\":\"127.0.0.1\",\"port\":" +
                       std::to_string(h.dependencies.storage->port()
                       ) +
                       ",\"ready\":true}]}";
        auto parsed = arena::runtime::ConfigSnapshot::parse(document);
        if (!parsed)
            throw std::runtime_error("invalid probe snapshot");
        return *parsed;
    };
    auto store = std::make_shared<arena::runtime::ConfigStore>(
        snapshot(1)
    );
    h.config.auth.runtime = store;
    h.config.storage.runtime = store;
    h.start();
    ASSERT_TRUE(h.service->stats().ready);
    h.dependencies.holdAuthHealth = true;
    ASSERT_TRUE(h.until([&] { return !h.dependencies.held.empty(); })
    );
    ASSERT_TRUE(store->publish(snapshot(2)));
    EXPECT_FALSE(h.service->stats().ready
    ) << "new route identity has no successful readiness observation";
    h.dependencies.holdAuthHealth = false;
    h.dependencies.release();
    h.pump(20ms);
    EXPECT_FALSE(h.service->stats().ready)
        << "late successful old-version probe cannot authorize the "
           "new route";
    EXPECT_TRUE(h.until([&] { return h.service->stats().ready; }));
}

TEST(
    LobbyServiceTest,
    RoomInputSignalsPreserveRetryAndExplainRejections
)
{
    auto signals = std::make_shared<RoomInputSignals>();
    Harness h(false);
    h.config.transportLease = 2s;
    h.config.roomInputSignals = signals;
    h.start();
    const auto alice = h.login(
        "alice",
        1,
        "input-signals-alice-0001"
    );
    h.joinRoom(1, alice, 86);

    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    const auto initial = h.execute(query);
    ASSERT_TRUE(
        initial && initial->message().has_room_snapshot_response()
    );
    const auto&
        room = initial->message().room_snapshot_response().state();
    ASSERT_EQ(room.players_size(), 1);

    const auto submit = [&](std::uint64_t sequence, std::int32_t dx)
    {
        auto request = h.request(1, &alice);
        auto& input = *request.mutable_message()
                           ->mutable_room_input_request();
        input.set_actor_incarnation(room.incarnation());
        input.set_membership_epoch(room.players(0).member_epoch());
        input.set_seq(sequence);
        input.set_dx(dx);
        return h.execute(request);
    };
    const auto result = [&](std::uint64_t sequence,
                            std::int32_t dx,
                            wire::RoomInputStatus expected)
    {
        const auto response = submit(sequence, dx);
        ASSERT_TRUE(
            response && response->message().has_room_input_response()
        );
        EXPECT_EQ(
            response->message().room_input_response().result(),
            expected
        );
    };

    businessError(submit(1, 2), wire::ERR_INVALID_REQUEST);
    businessError(submit(0, 1), wire::ERR_INVALID_REQUEST);
    result(1, 1, wire::ROOM_INPUT_APPLIED);
    result(3, 1, wire::ROOM_INPUT_GAP);
    result(2, 1, wire::ROOM_INPUT_APPLIED);
    result(3, 1, wire::ROOM_INPUT_APPLIED);
    result(3, 1, wire::ROOM_INPUT_DUPLICATE);
    result(1, 1, wire::ROOM_INPUT_STALE);
    result(3, -1, wire::ROOM_INPUT_CONFLICT);

    const auto final = h.execute(query);
    ASSERT_TRUE(
        final && final->message().has_room_snapshot_response()
    );
    const auto& player = final->message()
                             .room_snapshot_response()
                             .state()
                             .players(0);
    EXPECT_EQ(player.x(), room.players(0).x() + 3);
    EXPECT_EQ(player.last_seq(), 3u);
    const auto text = signals->expose();
    for (const std::string_view reason :
         {"direction_bounds",
          "empty_sequence",
          "sequence_gap",
          "sequence_stale",
          "sequence_conflict"})
        EXPECT_NE(
            text.find("reason=\"" + std::string(reason) + "\"} 1\n"),
            std::string::npos
        );
    EXPECT_EQ(text.find("player_id="), std::string::npos);
}

TEST(
    LobbyServiceTest,
    InvalidTypedInputRenewsTransportBeforePayloadFailure
)
{
    auto now = Clock::now();
    Harness h(false);
    h.config.authority.now = [&] { return now; };
    h.config.transportLease = 150ms;
    h.start();
    const auto alice = h.login("alice", 1, "typed-renew-alice-0001");
    h.joinRoom(1, alice, 86);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    const auto initial = h.execute(query);
    ASSERT_TRUE(initial);
    ASSERT_TRUE(initial->message().has_room_snapshot_response());
    now += 100ms;
    auto malformed = h.request(1, &alice);
    malformed.mutable_message()->mutable_room_input_request()->set_dx(
        2
    );
    const auto before = h.service->stats().committedRevision;
    businessError(h.execute(malformed), wire::ERR_INVALID_REQUEST);
    EXPECT_GT(h.service->stats().committedRevision, before);
    now += 51ms;
    const auto renewed = h.execute(query);
    ASSERT_TRUE(renewed);
    ASSERT_TRUE(renewed->message().has_room_snapshot_response());
    EXPECT_EQ(h.dependencies.authCalls, 1u);
    auto stale = malformed;
    stale.set_session_epoch(alice.session().epoch() + 1);
    businessError(h.execute(stale), wire::ERR_UNAUTHENTICATED);
    now += 100ms;
    businessError(h.execute(query), wire::ERR_UNAUTHENTICATED);
    EXPECT_EQ(h.dependencies.authCalls, 1u);
}

TEST(
    LobbyServiceTest,
    ClosedHeartbeatMatchesFullInterpreterAndWaitsForSuccessfulWal
)
{
    auto now = Clock::time_point{};
    using Heartbeat = LobbyService::Result<
        arena::lobby::HeartbeatReply>;
    std::optional<Heartbeat> pending;
    Harness h(false);
    h.config.authority.now = [&] { return now; };
    h.config.authority.autoTicks = false;
    h.config.authority.observeTimings = true;
    h.config.transportLease = 1000ms;
    h.start();
    h.login("alice", 1, "closed-heartbeat-alice-01");
    h.login("bob", 2, "closed-heartbeat-bob-0001");
    DurableRooms originalRooms;
    const auto original = durableMetadata(h, &originalRooms);
    ASSERT_EQ(original.transports_size(), 2);
    h.start();
    // Recovery does not assume that older Registry/legacy values were
    // canonical. One ordinary full no-op establishes the exact model
    // projection.
    const auto initial = h.service->stats().committedRevision;
    const auto normalized = h.heartbeat({});
    EXPECT_EQ(normalized.committed_revision(), initial + 1);
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatFallbackBatches,
        1u
    );
    const auto before = h.service->stats();
    now += 200ms;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker.clear();
        lobbySyncHeld = false;
        releaseLobbySync = false;
        holdLobbySync = true;
    }
    arena::lobby::HeartbeatRequest request;
    request.set_gateway_instance(gatewayId);
    for (const auto id : {99u, 2u, 88u})
        request.add_connection_ids(id);
    ASSERT_TRUE(h.service->heartbeat(
        std::move(request),
        Harness::context(),
        [&](auto reply) { pending.emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    EXPECT_FALSE(pending);
    EXPECT_EQ(
        h.service->stats().committedRevision,
        before.committedRevision
    );
    EXPECT_EQ(h.service->stats().authority.pending, 1u);
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatLeaseBatches,
        0u
    );
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return pending.has_value(); }));
    ASSERT_TRUE(*pending);
    const auto fast = **pending;
    ASSERT_EQ(fast.revoked_connection_ids_size(), 2);
    EXPECT_EQ(fast.revoked_connection_ids(0), 99u);
    EXPECT_EQ(fast.revoked_connection_ids(1), 88u);
    EXPECT_EQ(
        fast.committed_revision(),
        before.committedRevision + 1
    );
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatLeaseBatches,
        1u
    );
    DurableRooms fastRooms;
    const auto fastMeta = durableMetadata(h, &fastRooms);
    auto expected = original;
    for (auto& transport : *expected.mutable_transports())
        if (transport.gateway_instance() == gatewayId &&
            transport.connection_id() == 2)
            transport.set_lease_deadline_nanos(1'200'000'000LL);
    EXPECT_EQ(
        fastMeta.SerializeAsString(),
        expected.SerializeAsString()
    );
    const auto originalCore = encodeCoreCheckpoint(originalRooms.core
    );
    const auto fastCore = encodeCoreCheckpoint(fastRooms.core);
    ASSERT_TRUE(originalCore);
    ASSERT_TRUE(fastCore);
    EXPECT_EQ(*fastCore, *originalCore);

    // The original full interpreter runs at the same frozen clock
    // after a healthy close/reopen; identical renewals still own a
    // real WAL revision.
    h.start();
    const auto reopened = h.service->stats().committedRevision;
    const auto full = h.heartbeat({99, 2, 88});
    EXPECT_EQ(full.committed_revision(), reopened + 1);
    ASSERT_EQ(
        full.revoked_connection_ids_size(),
        fast.revoked_connection_ids_size()
    );
    for (int index = 0; index != full.revoked_connection_ids_size();
         ++index)
        EXPECT_EQ(
            full.revoked_connection_ids(index),
            fast.revoked_connection_ids(index)
        );
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatFallbackBatches,
        1u
    );
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatLeaseBatches,
        0u
    );
    DurableRooms fullRooms;
    const auto fullMeta = durableMetadata(h, &fullRooms);
    EXPECT_EQ(
        fullMeta.SerializeAsString(),
        fastMeta.SerializeAsString()
    );
    const auto fullCore = encodeCoreCheckpoint(fullRooms.core);
    ASSERT_TRUE(fullCore);
    EXPECT_EQ(*fullCore, *fastCore);
}

TEST(
    LobbyServiceTest,
    ClosedUnknownHeartbeatKeepsQueuedClockAndStillCommitsOneRevision
)
{
    auto now = Clock::time_point{};
    Harness h(false);
    h.config.authority.now = [&] { return now; };
    h.config.authority.autoTicks = false;
    h.config.authority.observeTimings = true;
    h.start();
    const auto alice = h.login(
        "alice",
        1,
        "closed-unknown-alice-001"
    );
    auto join = h.request(1, &alice);
    join.mutable_message()
        ->mutable_match_join_request()
        ->set_join_key(606);
    const auto joined = h.execute(std::move(join));
    ASSERT_TRUE(joined);
    ASSERT_TRUE(joined->message().has_match_join_response());
    ASSERT_EQ(h.service->stats().queued, 1u);
    const auto before = h.service->stats().committedRevision;
    now += 200ms;
    const auto renewed = h.heartbeat({88, 99});
    EXPECT_EQ(renewed.committed_revision(), before + 1);
    ASSERT_EQ(renewed.revoked_connection_ids_size(), 2);
    EXPECT_EQ(renewed.revoked_connection_ids(0), 88u);
    EXPECT_EQ(renewed.revoked_connection_ids(1), 99u);
    EXPECT_EQ(
        h.service->stats().authority.timing.heartbeatLeaseBatches,
        1u
    );
    EXPECT_EQ(h.service->stats().queued, 1u);
    DurableRooms rooms;
    const auto metadata = durableMetadata(h, &rooms);
    ASSERT_EQ(rooms.core.queue.entries.size(), 1u);
    ASSERT_TRUE(rooms.core.queue.lastNow);
    EXPECT_EQ(*rooms.core.queue.lastNow, Clock::time_point{});
    EXPECT_EQ(rooms.core.queue.metrics.queued, 1u);
    ASSERT_EQ(metadata.transports_size(), 1);
    EXPECT_EQ(metadata.transports(0).connection_id(), 1u);
    EXPECT_EQ(
        metadata.transports(0).lease_deadline_nanos(),
        5'000'000'000LL
    );
    h.start();
    const auto afterRecovery = h.heartbeat({88, 99});
    EXPECT_EQ(afterRecovery.revoked_connection_ids_size(), 2);
    EXPECT_EQ(h.service->stats().queued, 1u);
}

TEST(
    LobbyServiceTest,
    HeartbeatIndexUsesExactGatewayAndFrozenLeaseWithoutReordering
)
{
    auto now = Clock::time_point{};
    Harness h(false);
    h.config.authority.now = [&] { return now; };
    h.config.authority.autoTicks = false;
    h.config.transportLease = 1000ms;
    h.start();
    h.login("alice", 1, "heartbeat-index-alice-01");
    h.login("bob", 2, "heartbeat-index-bob-0001");
    const auto original = durableMetadata(h);
    ASSERT_EQ(original.transports_size(), 2);
    h.start();
    now += 200ms;
    const auto renewed = h.heartbeat({99, 2, 88});
    ASSERT_EQ(renewed.revoked_connection_ids_size(), 2);
    EXPECT_EQ(renewed.revoked_connection_ids(0), 99u);
    EXPECT_EQ(renewed.revoked_connection_ids(1), 88u);
    const auto current = durableMetadata(h);
    ASSERT_EQ(current.transports_size(), original.transports_size());
    for (int index = 0; index != original.transports_size(); ++index)
    {
        auto expected = original.transports(index);
        if (expected.connection_id() == 2)
            expected.set_lease_deadline_nanos(1'200'000'000LL);
        EXPECT_EQ(
            current.transports(index).SerializeAsString(),
            expected.SerializeAsString()
        );
    }
    EXPECT_EQ(current.receipts().size(), original.receipts().size());
    for (int index = 0; index != original.receipts_size(); ++index)
        EXPECT_EQ(
            current.receipts(index).SerializeAsString(),
            original.receipts(index).SerializeAsString()
        );
    h.start();
    arena::lobby::HeartbeatRequest foreign;
    foreign.set_gateway_instance(std::string(32, '2'));
    foreign.add_connection_ids(2);
    std::optional<LobbyService::Result<arena::lobby::HeartbeatReply>>
        response;
    ASSERT_TRUE(h.service->heartbeat(
        foreign,
        Harness::context(),
        [&](auto reply) { response.emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(h.until([&] { return response.has_value(); }));
    ASSERT_TRUE(*response);
    ASSERT_EQ((**response).revoked_connection_ids_size(), 1);
    EXPECT_EQ((**response).revoked_connection_ids(0), 2u);
    const auto unchanged = durableMetadata(h);
    EXPECT_EQ(
        unchanged.SerializeAsString(),
        current.SerializeAsString()
    );
}

} // namespace
} // namespace service::lobby
