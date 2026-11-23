#include "lobby/RoomCoordinator.h"

#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <functional>
#include <iostream>
#include <iterator>
#include <latch>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

#include "../../services/lobby/src/RoomJobIndex.h"
#include "lobby/LegacyRoomImport.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"

namespace
{
std::atomic<bool> pauseLobbySync{false}, lobbySyncEntered{false};
std::mutex lobbySyncMutex;
std::condition_variable lobbySyncChanged;
dev_t lobbySyncDevice{};
ino_t lobbySyncInode{};
bool releaseLobbySync{true}, waitingLobbySync{false};
/** @brief Pauses one real Authority WAL fdatasync, never a Worker
 * WAL. */
struct LobbyWalPause
{
    explicit LobbyWalPause(const std::filesystem::path& path)
    {
        struct stat info
        {
        };
        if (::stat(path.c_str(), &info))
            throw std::runtime_error("Lobby WAL pause target missing"
            );
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncDevice = info.st_dev;
        lobbySyncInode = info.st_ino;
        releaseLobbySync = false;
        lobbySyncEntered = false;
        pauseLobbySync = true;
    }
    void release() noexcept
    {
        std::lock_guard lock(lobbySyncMutex);
        pauseLobbySync = false;
        releaseLobbySync = true;
        lobbySyncChanged.notify_all();
    }
    /** @brief Arms the following WAL only after the current wait
     * exited. No owner event loop is pumped between release and the
     * next arm. */
    bool releaseAndRearm()
    {
        std::unique_lock lock(lobbySyncMutex);
        pauseLobbySync = false;
        releaseLobbySync = true;
        lobbySyncChanged.notify_all();
        if (!lobbySyncChanged.wait_for(
                lock,
                std::chrono::seconds(1),
                [] { return !waitingLobbySync; }
            ))
            return false;
        releaseLobbySync = false;
        lobbySyncEntered = false;
        pauseLobbySync = true;
        return true;
    }
    ~LobbyWalPause()
    {
        release();
    }
};
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int descriptor)
{
    if (pauseLobbySync.load())
    {
        struct stat info
        {
        };
        if (::fstat(descriptor, &info) == 0)
        {
            std::unique_lock lock(lobbySyncMutex);
            if (pauseLobbySync.load() &&
                info.st_dev == lobbySyncDevice &&
                info.st_ino == lobbySyncInode &&
                pauseLobbySync.exchange(false))
            {
                waitingLobbySync = true;
                lobbySyncEntered = true;
                lobbySyncChanged.notify_all();
                lobbySyncChanged.wait(
                    lock,
                    [] { return releaseLobbySync; }
                );
                waitingLobbySync = false;
                lobbySyncChanged.notify_all();
            }
        }
    }
    return __real_fdatasync(descriptor);
}

namespace
{
using namespace std::chrono_literals;
using namespace service::lobby;
using Authority = LobbyAuthority;
namespace rw = service::room::wire;
using Commit = std::
    expected<Authority::CommitReply, Authority::Error>;
/** @brief Forwards real worker frames and can hold one selected
 * completed reply. */
class ReplyProxy
{
    using Tcp = boost::asio::ip::tcp;
    struct Peer : std::enable_shared_from_this<Peer>
    {
        ReplyProxy& owner;
        Tcp::socket front, back;
        std::array<unsigned char, 4> header{};
        std::string request, response, method;
        bool closed{false};
        Peer(ReplyProxy& value)
            : owner(value)
            , front(value.io)
            , back(value.io)
        {
        }
        void close()
        {
            if (closed)
                return;
            closed = true;
            boost::system::error_code ignored;
            front.close(ignored);
            back.close(ignored);
            owner.peers.erase(shared_from_this());
        }
        void readRequest()
        {
            auto self = shared_from_this();
            boost::asio::async_read(
                front,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    if (error)
                    {
                        self->close();
                        return;
                    }
                    const auto size = self->length();
                    if (!size || size > 256 * 1024)
                    {
                        self->close();
                        return;
                    }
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
                            {
                                self->close();
                                return;
                            }
                            self->method = parsed.method();
                            self->owner.reuseRequests.emplace_back(
                                self->method,
                                parsed.keep_alive()
                            );
                            if (self->method == "room.execute")
                                ++self->owner.executeAttempts;
                            if (self->method == "room.activate")
                            {
                                arena::room::ActivateRequest
                                    activation;
                                if (!activation.ParseFromString(
                                        parsed.payload()
                                    ))
                                {
                                    ADD_FAILURE()
                                        << "invalid forwarded "
                                           "activation";
                                    self->close();
                                    return;
                                }
                                self->owner.activations.push_back(
                                    std::move(activation)
                                );
                            }
                            if (self->method == "room.stage")
                            {
                                arena::room::StageRequest stage;
                                if (!stage.ParseFromString(
                                        parsed.payload()
                                    ))
                                {
                                    ADD_FAILURE()
                                        << "invalid forwarded stage";
                                    self->close();
                                    return;
                                }
                                self->owner.stages.push_back(
                                    std::move(stage)
                                );
                            }
                            self->back.async_connect(
                                self->owner.target,
                                [self](auto error)
                                {
                                    if (error)
                                    {
                                        self->close();
                                        return;
                                    }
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
                                            {
                                                self->close();
                                                return;
                                            }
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
        std::uint32_t length() const
        {
            return (std::uint32_t(header[0]) << 24) |
                   (std::uint32_t(header[1]) << 16) |
                   (std::uint32_t(header[2]) << 8) | header[3];
        }
        void readResponse()
        {
            auto self = shared_from_this();
            boost::asio::async_read(
                back,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    if (error)
                    {
                        self->close();
                        return;
                    }
                    const auto size = self->length();
                    if (!size || size > 256 * 1024)
                    {
                        self->close();
                        return;
                    }
                    self->response.resize(size);
                    boost::asio::async_read(
                        self->back,
                        boost::asio::buffer(self->response),
                        [self](auto error, auto)
                        {
                            if (error)
                            {
                                self->close();
                                return;
                            }
                            if (self->method == "health.ready")
                            {
                                ++self->owner.probes;
                                if (self->owner.holdNextProbe)
                                {
                                    self->owner.holdNextProbe = false;
                                    self->owner.held = self;
                                    return;
                                }
                            }
                            if (self->method == "room.freeze" ||
                                self->method == "room.retire")
                            {
                                ++self->owner.hints;
                                if (self->owner.holdNextHint)
                                {
                                    self->owner.holdNextHint = false;
                                    self->owner.held = self;
                                    return;
                                }
                            }
                            arena::rpc::Response parsed;
                            if (!parsed.ParseFromString(self->response
                                ) ||
                                parsed.status() != arena::rpc::OK)
                            {
                                self->send();
                                return;
                            }
                            if (self->method == "room.freeze")
                            {
                                arena::room::CacheReceipt receipt;
                                if (!receipt.ParseFromString(
                                        parsed.payload()
                                    ))
                                {
                                    ADD_FAILURE()
                                        << "invalid forwarded freeze "
                                           "receipt";
                                    self->close();
                                    return;
                                }
                                self->owner.freezes.push_back(
                                    std::move(receipt)
                                );
                            }
                            if (self->method ==
                                self->owner.holdMethod)
                            {
                                ++self->owner.executions;
                                if (self->owner.holdAllMatching)
                                {
                                    self->owner.heldMatching
                                        .push_back(self);
                                    return;
                                }
                                if (self->owner.holdNext)
                                {
                                    self->owner.holdNext = false;
                                    self->owner.held = self;
                                    return;
                                }
                            }
                            self->send();
                        }
                    );
                }
            );
        }
        void send()
        {
            auto self = shared_from_this();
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

public:
    boost::asio::io_context& io;
    Tcp::acceptor acceptor;
    Tcp::endpoint target;
    std::set<std::shared_ptr<Peer>> peers;
    std::shared_ptr<Peer> held;
    bool holdNext{false}, holdNextHint{false}, holdNextProbe{false};
    /// Opt-in collection of real completed replies for lane-capacity
    /// tests.
    bool holdAllMatching{false};
    std::vector<std::shared_ptr<Peer>> heldMatching;
    std::string holdMethod{"room.execute"};
    std::size_t executions{0}, hints{0}, probes{0};
    /// Actual Execute requests before forwarding, including failed
    /// replies.
    std::size_t executeAttempts{0};
    /// Observe negotiation on each actual typed transport lane.
    std::vector<std::pair<std::string, bool>> reuseRequests;
    /// Requests observed before forwarding, including failed
    /// attempts.
    std::vector<arena::room::ActivateRequest> activations;
    /// Actual inactive transfer images observed before forwarding.
    std::vector<arena::room::StageRequest> stages;
    /// Successful physical cache-freeze receipts, independent of
    /// canonical images.
    std::vector<arena::room::CacheReceipt> freezes;
    /** @brief Counts actual activation attempts for one room
     * lifetime. */
    std::size_t activationCount(RoomIdentity id) const
    {
        return std::count_if(
            activations.begin(),
            activations.end(),
            [&](const auto& request)
            {
                return request.image().room_id() == id.room &&
                       request.image().incarnation() ==
                           id.incarnation;
            }
        );
    }
    ReplyProxy(boost::asio::io_context& context, std::uint16_t port)
        : io(context)
        , acceptor(
              context, {boost::asio::ip::address_v4::loopback(), 0}
          )
        , target(boost::asio::ip::address_v4::loopback(), port)
    {
        accept();
    }
    void accept()
    {
        auto peer = std::make_shared<Peer>(*this);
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
    std::uint16_t port() const
    {
        return acceptor.local_endpoint().port();
    }
    void release()
    {
        if (auto peer = std::exchange(held, {}))
            peer->send();
    }
    void releaseMatching()
    {
        if (!heldMatching.empty())
        {
            auto peer = std::move(heldMatching.front());
            heldMatching.erase(heldMatching.begin());
            peer->send();
        }
    }
    void releaseAllMatching()
    {
        while (!heldMatching.empty())
            releaseMatching();
    }
    ~ReplyProxy()
    {
        boost::system::error_code ignored;
        acceptor.close(ignored);
        held.reset();
        while (!peers.empty())
            (*peers.begin())->close();
    }
};
struct Stack
{
    boost::asio::io_context io;
    /// Tests may pause only Authority recovery while the real Co
    /// drains.
    std::unique_ptr<boost::asio::io_context> authorityIo;
    bool driveAuthority{true};
    std::chrono::milliseconds coordinatorPoll{2ms};
    /// Tests may retain Control across the production retry interval.
    std::chrono::milliseconds coordinatorProbe{20ms};
    std::size_t coordinatorInflight{32};
    std::size_t coordinatorBatch{32};
    std::size_t coordinatorBatchOverride{0};
    std::size_t workerMaxInflight{32};
    arena::internal_rpc::Client::Config coordinatorCache{};
    std::vector<RoomClient::WorkerProfile> coordinatorProfiles;
    std::filesystem::path directory;
    const Authority::Clock::time_point origin = Authority::Clock::now(
    );
    std::atomic<std::int64_t> elapsed{0};
    std::atomic<bool> readyA{true}, readyB{true};
    std::unique_ptr<service::room::RoomWorker> a, b;
    std::shared_ptr<arena::runtime::ConfigStore> discovery;
    std::shared_ptr<Authority> authority;
    std::unique_ptr<RoomCoordinator> coordinator;
    unsigned configVersion{0};
    std::optional<std::uint16_t> proxyA, proxyB;
    explicit Stack(
        std::size_t maxRooms = 32,
        std::size_t maxRecordBytes = authorityCodecMaxBytes,
        std::size_t workerJobs = 32,
        std::optional<std::size_t> maxCommands = std::nullopt
    )
    {
        workerMaxInflight = workerJobs;
        std::string pattern = "/tmp/arena-room-coordinator-XXXXXX";
        std::vector<char> text(pattern.begin(), pattern.end());
        text.push_back(0);
        auto* created = ::mkdtemp(text.data());
        if (!created)
            throw std::runtime_error("private directory failed");
        directory = created;
        a = openWorker("room-a");
        b = openWorker("room-b");
        reload();
        Authority::Config config;
        config.bootId = "same-test-boot";
        config.journal.directory = directory / "lobby";
        config.journal.maxRecordBytes = maxRecordBytes;
        config.autoTicks = false;
        if (maxCommands)
            config.directoryLimits.maxCommands = *maxCommands;
        config.rooms.maxPendingPerRoom = 256;
        config.rooms.maxRooms = maxRooms;
        config.now = [this] { return now(); };
        config.wallNow = [] { return std::int64_t{1700000000}; };
        authority = std::make_shared<Authority>(
            io.get_executor(),
            std::move(config)
        );
        if (!until([&] { return authority->stats().ready; }))
            throw std::runtime_error("Authority startup failed");
        openCoordinator();
        if (!until(
                [&]
                {
                    return coordinator->stats().ready &&
                           coordinator->stats().healthyWorkers == 2;
                }
            ))
            throw std::runtime_error("real workers not qualified");
    }
    Authority::Clock::time_point now() const
    {
        return origin + std::chrono::milliseconds(elapsed.load());
    }
    std::unique_ptr<service::room::RoomWorker>
    openWorker(const std::string& node)
    {
        service::room::RoomWorker::Config config;
        config.nodeId = node;
        config.maxInflight = workerMaxInflight;
        config.token = std::string(48, 'R');
        config.directory = directory / node;
        config.configuredReady = [this, node]
        { return node == "room-a" ? readyA.load() : readyB.load(); };
        return std::make_unique<service::room::RoomWorker>(
            io.get_executor(),
            std::move(config)
        );
    }
    /** @brief Publishes real discovery; one node isolates same-node
     * restart recovery. */
    void reload(bool onlyA = false)
    {
        std::string json =
            "{\"version\":\"" + std::to_string(++configVersion) +
            "\",\"desiredReady\":true,\"drainGraceMs\":0,\"nodes\":["
            "{\"service\":\"room\",\"nodeId\":\"room-a\",\"host\":"
            "\"127.0.0.1\",\"port\":" +
            std::to_string(proxyA.value_or(a->port())) +
            ",\"ready\":true}";
        if (!onlyA)
            json += ",{\"service\":\"room\",\"nodeId\":\"room-b\","
                    "\"host\":"
                    "\"127.0.0.1\",\"port\":" +
                    std::to_string(proxyB.value_or(b->port())) +
                    ",\"ready\":true}";
        json += "]}";
        auto snapshot = arena::runtime::ConfigSnapshot::parse(json);
        if (!snapshot)
            throw std::runtime_error("discovery fixture invalid");
        if (!discovery)
            discovery = std::make_shared<arena::runtime::ConfigStore>(
                *snapshot
            );
        else if (!discovery->publish(*snapshot))
            throw std::runtime_error("discovery publication failed");
    }
    void openCoordinator(
        std::size_t transportInflight = 64,
        std::optional<std::size_t> maxDataBytes = std::nullopt
    )
    {
        RoomCoordinator::Config config;
        config.client.token = std::string(48, 'R');
        config.client.runtime = discovery;
        config.client.nodes = {
            {"room-a",
             {boost::asio::ip::address_v4::loopback(), a->port()}},
            {"room-b",
             {boost::asio::ip::address_v4::loopback(), b->port()}}};
        config.client.maxInflight = transportInflight;
        config.client.cache = coordinatorCache;
        config.client.workerProfiles = coordinatorProfiles;
        config.maxInflight = coordinatorInflight;
        config.maxBatch = coordinatorBatch;
        config.maxBatchOverride = coordinatorBatchOverride;
        if (maxDataBytes)
            config.maxDataBytes = *maxDataBytes;
        config.poll = coordinatorPoll;
        config.probe = coordinatorProbe;
        config.now = [this] { return now(); };
        config.wallNow = [] { return std::int64_t{1700000000}; };
        coordinator = std::make_unique<RoomCoordinator>(
            io.get_executor(),
            authority,
            std::move(config)
        );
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
            if (authorityIo && driveAuthority)
            {
                authorityIo->restart();
                authorityIo->poll();
            }
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    void stopCoordinator()
    {
        if (!coordinator)
            return;
        coordinator->stop();
        EXPECT_TRUE(until([&] { return coordinator->stats().stopped; }
        ));
        EXPECT_EQ(coordinator->stats().rpcInflight, 0);
        EXPECT_EQ(coordinator->stats().rpcPhysicalCalls, 0u);
        EXPECT_EQ(coordinator->stats().rpcPhysicalConnections, 0u);
        EXPECT_EQ(coordinator->stats().rpcIdleConnections, 0u);
        EXPECT_EQ(coordinator->stats().rpcPendingIdleHandlers, 0u);
        EXPECT_EQ(coordinator->stats().walInflight, 0);
        EXPECT_EQ(coordinator->stats().migrations, 0);
        coordinator.reset();
    }
    ~Stack()
    {
        driveAuthority = true;
        stopCoordinator();
        authority->stop();
        a->stop();
        b->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return authority->stats().stopped &&
                       a->stats().stopped && b->stats().stopped;
            }
        ));
        authority.reset();
        a.reset();
        b.reset();
        io.restart();
        io.poll();
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);
    }
    Authority::CommitReply transact(Authority::Mutation mutation)
    {
        auto result = std::make_shared<std::optional<Commit>>();
        auto call = authority->submit(
            std::move(mutation),
            now() + 3s,
            [result](auto r) { *result = std::move(r); }
        );
        if (!call || !until([&] { return result->has_value(); }) ||
            !**result)
            throw std::runtime_error(
                "Authority fixture transaction failed"
            );
        return std::move(***result);
    }
    static void capture(Authority::Capture complete)
    {
        arena::protocol::Envelope reply;
        reply.set_msg_id(arena::protocol::MSG_PONG);
        reply.mutable_pong();
        complete(std::move(reply));
    }
    RoomIdentity reserve(std::uint64_t room = 7)
    {
        auto result = transact(
            [room](auto& work, auto complete)
            {
                auto* pending = work.meta.add_pending_rooms();
                pending->set_room_id(room);
                pending->set_incarnation(
                    work.meta.incarnation_high_water() + 1
                );
                work.meta.set_incarnation_high_water(
                    pending->incarnation()
                );
                pending->set_created_unix_ms(1700000000000);
                pending->set_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch() + 10s
                    )
                        .count()
                );
                capture(complete);
            }
        );
        const auto& pending = result.committed->meta.pending_rooms(
            result.committed->meta.pending_rooms_size() - 1
        );
        return {pending.room_id(), pending.incarnation()};
    }
    void join(RoomIdentity id, std::uint64_t player = 1)
    {
        transact(
            [id, player](auto& work, auto complete)
            {
                const auto epoch = work.meta.reserved_epoch() + 1;
                work.meta.set_reserved_epoch(epoch);
                const auto handle = work.meta.transport_high_water() +
                                    1;
                work.meta.set_transport_high_water(handle);
                service::auth::IssuedToken verified{
                    "verified-fixture-candidate",
                    {arena::domain::PlayerId{player},
                     epoch,
                     1700003600}};
                SessionBinding binding{
                    verified.claims.playerId,
                    handle,
                    epoch};
                auto installed = work.online->installVerified(
                    verified,
                    handle,
                    {},
                    work.leaseClock(),
                    work.kickFactory()(binding)
                );
                if (!installed || !work.online->joinRoom(
                                      binding,
                                      arena::domain::RoomId{id.room}
                                  ))
                    throw std::runtime_error(
                        "verified test join failed"
                    );
                auto* transport = work.meta.add_transports();
                transport->set_gateway_instance("test-gateway");
                transport->set_connection_id(handle + 100);
                transport->set_handle(handle);
                transport->set_player_id(player);
                transport->set_epoch(epoch);
                transport->set_token_expires_at_unix(1700003600);
                transport->set_lease_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch() + 1h
                    )
                        .count()
                );
                auto* pending = work.meta.mutable_pending_rooms();
                for (int i = pending->size(); i-- > 0;)
                    if (pending->Get(i).room_id() == id.room)
                        pending->DeleteSubrange(i, 1);
                capture(complete);
            }
        );
    }
    RoomIdentity
    manual(std::uint64_t room = 7, std::uint64_t player = 1)
    {
        const auto id = reserve(room);
        if (!until(
                [&] {
                    return authority->snapshot()->directory->find(id
                           ) != nullptr;
                }
            ))
            throw std::runtime_error("worker create was not committed"
            );
        join(id, player);
        tick(id);
        return id;
    }
    void tick(RoomIdentity id)
    {
        const auto old = authority->snapshot()
                             ->directory->find(id)
                             ->image.logicalTick;
        elapsed += 50;
        authority->requestTick();
        coordinator->wake();
        if (!until(
                [&]
                {
                    return authority->snapshot()
                               ->directory->find(id)
                               ->image.logicalTick > old;
                }
            ))
            throw std::runtime_error(
                "real worker cutoff did not commit"
            );
    }
    std::string input(
        RoomIdentity id,
        std::uint64_t sequence,
        std::uint64_t player = 1
    )
    {
        const auto snapshot = authority->snapshot();
        const auto entry = std::find_if(
            snapshot->core.registry.entries.begin(),
            snapshot->core.registry.entries.end(),
            [&](const auto& entry)
            { return entry.snapshot.playerId.value() == player; }
        );
        if (entry == snapshot->core.registry.entries.end())
            throw std::runtime_error("missing real registry session");
        const auto& session = entry->snapshot;
        service::room::RuntimeCommand command;
        command.kind = service::room::RuntimeCommandKind::Input;
        command.caller = service::room::RuntimeAuthorization{
            {session.playerId, session.sessionId, session.roomEpoch},
            session.epoch,
            session.connectionId,
            true};
        command.incarnation = id.incarnation;
        command.sequence = sequence;
        command.dx = 1;
        auto encoded = rw::encodeCommand(command);
        if (!encoded)
            throw std::runtime_error("input encoding failed");
        const auto key = "input/" + std::to_string(sequence);
        const auto epoch = snapshot->directory->find(id)->ownerEpoch;
        transact(
            [id,
             epoch,
             key,
             bytes = *encoded](auto& work, auto complete)
            {
                work.roomChanges.push_back(RoomAccept{
                    id,
                    epoch,
                    {key, RoomIngressKind::Input, 0, bytes}});
                capture(complete);
            }
        );
        return key;
    }
};

void qualifyMethodFixtureClock(Stack& stack)
{
    stack.elapsed = std::max<std::int64_t>(
        stack.elapsed.load(),
        std::chrono::duration_cast<std::chrono::milliseconds>(
            Authority::Clock::now() - stack.origin
        )
                .count() +
            200
    );
}

TEST(
    RoomJobIndex, ExactTokensKeepLaneAndGenerationOwnershipIndependent
)
{
    using Index = service::lobby::detail::RoomJobIndex;
    using Lane = Index::Lane;
    using Key = Index::Key;
    static_assert(!std::is_copy_constructible_v<Index>);
    static_assert(!std::is_copy_assignable_v<Index>);
    static_assert(!std::is_move_constructible_v<Index>);
    static_assert(!std::is_move_assignable_v<Index>);
    Index jobs;
    const RoomIdentity room{7, 3}, other{8, 4};
    const Key old{room, "worker:old", 1, Lane::Data};
    const Key next{room, "worker:new", 2, Lane::Data};
    const Key control{room, "worker:old", 1, Lane::Control};
    EXPECT_FALSE(jobs.insert(0, old));
    ASSERT_TRUE(jobs.insert(1, old));
    EXPECT_FALSE(jobs.insert(2, old));
    ASSERT_TRUE(jobs.insert(2, next));
    ASSERT_TRUE(jobs.insert(3, control));
    EXPECT_FALSE(
        jobs.insert(4, {room, "worker:new", 2, Lane::Control})
    );
    EXPECT_EQ(jobs.size(Lane::Data), 2U);
    EXPECT_EQ(jobs.size(Lane::Control), 1U);
    EXPECT_FALSE(jobs.release(1, other));
    ASSERT_TRUE(jobs.release(1, room));
    EXPECT_FALSE(jobs.release(1, room));
    EXPECT_FALSE(jobs.contains(old));
    EXPECT_TRUE(jobs.contains(next));
    EXPECT_TRUE(jobs.contains(control));
    ASSERT_NE(jobs.find(2), nullptr);
    EXPECT_EQ(*jobs.find(2), next);
    ASSERT_TRUE(jobs.release(3, room));
    const Key replacement{room, "worker:new", 2, Lane::Control};
    ASSERT_TRUE(jobs.insert(4, replacement));
    EXPECT_FALSE(jobs.release(3, room));
    EXPECT_TRUE(jobs.contains(replacement));
    ASSERT_TRUE(jobs.release(2, room));
    ASSERT_TRUE(jobs.release(4, room));
    EXPECT_TRUE(jobs.empty());
}
TEST(RoomJobIndex, AdmissionAndReleaseMatchTheLinearLifetimeModel)
{
    using Index = service::lobby::detail::RoomJobIndex;
    using Lane = Index::Lane;
    using Key = Index::Key;
    using Token = Index::Token;
    Index jobs;
    std::vector<std::pair<Token, Key>> model;
    Token token = 0;
    for (std::size_t step = 0; step < 384; ++step)
    {
        const RoomIdentity room{1 + step % 7, 1 + (step / 7) % 2};
        const auto lane = step % 3 ? Lane::Data : Lane::Control;
        Key key{
            room,
            step % 2 ? "worker:old" : "worker:new",
            1 + (step / 3) % 3,
            lane};
        const bool duplicate = std::any_of(
            model.begin(),
            model.end(),
            [&](const auto& entry)
            {
                return lane == Lane::Control
                           ? entry.second.lane == lane &&
                                 entry.second.room == room
                           : entry.second == key;
            }
        );
        // The model uses the documented independent lane quotas, not
        // indexes.
        const std::size_t cap = lane == Lane::Data ? 8 : 4;
        const auto inLane = std::count_if(
            model.begin(),
            model.end(),
            [&](const auto& entry)
            { return entry.second.lane == lane; }
        );
        const bool available = !duplicate &&
                               static_cast<std::size_t>(inLane) < cap;
        const bool admitted = !jobs.contains(key) &&
                              jobs.size(lane) < cap &&
                              jobs.insert(++token, key);
        EXPECT_EQ(admitted, available) << step;
        if (admitted)
            model.emplace_back(token, key);
        if (step % 2 == 0 && !model.empty())
        {
            const auto at = (step / 2) % model.size();
            const auto ended = model[at];
            ASSERT_TRUE(jobs.release(ended.first, ended.second.room));
            EXPECT_FALSE(jobs.release(ended.first, ended.second.room)
            );
            model.erase(
                model.begin() + static_cast<std::ptrdiff_t>(at)
            );
        }
        EXPECT_EQ(jobs.size(), model.size());
        for (const auto expectedLane : {Lane::Data, Lane::Control})
            EXPECT_EQ(
                jobs.size(expectedLane),
                static_cast<std::size_t>(std::count_if(
                    model.begin(),
                    model.end(),
                    [&](const auto& entry)
                    { return entry.second.lane == expectedLane; }
                ))
            );
        for (const auto& entry : model)
        {
            ASSERT_NE(jobs.find(entry.first), nullptr);
            EXPECT_EQ(*jobs.find(entry.first), entry.second);
            EXPECT_TRUE(jobs.contains(entry.second));
        }
    }
    for (const auto& entry : model)
        EXPECT_TRUE(jobs.release(entry.first, entry.second.room));
    EXPECT_TRUE(jobs.empty());
    EXPECT_EQ(jobs.size(Lane::Data), 0U);
    EXPECT_EQ(jobs.size(Lane::Control), 0U);
}

TEST(RoomCoordinator, OrdinaryReplyRetainsTheQualifiedCutoffDomain)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    const auto id = s.manual();
    const auto initial = s.authority->snapshot();
    const auto* route = initial->directory->find(id);
    ASSERT_TRUE(route);
    auto& source = *RoomClient::nodeOf(route->owner) == "room-a" ? a
                                                                 : b;
    source.holdNext = true;
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(source.held); }, 300ms));
    arena::rpc::Response frame;
    ASSERT_TRUE(frame.ParseFromString(source.held->response));
    ASSERT_EQ(frame.status(), arena::rpc::OK);
    arena::room::ExecuteReply reply;
    ASSERT_TRUE(reply.ParseFromString(frame.payload()));
    ASSERT_FALSE(reply.release_membership());
    ASSERT_FALSE(reply.retire());
    const auto cutoff = s.authority->snapshot();
    ASSERT_GT(
        cutoff->directory->find(id)->admittedTick,
        route->admittedTick
    );
    source.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->image.cursor >= reply.image().cursor();
        },
        300ms
    ));
    const auto committed = s.authority->snapshot();
    EXPECT_EQ(&committed->core, &cutoff->core);
    EXPECT_EQ(&committed->meta, &cutoff->meta);
    EXPECT_EQ(
        committed->directory->find(id)->ownerEpoch,
        route->ownerEpoch
    );
    EXPECT_EQ(
        committed->roomImages.at(id)->actor.tick,
        reply.image().physical_tick()
    );
    EXPECT_FALSE(s.authority->stats().failed);
    s.stopCoordinator();
}

void exerciseRetainedReceiptReservation(
    std::size_t journalBytes,
    unsigned groups,
    std::size_t responseBytes
)
{
    Stack s(32, journalBytes);
    const auto large = s.manual();
    const auto ordinary = s.manual(8, 2);
    s.stopCoordinator();
    // These opaque, applied receipts are trusted setup through the
    // public full transaction boundary, not fabricated RPC
    // completions. The canonical record fits the unchanged 4 MiB
    // journal limit; retaining its C++ receipt values exceeds the
    // typed reservation.
    for (unsigned group = 0; group != groups; ++group)
        s.transact(
            [large, group, responseBytes](auto& work, auto complete)
            {
                const auto& route = *work.base->directory->find(large
                );
                service::room::RuntimeCommand priorCommand;
                priorCommand.kind = service::room::
                    RuntimeCommandKind::Snapshot;
                priorCommand.incarnation = large.incarnation;
                const auto encoded = rw::encodeCommand(priorCommand);
                if (!encoded)
                    throw std::runtime_error(
                        "retained fixture command encoding failed"
                    );
                RoomApply apply{
                    large,
                    route.owner,
                    route.ownerEpoch,
                    route.image,
                    {},
                    std::nullopt};
                for (unsigned index = 0; index != 64; ++index)
                {
                    const auto number = group * 64 + index;
                    work.roomChanges.push_back(RoomAccept{
                        large,
                        route.ownerEpoch,
                        {"retained/" + std::to_string(number),
                         RoomIngressKind::Input,
                         0,
                         *encoded}});
                    apply.replies.push_back(
                        {route.nextSequence + index,
                         std::string(responseBytes, 'R')}
                    );
                }
                // Only the ordered cursor advances in this setup.
                // The genuine physical image and its replay stay
                // intact.
                apply.image.cursor += 64;
                work.roomChanges.push_back(std::move(apply));
                Stack::capture(complete);
            }
        );
    const auto retained = s.authority->snapshot();
    const auto* route = retained->directory->find(large);
    ASSERT_TRUE(route);
    std::size_t retainedLowerBound = 0;
    for (const auto& [key, receipt] : route->receipts)
        retainedLowerBound += sizeof(RoomReceipt) + key.size() +
                              receipt.fingerprint.size() +
                              receipt.response.size();
    ASSERT_GT(retainedLowerBound, journalBytes);
    ASSERT_EQ(route->inbox.size(), 0);
    const auto oldLargeTick = route->image.logicalTick;
    const auto oldOrdinaryTick = retained->directory->find(ordinary)
                                     ->image.logicalTick;
    qualifyMethodFixtureClock(s);
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    qualifyMethodFixtureClock(s);
    const auto input = s.input(large, 1);
    qualifyMethodFixtureClock(s);
    s.elapsed += 50;
    ASSERT_GT(s.now() + 1s, Authority::Clock::now());
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            qualifyMethodFixtureClock(s);
            const auto current = s.authority->snapshot();
            const auto* applied = current->directory->find(large);
            return applied->receipts.at(input).applied &&
                   applied->image.logicalTick > oldLargeTick &&
                   current->directory->find(ordinary)
                           ->image.logicalTick > oldOrdinaryTick;
        }
    ));
    const auto committed = s.authority->snapshot();
    EXPECT_EQ(
        committed->roomImages.at(large)
            ->actor.players.front()
            .sequence,
        1
    );
    EXPECT_EQ(
        committed->directory->find(large)->ownerEpoch,
        route->ownerEpoch
    );
    EXPECT_FALSE(s.authority->stats().failed);
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    RetainedReceiptReservationFallsBackWithoutStarvingCanonicalApply
)
{
    exerciseRetainedReceiptReservation(
        authorityCodecMaxBytes,
        2,
        32640
    );
}
TEST(
    RoomCoordinator,
    ConfiguredRecordBudgetFallsBackWithoutStarvingCanonicalApply
)
{
    exerciseRetainedReceiptReservation(32 * 1024, 1, 384);
}

TEST(
    RoomCoordinator, StableOwnerUsesOneActivationAcrossCanonicalTicks
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 1U);
    for (std::uint64_t sequence = 1; sequence != 5; ++sequence)
    {
        const auto key = s.input(id, sequence);
        s.tick(id);
        const auto snapshot = s.authority->snapshot();
        const auto* route = snapshot->directory->find(id);
        ASSERT_TRUE(route->receipts.at(key).applied);
        EXPECT_EQ(route->owner, before.owner);
        EXPECT_EQ(route->ownerEpoch, before.ownerEpoch);
        EXPECT_EQ(
            snapshot->roomImages.at(id)
                ->actor.players.front()
                .sequence,
            sequence
        );
    }
    EXPECT_EQ(a.activationCount(id) + b.activationCount(id), 1U);
    EXPECT_GT(
        s.authority->snapshot()->directory->find(id)->image.cursor,
        before.image.cursor
    );
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    ManualCreationRemainsPinnedUntilJoinThenRealCutoffPublishes
)
{
    Stack s;
    const auto id = s.reserve();
    ASSERT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->directory->find(id) !=
                   nullptr;
        }
    ));
    auto before = s.authority->snapshot();
    ASSERT_EQ(before->meta.pending_rooms_size(), 1);
    EXPECT_EQ(before->directory->find(id)->image.tick, 0);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->revision >
                   before->revision;
        }
    ));
    EXPECT_TRUE(
        s.authority->snapshot()->directory->find(id)->inbox.empty()
    );
    const auto control = s.authority->snapshot()
                             ->directory->controlRevision();
    s.join(id);
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    s.tick(id);
    auto image = s.authority->snapshot()->roomImages.at(id);
    EXPECT_EQ(image->actor.players.size(), 1);
    EXPECT_EQ(image->actor.tick, 1);
}
TEST(
    RoomCoordinator,
    ClosingIngressDrainsBeforeLastImageRetiresAndRoomIdCanBeReused
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port());
    s.proxyA = a.port();
    s.reload(true);
    const auto id = s.manual();
    const auto
        owner = s.authority->snapshot()->directory->find(id)->owner;
    s.stopCoordinator();
    const auto operation = s.input(id, 1);
    const auto oldTick = s.authority->snapshot()
                             ->directory->find(id)
                             ->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return std::any_of(
                route->inbox.begin(),
                route->inbox.end(),
                [](const auto& item) {
                    return item.operation.kind ==
                           RoomIngressKind::Tick;
                }
            );
        }
    ));
    const auto binding = s.authority->snapshot()
                             ->core.registry.entries.front()
                             .binding;
    s.transact(
        [id, binding](auto& work, auto complete)
        {
            if (!work.online->leaveRoom(binding))
                throw std::runtime_error("fixture leave failed");
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(RoomRetire{
                id,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(id, route.image)});
            Stack::capture(complete);
        }
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Closing
    );
    ASSERT_TRUE(s.authority->snapshot()->roomImages.contains(id));
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->inbox.empty() &&
                   route->receipts.at(operation).applied;
        }
    ));
    EXPECT_GT(
        s.authority->snapshot()
            ->directory->find(id)
            ->image.logicalTick,
        oldTick
    );
    s.transact(
        [id](auto& work, auto complete)
        {
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(RoomRetire{
                id,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(id, route.image)});
            Stack::capture(complete);
        }
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Retired
    );
    ASSERT_TRUE(s.authority->snapshot()->roomImages.empty());
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.coordinator->stats().cacheHintPending &&
                   !s.coordinator->stats().cacheHintInflight &&
                   !s.a->stats().activeRoutes &&
                   !s.b->stats().activeRoutes;
        }
    ));
    const auto replacement = s.manual(id.room);
    ASSERT_NE(replacement.incarnation, id.incarnation);
    const auto* replacementRoute = s.authority->snapshot()
                                       ->directory->find(replacement);
    EXPECT_EQ(replacementRoute->owner, owner);
    EXPECT_EQ(replacementRoute->ownerEpoch, 1U);
    EXPECT_EQ(a.activationCount(replacement), 1U);
    EXPECT_EQ(s.authority->snapshot()->directory->size(), 2);
    EXPECT_FALSE(s.authority->snapshot()->roomImages.contains(id));
    EXPECT_TRUE(
        s.authority->snapshot()->roomImages.contains(replacement)
    );
    const auto freshInput = s.input(replacement, 1);
    s.tick(replacement);
    const auto& receipt = s.authority->snapshot()
                              ->directory->find(replacement)
                              ->receipts.at(freshInput);
    EXPECT_TRUE(receipt.applied);
    EXPECT_EQ(
        s.authority->snapshot()
            ->roomImages.at(replacement)
            ->actor.players.front()
            .sequence,
        1
    );
    EXPECT_EQ(a.activationCount(replacement), 1U);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    PublicInputReceiptUsesWorkerOutcomeAndOneCommittedSnapshot
)
{
    Stack s;
    const auto id = s.manual();
    const auto key = s.input(id, 1);
    s.tick(id);
    const auto* route = s.authority->snapshot()->directory->find(id);
    const auto& receipt = route->receipts.at(key);
    ASSERT_TRUE(receipt.applied);
    arena::protocol::Envelope reply;
    ASSERT_TRUE(reply.ParseFromString(receipt.response));
    EXPECT_EQ(reply.request_id(), 0);
    ASSERT_TRUE(reply.has_room_input_response());
    EXPECT_EQ(
        reply.room_input_response().result(),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(
        reply.room_input_response().state().checksum(),
        route->image.checksum
    );
    EXPECT_EQ(
        reply.room_input_response().state().players(0).last_seq(),
        1
    );
}
TEST(
    RoomCoordinator,
    LaggingPrivateCacheMigratesTheLatestCanonicalImage
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    const auto id = s.manual();
    const auto
        owner = s.authority->snapshot()->directory->find(id)->owner;
    const bool sourceA = *RoomClient::nodeOf(owner) == "room-a";
    auto& source = sourceA ? a : b;
    auto& target = sourceA ? b : a;
    ASSERT_EQ(source.activationCount(id), 1U);
    const auto installed = source.activations.front().image();
    for (std::uint64_t sequence = 1; sequence != 3; ++sequence)
    {
        s.input(id, sequence);
        s.tick(id);
    }
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_GT(before.image.cursor, installed.cursor());
    ASSERT_EQ(source.activationCount(id), 1U);
    auto prepared = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        sourceA ? "room-b" : "room-a",
        s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }
    ));
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return prepared->has_value() && route->ownerEpoch == 2 &&
                   route->handoff->phase ==
                       RoomMigrationPhase::Committed &&
                   !source.freezes.empty() && !target.stages.empty();
        }
    ));
    ASSERT_TRUE(**prepared);
    const auto& freeze = source.freezes.front();
    EXPECT_FALSE(freeze.active());
    EXPECT_EQ(freeze.cursor(), installed.cursor());
    EXPECT_EQ(freeze.fingerprint(), installed.fingerprint());
    EXPECT_LT(freeze.cursor(), before.image.cursor);
    const auto& stage = target.stages.front();
    EXPECT_EQ(stage.image().opaque(), before.image.checkpoint);
    EXPECT_EQ(stage.image().cursor(), before.image.cursor);
    EXPECT_EQ(stage.image().checksum(), before.image.checksum);
    EXPECT_EQ(
        stage.image().fingerprint(),
        roomImageFingerprint(id, before.image)
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before.image
    );
    s.input(id, 3);
    s.tick(id);
    ASSERT_EQ(target.activationCount(id), 1U);
    const auto& activation = target.activations.front();
    EXPECT_EQ(activation.owner_epoch(), 2U);
    EXPECT_EQ(activation.transfer_id(), stage.transfer_id());
    EXPECT_EQ(
        activation.image().SerializeAsString(),
        stage.image().SerializeAsString()
    );
    const auto image = s.authority->snapshot()->roomImages.at(id);
    EXPECT_EQ(image->actor.players.front().sequence, 3U);
    EXPECT_EQ(image->actor.players.front().x, 3);
    EXPECT_EQ(target.activationCount(id), 1U);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    RollbackOnTheSameWorkerRequiresANewEpochActivation
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    auto& source = sourceA ? a : b;
    auto& target = sourceA ? b : a;
    auto& sourceWorker = sourceA ? s.a : s.b;
    target.holdMethod = "room.stage";
    target.holdNext = true;
    auto prepared = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        sourceA ? "room-b" : "room-a",
        s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }
    ));
    ASSERT_TRUE(s.until(
        [&]
        {
            return bool(target.held) &&
                   sourceWorker->stats().activeRoutes == 0;
        }
    ));
    const auto frozen = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(frozen.handoff->phase, RoomMigrationPhase::Frozen);
    s.transact(
        [id](auto& work, auto complete)
        {
            work.roomChanges.push_back(RoomAbort{id, 1});
            Stack::capture(complete);
        }
    );
    const auto aborted = *s.authority->snapshot()->directory->find(id
    );
    ASSERT_EQ(aborted.owner, before.owner);
    ASSERT_EQ(aborted.ownerEpoch, 3U);
    s.tick(id);
    ASSERT_EQ(source.activationCount(id), 2U);
    EXPECT_EQ(source.activations.back().worker_id(), before.owner);
    EXPECT_EQ(source.activations.back().owner_epoch(), 3U);
    const auto
        resumed = s.authority->snapshot()->directory->find(id)->image;
    EXPECT_GT(resumed.logicalTick, before.image.logicalTick);
    target.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.coordinator->stats().rpcInflight &&
                   !s.coordinator->stats().cacheHintInflight;
        }
    ));
    const auto* current = s.authority->snapshot()->directory->find(id
    );
    EXPECT_EQ(current->owner, before.owner);
    EXPECT_EQ(current->ownerEpoch, 3U);
    EXPECT_EQ(current->handoff->phase, RoomMigrationPhase::Aborted);
    EXPECT_EQ(current->image, resumed);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator, RestartedWorkerUuidRequiresANewDurableActivation
)
{
    Stack s;
    ReplyProxy a(s.io, s.a->port());
    s.proxyA = a.port();
    s.reload(true);
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 1;
        }
    ));
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(a.activationCount(id), 1U);
    s.a->stop();
    ASSERT_TRUE(s.until([&] { return s.a->stats().stopped; }));
    s.a.reset();
    s.a = s.openWorker("room-a");
    a.target.port(s.a->port());
    const auto restarted = s.a->stats().workerId;
    ASSERT_NE(restarted, before.owner);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->owner == restarted &&
                   route->ownerEpoch == 2;
        }
    ));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before.image
    );
    s.tick(id);
    ASSERT_EQ(a.activationCount(id), 2U);
    EXPECT_EQ(s.a->stats().activeRoutes, 1U);
    EXPECT_EQ(a.activations.back().worker_id(), restarted);
    EXPECT_EQ(a.activations.back().owner_epoch(), 2U);
    EXPECT_FALSE(a.activations.back().transfer_id().empty());
    s.tick(id);
    EXPECT_EQ(a.activationCount(id), 2U);
    EXPECT_GT(
        s.authority->snapshot()
            ->directory->find(id)
            ->image.logicalTick,
        before.image.logicalTick
    );
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    PrepareAckPrecedesBackgroundTransferAndTargetKeepsInputSequence
)
{
    Stack s;
    const auto id = s.manual();
    s.input(id, 1);
    s.tick(id);
    const auto before = *s.authority->snapshot()->directory->find(id);
    const auto node = RoomClient::nodeOf(before.owner);
    const std::string target = *node == "room-a" ? "room-b"
                                                 : "room-a";
    auto result = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    auto admitted = s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [result](auto r) { *result = std::move(r); }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(s.until([&] { return result->has_value(); }));
    ASSERT_TRUE(**result);
    EXPECT_EQ((**result)->phase, RoomMigrationPhase::Preparing);
    ASSERT_TRUE(s.until(
        [&]
        {
            auto* route = s.authority->snapshot()->directory->find(id
            );
            return route->ownerEpoch == 2 &&
                   route->handoff->phase ==
                       RoomMigrationPhase::Committed;
        }
    ));
    s.input(id, 2);
    s.tick(id);
    const auto image = s.authority->snapshot()->roomImages.at(id);
    EXPECT_EQ(image->actor.players.front().sequence, 2);
    EXPECT_EQ(image->actor.players.front().x, 2);
    auto duplicate = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [duplicate](auto r) { *duplicate = std::move(r); }
    ));
    ASSERT_TRUE(s.until([&] { return duplicate->has_value(); }));
    ASSERT_TRUE(**duplicate);
    EXPECT_EQ((**duplicate)->targetEpoch, 2);
}
TEST(
    RoomCoordinator, LostSourceCreatesNewDurableEpochOnHealthySibling
)
{
    Stack s;
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const auto node = RoomClient::nodeOf(before.owner);
    auto& failed = *node == "room-a" ? s.a : s.b;
    failed->stop();
    ASSERT_TRUE(s.until([&] { return failed->stats().stopped; }));
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->ownerEpoch > before.ownerEpoch;
        }
    ));
    // Later owner turns may replace this immutable directory record.
    const auto next = *s.authority->snapshot()->directory->find(id);
    EXPECT_NE(next.owner, before.owner);
    EXPECT_EQ(next.image, before.image);
    const auto fresh = s.manual(8, 2);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(fresh)->owner,
        next.owner
    );
    const auto inputKey = s.input(id, 1);
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->receipts.at(inputKey).applied;
        }
    ));
    EXPECT_EQ(
        s.authority->snapshot()
            ->roomImages.at(id)
            ->actor.players.front()
            .sequence,
        1
    );
}
TEST(
    RoomCoordinator,
    UnclaimedManualRoomExpiresWithoutDanglingPendingOrActor
)
{
    Stack s;
    const auto id = s.reserve();
    ASSERT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->directory->find(id) !=
                   nullptr;
        }
    ));
    s.elapsed += 11000;
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->meta.pending_rooms_size(
                   ) == 0;
        }
    ));
    const auto* route = s.authority->snapshot()->directory->find(id);
    ASSERT_NE(route, nullptr);
    EXPECT_EQ(route->lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_FALSE(s.authority->snapshot()->roomImages.contains(id));
    EXPECT_TRUE(s.authority->snapshot()->core.registry.entries.empty()
    );
}
TEST(
    RoomCoordinator,
    CancelledAndExpiredAdminDoNotPublishPrepareAndStopDrains
)
{
    Stack s;
    const auto id = s.manual();
    const auto route = *s.authority->snapshot()->directory->find(id);
    const auto target = *RoomClient::nodeOf(route.owner) == "room-a"
                            ? "room-b"
                            : "room-a";
    auto result = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    auto call = s.coordinator->startMigration(
        id,
        route.ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [result](auto r) { *result = std::move(r); }
    );
    ASSERT_TRUE(call);
    (*call)();
    ASSERT_TRUE(s.until([&] { return result->has_value(); }));
    ASSERT_FALSE(**result);
    EXPECT_FALSE(s.authority->snapshot()->directory->find(id)->handoff
    );
    auto rejected = s.coordinator->startMigration(
        id,
        route.ownerEpoch,
        1,
        target,
        s.now() - 1ms,
        [](auto) {}
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), arena::rpc::DEADLINE_EXCEEDED);
    s.stopCoordinator();
    EXPECT_EQ(s.a->stats().journalPending, 0);
    EXPECT_EQ(s.b->stats().journalPending, 0);
}
TEST(
    RoomCoordinator,
    FrozenControlAndNewOwnerTickDoNotWaitForOldCalculatedReply
)
{
    Stack s;
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    ReplyProxy source(s.io, sourceA ? s.a->port() : s.b->port()),
        target(s.io, sourceA ? s.b->port() : s.a->port());
    if (sourceA)
    {
        s.proxyA = source.port();
        s.proxyB = target.port();
    }
    else
    {
        s.proxyB = source.port();
        s.proxyA = target.port();
    }
    s.reload();
    source.holdNext = true;
    s.input(id, 1);
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(source.held); }, 300ms));
    arena::rpc::Response actual;
    ASSERT_TRUE(actual.ParseFromString(source.held->response));
    arena::room::ExecuteReply calculated;
    ASSERT_TRUE(calculated.ParseFromString(actual.payload()));
    EXPECT_EQ(
        calculated.image().logical_tick(),
        before.image.logicalTick + 1
    );
    const auto oldDataBytes = s.coordinator->stats().dataBytes;
    EXPECT_GT(oldDataBytes, 0u);
    auto prepared = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        sourceA ? "room-b" : "room-a",
        s.now() + 1s,
        [prepared](auto value) { *prepared = std::move(value); }
    ));
    ASSERT_TRUE(s.until([&] { return prepared->has_value(); }, 300ms)
    );
    ASSERT_TRUE(**prepared);
    const bool advanced = s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->ownerEpoch == 2 &&
                   route->image.logicalTick >
                       before.image.logicalTick;
        },
        300ms
    );
    EXPECT_TRUE(advanced)
        << "the actual old execute response is still held; "
           "Freeze/Commit and target cutoff must already be durable";
    if (advanced)
    {
        target.holdNext = true;
        const auto current = *s.authority->snapshot()
                                  ->directory->find(id);
        s.elapsed += 50;
        s.authority->requestTick();
        s.coordinator->wake();
        EXPECT_TRUE(s.until([&] { return bool(target.held); }, 200ms)
        );
        const auto calls = target.executions;
        const auto bothDataBytes = s.coordinator->stats().dataBytes;
        EXPECT_GT(bothDataBytes, oldDataBytes);
        const auto successorDataBytes = bothDataBytes > oldDataBytes
                                            ? bothDataBytes -
                                                  oldDataBytes
                                            : 0;
        source.release();
        s.until([] { return false; }, 30ms);
        EXPECT_EQ(
            s.authority->snapshot()->directory->find(id)->image,
            current.image
        );
        EXPECT_EQ(target.executions, calls)
            << "old completion released the new owner's generation";
        EXPECT_EQ(
            s.coordinator->stats().dataBytes,
            successorDataBytes
        );
        EXPECT_GT(s.coordinator->stats().dataBytes, 0u);
        source.release();
        s.io.restart();
        s.io.poll();
        EXPECT_EQ(
            s.coordinator->stats().dataBytes,
            successorDataBytes
        );
        target.release();
        EXPECT_TRUE(s.until(
            [&]
            {
                return s.authority->snapshot()
                           ->directory->find(id)
                           ->image.logicalTick >
                       current.image.logicalTick;
            }
        ));
    }
    else
        source.release();
    source.release();
    target.release();
    EXPECT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->ownerEpoch == 2 &&
                   route->image.logicalTick >
                       before.image.logicalTick;
        }
    ));
    EXPECT_EQ(
        s.authority->snapshot()
            ->roomImages.at(id)
            ->actor.players.front()
            .sequence,
        1
    );
    EXPECT_TRUE(
        s.until([&] { return s.coordinator->stats().dataBytes == 0; })
    );
    // Destroy the coordinator before the transparent listeners and
    // pending peers.
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    RejoinDuringCalculatedEmptyCutoffPreservesApplyAndNewMembership
)
{
    Stack s;
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    ReplyProxy proxy(s.io, sourceA ? s.a->port() : s.b->port());
    if (sourceA)
        s.proxyA = proxy.port();
    else
        s.proxyB = proxy.port();
    s.reload();
    const auto binding = s.authority->snapshot()
                             ->core.registry.entries.front()
                             .binding;
    s.transact(
        [binding](auto& work, auto complete)
        {
            if (!work.online->leaveRoom(binding))
                throw std::runtime_error("leave failed");
            Stack::capture(complete);
        }
    );
    proxy.holdNext = true;
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(proxy.held); }, 300ms));
    arena::rpc::Response frame;
    ASSERT_TRUE(frame.ParseFromString(proxy.held->response));
    arena::room::ExecuteReply calculated;
    ASSERT_TRUE(calculated.ParseFromString(frame.payload()));
    ASSERT_TRUE(calculated.retire());
    s.join(id, 2);
    const auto another = s.manual(8, 3);
    proxy.release();
    const bool consumed = s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return route->image.cursor >= calculated.image().cursor();
        },
        300ms
    );
    EXPECT_TRUE(consumed)
        << "the accepted empty cutoff must commit even though a new "
           "member suppressed retirement";
    EXPECT_FALSE(s.authority->stats().failed);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Active
    );
    if (consumed)
    {
        const auto key = s.input(id, 1, 2);
        s.tick(id);
        ASSERT_TRUE(s.until(
            [&]
            {
                return s.authority->snapshot()
                    ->directory->find(id)
                    ->receipts.at(key)
                    .applied;
            }
        ));
        const auto image = s.authority->snapshot()->roomImages.at(id);
        ASSERT_EQ(image->actor.players.size(), 1);
        EXPECT_EQ(
            image->actor.players.front().member.playerId.value(),
            2
        );
        EXPECT_EQ(image->actor.players.front().sequence, 1);
        s.tick(another);
        EXPECT_GT(
            s.authority->snapshot()
                ->directory->find(another)
                ->image.logicalTick,
            0
        );
    }
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    PrepareUsesOwnerFenceWhileAnAlreadyCalculatedTickCommitsAheadOfIt
)
{
    Stack s;
    const auto id = s.manual();
    const auto initial = *s.authority->snapshot()->directory->find(id
    );
    const bool sourceA = *RoomClient::nodeOf(initial.owner) ==
                         "room-a";
    ReplyProxy proxy(s.io, sourceA ? s.a->port() : s.b->port());
    if (sourceA)
        s.proxyA = proxy.port();
    else
        s.proxyB = proxy.port();
    s.reload();
    proxy.holdNext = true;
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(proxy.held); }, 300ms));
    arena::rpc::Response frame;
    ASSERT_TRUE(frame.ParseFromString(proxy.held->response));
    ASSERT_EQ(frame.status(), arena::rpc::OK);
    arena::room::ExecuteReply actual;
    ASSERT_TRUE(actual.ParseFromString(frame.payload()));
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_EQ(before.inbox.size(), 1);
    ASSERT_EQ(
        before.inbox.front().operation.kind,
        RoomIngressKind::Tick
    );
    RoomApply apply{
        id,
        before.owner,
        before.ownerEpoch,
        {actual.image().physical_tick(),
         actual.image().checksum(),
         actual.image().cursor(),
         actual.image().opaque(),
         actual.image().logical_tick()},
        {{before.inbox.front().sequence, {}}},
        std::nullopt};
    ASSERT_TRUE(actual.has_replay());
    auto tick = rw::decodeTick(actual.replay());
    auto old = rw::decodeImage(before.image.checkpoint);
    ASSERT_TRUE(tick);
    ASSERT_TRUE(old);
    auto replay = rw::encodeReplayLog(
        {old->policy.actor, old->actor, {*tick}}
    );
    ASSERT_TRUE(replay);
    apply.replay = RoomReplayExtent{
        tick->tick,
        tick->tick,
        std::move(*replay)};
    auto first = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    auto duplicate = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    bool captured = false;
    s.transact(
        [&](auto& work, auto complete)
        {
            // Keep this Authority mutation active while the other
            // strand captures Prepare. Its write must queue behind
            // this real worker TickApply.
            auto one = s.coordinator->startMigration(
                id,
                before.ownerEpoch,
                1,
                sourceA ? "room-b" : "room-a",
                s.now() + 1s,
                [first](auto result) { *first = std::move(result); }
            );
            auto two = s.coordinator->startMigration(
                id,
                before.ownerEpoch,
                1,
                sourceA ? "room-b" : "room-a",
                s.now() + 1s,
                [duplicate](auto result)
                { *duplicate = std::move(result); }
            );
            EXPECT_TRUE(one);
            EXPECT_TRUE(two);
            const auto deadline = std::chrono::steady_clock::now() +
                                  300ms;
            while (!s.coordinator->stats().walInflight &&
                   std::chrono::steady_clock::now() < deadline)
                s.io.run_one_for(1ms);
            captured = s.coordinator->stats().walInflight == 1;
            // Drain queued coordinator posts, including the identical
            // second start. This strand remains occupied, so neither
            // queued Prepare can mutate yet.
            s.io.poll();
            EXPECT_FALSE(first->has_value());
            EXPECT_FALSE(duplicate->has_value());
            work.roomChanges.push_back(apply);
            Stack::capture(complete);
        }
    );
    ASSERT_TRUE(captured);
    EXPECT_GE(
        s.authority->snapshot()
            ->directory->find(id)
            ->image.logicalTick,
        actual.image().logical_tick()
    );
    ASSERT_TRUE(s.until(
        [&] { return first->has_value() && duplicate->has_value(); },
        300ms
    ));
    EXPECT_TRUE(**first)
        << "a forward TickApply is not an owner fence conflict";
    EXPECT_TRUE(**duplicate)
        << "the same durable Prepare must remain idempotent";
    if (**first && **duplicate)
    {
        EXPECT_EQ((***first).deadline, (***duplicate).deadline);
        EXPECT_EQ((***first).source, (***duplicate).source);
        EXPECT_EQ((***first).target, (***duplicate).target);
        EXPECT_EQ((***first).id, (***duplicate).id);
    }
    proxy.release();
    EXPECT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->ownerEpoch == 2;
        }
    ));
    EXPECT_GE(
        s.authority->snapshot()
            ->directory->find(id)
            ->image.logicalTick,
        actual.image().logical_tick()
    );
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    RetiredHistoryIdleDiagnosticKeepsExactHintsBounded
)
{
    Stack s(512);
    s.stopCoordinator();
    ReplyProxy proxy(s.io, s.a->port());
    s.proxyA = proxy.port();
    s.reload();
    constexpr std::size_t rooms = 450;
    const auto owner = s.a->stats().workerId;
    for (std::size_t start = 0; start < rooms; start += 64)
    {
        std::vector<RoomDirectoryCommand> changes;
        for (auto index = start; index < rooms && index < start + 64;
             ++index)
        {
            const RoomIdentity id{1000 + index, 1000 + index};
            auto runtime = service::room::RoomRuntime::create(
                service::room::RoomId{id.room},
                id.incarnation,
                {}
            );
            ASSERT_TRUE(runtime);
            auto packed = rw::packImage(*runtime, 0);
            ASSERT_TRUE(packed);
            RoomWorkerImage image{
                packed->physical_tick(),
                packed->checksum(),
                0,
                packed->opaque(),
                packed->logical_tick()};
            changes.push_back(RoomCreate{id, owner, image});
            changes.push_back(
                RoomRetire{id, owner, 1, 0, packed->fingerprint()}
            );
        }
        s.transact(
            [&](auto& work, auto complete)
            {
                work.meta.set_incarnation_high_water(
                    1000 + std::min(rooms, start + 64) - 1
                );
                for (auto index = start;
                     index < rooms && index < start + 64;
                     ++index)
                {
                    auto* pending = work.meta.add_pending_rooms();
                    pending->set_room_id(1000 + index);
                    pending->set_incarnation(1000 + index);
                    pending->set_created_unix_ms(1700000000000);
                    pending->set_deadline_nanos(
                        std::chrono::duration_cast<
                            std::chrono::nanoseconds>(
                            (s.now() + 10s).time_since_epoch()
                        )
                            .count()
                    );
                }
                Stack::capture(complete);
            }
        );
        s.transact(
            [&](auto& work, auto complete)
            {
                work.roomChanges = changes;
                work.meta.clear_pending_rooms();
                Stack::capture(complete);
            }
        );
    }
    ASSERT_EQ(s.authority->snapshot()->directory->size(), rooms);
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return proxy.hints == rooms &&
                   !s.coordinator->stats().walInflight &&
                   !s.authority->stats().pending;
        },
        4s
    ));
    EXPECT_TRUE(s.authority->snapshot()->roomImages.empty());
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.cacheHintPending &&
                   !stats.cacheHintInflight;
        }
    ));
    const auto reconciliations = s.coordinator->stats()
                                     .cacheReconciliations;
    const auto cpuBefore = std::clock();
    const auto wallBefore = std::chrono::steady_clock::now();
    s.io.restart();
    s.io.run_for(250ms);
    const auto cpuNanos = static_cast<std::uint64_t>(
        (std::clock() - cpuBefore) *
        (1'000'000'000.0 / CLOCKS_PER_SEC)
    );
    const auto wallNanos = std::chrono::duration_cast<
                               std::chrono::nanoseconds>(
                               std::chrono::steady_clock::now() -
                               wallBefore
    )
                               .count();
    RecordProperty("retired_rooms", rooms);
    RecordProperty("idle_cpu_ns", std::to_string(cpuNanos));
    RecordProperty("idle_wall_ns", std::to_string(wallNanos));
    std::cout << "retired_idle rooms=" << rooms
              << " cpu_ns=" << cpuNanos << " wall_ns=" << wallNanos
              << " hints=" << proxy.hints << '\n';
    EXPECT_EQ(proxy.hints, rooms);
    EXPECT_EQ(
        s.coordinator->stats().cacheReconciliations,
        reconciliations
    );
    s.stopCoordinator();
}
TEST(RoomCoordinator, ReclaimsAppliedReceiptsAfterRetirement)
{
    Stack s;
    const auto id = s.manual();
    const auto operation = s.input(id, 1);
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                ->directory->find(id)
                ->receipts.at(operation)
                .applied;
        }
    ));
    const auto binding = s.authority->snapshot()
                             ->core.registry.entries.front()
                             .binding;
    s.transact(
        [id, binding](auto& work, auto complete)
        {
            if (!work.online->leaveRoom(binding))
                throw std::runtime_error("fixture leave failed");
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(RoomRetire{
                id,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(id, route.image)});
            Stack::capture(complete);
        }
    );
    const auto retired = s.authority->snapshot();
    const auto& route = *retired->directory->find(id);
    EXPECT_EQ(route.lifecycle, RoomRouteLifecycle::Retired);
    ASSERT_TRUE(route.receipts.contains(operation));

    s.elapsed += 11000;
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                ->directory->find(id)
                ->receipts.empty();
        }
    ));
    const auto reclaimed = s.authority->snapshot();
    const auto* after = reclaimed->directory->find(id);
    ASSERT_NE(after, nullptr);
    EXPECT_EQ(after->lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_EQ(after->receipts.capacity(), 0u);
    EXPECT_EQ(after->image, route.image);
    EXPECT_EQ(after->ownerEpoch, route.ownerEpoch);
    EXPECT_EQ(
        reclaimed->directory->controlRevision(),
        retired->directory->controlRevision()
    );
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    ControlRevisionIgnoresTickReceiptAndCoreWritesButRetirementReconciles
)
{
    Stack s;
    const auto id = s.manual();
    auto before = s.authority->snapshot();
    const bool sourceA = *RoomClient::nodeOf(
                             before->directory->find(id)->owner
                         ) == "room-a";
    ReplyProxy proxy(s.io, sourceA ? s.a->port() : s.b->port());
    if (sourceA)
        s.proxyA = proxy.port();
    else
        s.proxyB = proxy.port();
    s.reload();
    const auto control = before->directory->controlRevision();
    const auto operation = s.input(id, 1);
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                ->directory->find(id)
                ->receipts.at(operation)
                .applied;
        }
    ));
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    EXPECT_GT(s.authority->snapshot()->revision, control);
    s.transact(
        [](auto& work, auto complete)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            Stack::capture(complete);
        }
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    s.elapsed += 11000;
    s.transact(
        [id](auto& work, auto complete)
        {
            work.roomChanges.push_back(RoomPruneReceipts{id});
            Stack::capture(complete);
        }
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    ASSERT_TRUE(
        s.authority->snapshot()->directory->find(id)->receipts.empty()
    );
    const auto binding = s.authority->snapshot()
                             ->core.registry.entries.front()
                             .binding;
    const auto previousReconciliations = s.coordinator->stats()
                                             .cacheReconciliations;
    s.transact(
        [id, binding](auto& work, auto complete)
        {
            if (!work.online->leaveRoom(binding))
                throw std::runtime_error("fixture leave failed");
            const auto& route = *work.base->directory->find(id);
            work.roomChanges.push_back(RoomRetire{
                id,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(id, route.image)});
            Stack::capture(complete);
        }
    );
    const auto retired = s.authority->snapshot();
    EXPECT_EQ(
        retired->directory->controlRevision(),
        retired->revision
    );
    EXPECT_GT(retired->directory->controlRevision(), control);
    ASSERT_TRUE(s.until(
        [&]
        {
            return proxy.hints == 1 &&
                   !s.coordinator->stats().cacheHintInflight;
        }
    ));
    EXPECT_EQ(
        s.coordinator->stats().cacheReconciliations,
        previousReconciliations + 1
    );
    EXPECT_EQ((sourceA ? s.a : s.b)->stats().activeRoutes, 0);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    FrozenHintReplyCannotResolveNewCommittedRetirementIntent
)
{
    Stack s;
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    ReplyProxy source(s.io, sourceA ? s.a->port() : s.b->port());
    if (sourceA)
        s.proxyA = source.port();
    else
        s.proxyB = source.port();
    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        },
        300ms
    ));
    source.holdNextHint = true;
    auto prepared = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        sourceA ? "room-b" : "room-a",
        s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }
    ));
    ASSERT_TRUE(s.until(
        [&]
        {
            return source.held && s.authority->snapshot()
                                          ->directory->find(id)
                                          ->ownerEpoch == 2;
        },
        300ms
    ));
    ASSERT_TRUE(prepared->has_value());
    ASSERT_TRUE(**prepared);
    EXPECT_EQ(source.hints, 1);
    source.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return source.hints == 2 &&
                   !s.coordinator->stats().cacheHintInflight;
        },
        300ms
    ));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->ownerEpoch,
        2
    );
    EXPECT_EQ((sourceA ? s.a : s.b)->stats().activeRoutes, 0);
    s.stopCoordinator();
}
TEST(
    RoomCoordinator,
    ReloadFencesReadinessAndOldHealthCannotQualifyNewRoute
)
{
    Stack s;
    const auto id = s.manual();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    ASSERT_TRUE(s.until(
        [&]
        {
            return a.probes && b.probes &&
                   s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    a.holdNextProbe = b.holdNextProbe = true;
    ASSERT_TRUE(s.until([&] { return a.held && b.held; }));
    ASSERT_TRUE(s.coordinator->stats().ready);
    const auto previous = s.authority->snapshot()
                              ->directory->find(id)
                              ->image;
    const auto previousOwner = *s.authority->snapshot()
                                    ->directory->find(id);
    const auto executions = a.executions + b.executions;
    s.reload();
    EXPECT_FALSE(s.coordinator->stats().ready);
    EXPECT_EQ(s.coordinator->stats().healthyWorkers, 0);
    a.holdNextProbe = b.holdNextProbe = true;
    a.release();
    b.release();
    const auto input = s.input(id, 1);
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return a.held && b.held; }));
    s.until([] { return false; }, 30ms);
    EXPECT_FALSE(s.coordinator->stats().ready);
    EXPECT_EQ(s.coordinator->stats().healthyWorkers, 0);
    EXPECT_EQ(a.executions + b.executions, executions);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        previous
    );
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(id)
                     ->receipts.at(input)
                     .applied);
    const bool sourceA = *RoomClient::nodeOf(previousOwner.owner) ==
                         "room-a";
    (sourceA ? b : a).release();
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().healthyWorkers == 1; }
    ));
    s.until([] { return false; }, 30ms);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->ownerEpoch,
        previousOwner.ownerEpoch
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->owner,
        previousOwner.owner
    );
    EXPECT_EQ(a.executions + b.executions, executions);
    (sourceA ? a : b).release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2 &&
                   s.authority->snapshot()
                       ->directory->find(id)
                       ->receipts.at(input)
                       .applied;
        }
    ));
    EXPECT_GT(a.executions + b.executions, executions);
    s.stopCoordinator();
}
} // namespace
TEST(
    RoomCoordinator,
    ExpiredCreateReplyLeavesNoPrivateStageAfterWorkerRestart
)
{
    Stack s;
    ReplyProxy pa(s.io, s.a->port()), pb(s.io, s.b->port());
    pa.holdMethod = pb.holdMethod = "room.create";
    pa.holdNext = pb.holdNext = true;
    s.proxyA = pa.port();
    s.proxyB = pb.port();
    s.reload();
    const auto id = s.reserve();
    ASSERT_TRUE(s.until([&] { return bool(pa.held) || bool(pb.held); }
    ));
    ASSERT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    s.elapsed += 11000;
    pa.release();
    pb.release();
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()->meta.pending_rooms_size(
                   ) == 0 &&
                   s.coordinator->stats().inflight == 0;
        }
    ));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id), nullptr);
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    EXPECT_EQ(s.a->stats().cacheBytes + s.b->stats().cacheBytes, 0);
    s.stopCoordinator();
    s.a->stop();
    s.b->stop();
    ASSERT_TRUE(s.until(
        [&] { return s.a->stats().stopped && s.b->stats().stopped; }
    ));
    s.a.reset();
    s.b.reset();
    s.a = s.openWorker("room-a");
    s.b = s.openWorker("room-b");
    EXPECT_EQ(s.a->stats().stages + s.b->stats().stages, 0);
    EXPECT_EQ(s.a->stats().cacheBytes + s.b->stats().cacheBytes, 0);
}

TEST(
    RoomCoordinator,
    CachedWorkPrunesReceiptWithoutAnotherAuthorityRevision
)
{
    Stack s;
    const auto id = s.manual();
    const auto previous = s.authority->snapshot();
    const auto key = s.input(id, 1);
    const auto accepted = s.authority->snapshot();
    const auto changed = accepted->roomChangesSince(previous);
    ASSERT_TRUE(changed);
    ASSERT_EQ(changed->size(), 1U);
    EXPECT_EQ(changed->front(), id);
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    const auto before = s.authority->snapshot();
    EXPECT_FALSE(before->roomChangesSince(previous));
    const auto receipt = before->directory->find(id)->receipts.at(key
    );
    ASSERT_TRUE(receipt.applied);
    const auto control = before->directory->controlRevision();
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    ASSERT_EQ(s.authority->snapshot()->revision, before->revision);
    const auto expires = Authority::Clock::time_point(
        std::chrono::nanoseconds(receipt.expiresAt)
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    expires - s.origin
                )
                    .count() +
                1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.authority->snapshot()
                        ->directory->find(id)
                        ->receipts.contains(key);
        }
    ));
    EXPECT_GT(s.authority->snapshot()->revision, before->revision);
    EXPECT_EQ(
        s.authority->snapshot()->directory->controlRevision(),
        control
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before->directory->find(id)->image
    );
    s.stopCoordinator();
}
TEST(
    RoomCoordinator, CachedWorkRefreshesAProbeWithoutAnExternalCommit
)
{
    Stack s;
    const auto id = s.manual();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    const auto before = *s.authority->snapshot()->directory->find(id);
    const auto configVersion = s.discovery->snapshot()->version();
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    (sourceA ? s.readyA : s.readyB).store(false);
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            const auto* current = view->directory->find(id);
            return current->ownerEpoch > before.ownerEpoch &&
                   RoomClient::nodeOf(current->owner) !=
                       RoomClient::nodeOf(before.owner);
        }
    ));
    EXPECT_EQ(s.discovery->snapshot()->version(), configVersion);
    const auto recovered = *s.authority->snapshot()->directory->find(
        id
    );
    (sourceA ? s.readyA : s.readyB).store(true);
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().healthyWorkers == 2; }
    ));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->owner,
        recovered.owner
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->ownerEpoch,
        recovered.ownerEpoch
    );
    s.stopCoordinator();
}

TEST(RoomCoordinator, CachedEmptyWorkRunsWhenOnlyItsOwnerBecomesReady)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.readyA.store(false);
    s.readyB.store(false);
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return a.probes && b.probes && !stats.healthyWorkers &&
                   !stats.rpcInflight;
        }
    ));
    const auto before = *s.authority->snapshot()->directory->find(id);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            const auto* route = view->directory->find(id);
            return std::any_of(
                route->inbox.begin(),
                route->inbox.end(),
                [](const auto& item) {
                    return item.operation.kind ==
                           RoomIngressKind::Tick;
                }
            );
        }
    ));
    s.coordinator->wake();
    s.until([] { return false; }, 20ms);
    const auto queued = s.authority->snapshot();
    ASSERT_EQ(queued->directory->find(id)->image, before.image);
    ASSERT_FALSE(s.coordinator->stats().healthyWorkers);
    const auto version = s.discovery->snapshot()->version();
    const auto revision = queued->revision;
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    (sourceA ? s.readyA : s.readyB).store(true);
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            const auto* route = view->directory->find(id);
            return route->image.logicalTick >
                   before.image.logicalTick;
        }
    ));
    const auto applied = s.authority->snapshot();
    EXPECT_GT(applied->revision, revision);
    EXPECT_EQ(applied->directory->find(id)->owner, before.owner);
    EXPECT_EQ(
        applied->directory->find(id)->ownerEpoch,
        before.ownerEpoch
    );
    EXPECT_EQ(s.discovery->snapshot()->version(), version);
    s.readyA.store(true);
    s.readyB.store(true);
    s.stopCoordinator();
}

TEST(RoomCoordinator, PublicationRunsTickBeforeTheFirstPollCanBeDue)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    s.coordinatorPoll = 100ms;
    const auto started = Authority::Clock::now();
    const auto earliestPoll = started + s.coordinatorPoll;
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.ready && stats.healthyWorkers == 2 &&
                   !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    s.io.restart();
    s.io.poll();
    ASSERT_LT(Authority::Clock::now(), earliestPoll)
        << "fixture qualification exceeded the original poll window";
    const auto before = s.authority->snapshot()
                            ->directory->find(id)
                            ->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    bool applied = false;
    auto observed = Authority::Clock::now();
    while (observed < earliestPoll)
    {
        s.io.restart();
        s.io.poll();
        observed = Authority::Clock::now();
        applied = s.authority->snapshot()
                      ->directory->find(id)
                      ->image.logicalTick > before;
        if (applied)
            break;
        std::this_thread::sleep_for(100us);
    }
    const auto nanos = [](auto time)
    {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                   time.time_since_epoch()
        )
            .count();
    };
    RecordProperty(
        "coordinator_constructor_before_ns",
        std::to_string(nanos(started))
    );
    RecordProperty(
        "first_poll_earliest_due_ns",
        std::to_string(nanos(earliestPoll))
    );
    RecordProperty(
        "tick_observed_ns",
        std::to_string(nanos(observed))
    );
    RecordProperty(
        "actual_applied_before_poll",
        applied && observed < earliestPoll
    );
    EXPECT_TRUE(applied);
    EXPECT_LT(observed, earliestPoll);
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    OccupiedPublicationSlotKeepsPollingAndRetriesAfterCancel
)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    auto calls = std::make_shared<unsigned>(0);
    auto occupied = s.authority->subscribePublications([calls]
                                                       { ++*calls; });
    ASSERT_TRUE(occupied);
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().ready; })
    );
    const auto before = s.authority->snapshot()
                            ->directory->find(id)
                            ->image.logicalTick;
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->image.logicalTick > before;
        }
    ));
    EXPECT_GT(*calls, 1);
    (*occupied)();
    bool rebound = false;
    ASSERT_TRUE(s.until(
        [&]
        {
            auto probe = s.authority->subscribePublications([] {});
            if (probe)
                (*probe)();
            else
                rebound = probe.error() == Authority::Error::Capacity;
            return rebound;
        }
    ));
    (*occupied)();
    auto stillBound = s.authority->subscribePublications([] {});
    if (stillBound)
        (*stillBound)();
    ASSERT_FALSE(stillBound);
    EXPECT_EQ(stillBound.error(), Authority::Error::Capacity);
    s.stopCoordinator();
    auto available = s.authority->subscribePublications([] {});
    ASSERT_TRUE(available);
    (*available)();
}

TEST(
    RoomCoordinator,
    ReplacementBeforeRecoveryReadyIgnoresTheStoppedGeneration
)
{
    Stack s;
    const auto id = s.manual();
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.authority->snapshot()
                        ->directory->find(id)
                        ->inbox.empty();
        }
    ));
    s.authority->stop();
    ASSERT_TRUE(s.until([&] { return s.authority->stats().stopped; })
    );
    s.authority.reset();
    s.authorityIo = std::make_unique<boost::asio::io_context>();
    s.driveAuthority = false;
    Authority::Config config;
    config.bootId = "same-test-boot";
    config.journal.directory = s.directory / "lobby";
    config.autoTicks = false;
    config.rooms.maxPendingPerRoom = 256;
    config.rooms.maxRooms = 32;
    config.now = [&s] { return s.now(); };
    config.wallNow = [] { return std::int64_t{1700000000}; };
    s.authority = std::make_shared<Authority>(
        s.authorityIo->get_executor(),
        std::move(config)
    );
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().healthyWorkers == 2 &&
                   !s.coordinator->stats().rpcInflight;
        }
    ));
    EXPECT_FALSE(s.authority->stats().ready);
    auto boundBeforeReady = s.authority->subscribePublications([] {});
    if (boundBeforeReady)
        (*boundBeforeReady)();
    ASSERT_FALSE(boundBeforeReady);
    EXPECT_EQ(boundBeforeReady.error(), Authority::Error::Capacity);
    auto stopped = std::move(s.coordinator);
    stopped->stop();
    ASSERT_TRUE(s.until([&] { return stopped->stats().stopped; }));
    EXPECT_FALSE(s.authority->stats().ready);
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().healthyWorkers == 2 &&
                   !s.coordinator->stats().rpcInflight;
        }
    ));
    EXPECT_FALSE(s.authority->stats().ready);
    s.driveAuthority = true;
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto snapshot = s.authority->snapshot();
            return snapshot &&
                   snapshot->directory->find(id)->image.logicalTick >
                       before.image.logicalTick;
        }
    ));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->owner,
        before.owner
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->ownerEpoch,
        before.ownerEpoch
    );
    s.transact([](auto&, auto complete) { Stack::capture(complete); }
    );
    s.until([] { return false; }, 20ms);
    EXPECT_TRUE(stopped->stats().stopped);
    EXPECT_EQ(stopped->stats().rpcInflight, 0);
    EXPECT_EQ(stopped->stats().inflight, 0);
    EXPECT_EQ(stopped->stats().walInflight, 0);
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    UnrelatedWalKeepsReceiptIdentityAndWeakMemoDoesNotRetainIt
)
{
    Stack s;
    const auto id = s.manual();
    const auto key = s.input(id, 1);
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    const auto old = s.authority->snapshot()->directory->weakRecord(id
    );
    const auto receipt = s.authority->snapshot()
                             ->directory->find(id)
                             ->receipts.at(key);
    ASSERT_TRUE(receipt.applied);
    const auto revision = s.authority->snapshot()->revision;
    for (unsigned i = 0; i != 3; ++i)
        s.transact([](auto&, auto complete)
                   { Stack::capture(complete); });
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    const auto current = s.authority->snapshot()
                             ->directory->weakRecord(id);
    EXPECT_FALSE(old.owner_before(current));
    EXPECT_FALSE(current.owner_before(old));
    EXPECT_GT(s.authority->snapshot()->revision, revision);
    const auto expires = Authority::Clock::time_point(
        std::chrono::nanoseconds(receipt.expiresAt)
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    expires - s.origin
                )
                    .count() +
                1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.authority->snapshot()
                        ->directory->find(id)
                        ->receipts.contains(key);
        }
    ));
    EXPECT_TRUE(s.until([&] { return old.expired(); }));
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    ReceiptMemoRechecksMixedExpiryAndRollbackBeforeData
)
{
    Stack s;
    const auto id = s.manual();
    const auto first = s.input(id, 1);
    s.tick(id);
    s.elapsed += 100;
    const auto second = s.input(id, 2);
    s.tick(id);
    const auto pending = s.input(id, 3);
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_TRUE(before.receipts.at(first).applied);
    ASSERT_TRUE(before.receipts.at(second).applied);
    ASSERT_FALSE(before.receipts.at(pending).applied);
    std::int64_t firstExpiry = std::numeric_limits<std::int64_t>::max(
                 ),
                 lastExpiry = 0;
    for (const auto& [key, receipt] : before.receipts)
    {
        (void)key;
        if (receipt.applied)
        {
            firstExpiry = std::min(firstExpiry, receipt.expiresAt);
            lastExpiry = std::max(lastExpiry, receipt.expiresAt);
        }
    }
    ASSERT_LT(firstExpiry, lastExpiry);
    const auto elapsedAt = [&](std::int64_t nanos)
    {
        return std::chrono::duration_cast<std::chrono::milliseconds>(
                   Authority::Clock::time_point(
                       std::chrono::nanoseconds(nanos)
                   ) -
                   s.origin
        )
            .count();
    };
    // A real Create reply retains the sole Control job; no fake work
    // or callback substitutes for that physical loan.
    const auto other = s.reserve(9);
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    s.proxyA = a.port();
    s.proxyB = b.port();
    a.holdMethod = b.holdMethod = "room.create";
    a.holdNext = b.holdNext = true;
    s.reload();
    s.coordinatorInflight = 1;
    s.elapsed = elapsedAt(firstExpiry) + 1;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); })
    );
    const auto revision = s.authority->snapshot()->revision;
    const auto rejections = s.coordinator->stats().rejected;
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    EXPECT_EQ(s.authority->snapshot()->revision, revision);
    EXPECT_TRUE(s.authority->snapshot()
                    ->directory->find(id)
                    ->receipts.contains(first));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before.image
    );
    // Expired entries remain pending Prune while later applied
    // receipts cross their own deadline; pending receipts never
    // trigger pruning.
    s.elapsed = elapsedAt(lastExpiry) + 1;
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    EXPECT_EQ(s.authority->snapshot()->revision, revision);
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(id)
                     ->receipts.at(pending)
                     .applied);
    // Roll back before all applied expiries without any intervening
    // WAL publication. The same record must be reclassified as Data.
    s.elapsed = elapsedAt(firstExpiry) - 1;
    // No Tick was eligible during the expiry observations. Admit a
    // real cutoff only after rollback, while Control remains held.
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->image.logicalTick > before.image.logicalTick;
        }
    ));
    EXPECT_TRUE(bool(a.held) || bool(b.held));
    EXPECT_EQ(
        s.coordinator->stats().rejected,
        rejections
    ) << "Data must advance without timing out the held Control loan";
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(other),
        nullptr
    );
    const auto after = *s.authority->snapshot()->directory->find(id);
    EXPECT_TRUE(after.receipts.contains(first));
    EXPECT_TRUE(after.receipts.contains(second));
    EXPECT_TRUE(after.receipts.at(pending).applied);
    EXPECT_EQ(after.owner, before.owner);
    EXPECT_EQ(after.ownerEpoch, before.ownerEpoch);
    a.release();
    b.release();
    EXPECT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->directory->find(other) !=
                   nullptr;
        }
    ));
    s.stopCoordinator();
}

TEST(RoomCoordinator, PendingTickDoesNotWaitForExpiredReceiptControl)
{
    Stack s;
    const auto id = s.manual();
    const auto expired = s.input(id, 1);
    s.tick(id);
    const auto pending = s.input(id, 2);
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_TRUE(before.receipts.at(expired).applied);
    ASSERT_FALSE(before.receipts.at(pending).applied);
    const auto pendingExpiry = Authority::Clock::time_point(
        std::chrono::nanoseconds(before.receipts.at(pending).expiresAt
        )
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    pendingExpiry - s.origin
                )
                    .count() +
                1;
    const auto other = s.reserve(9);
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    s.proxyA = a.port();
    s.proxyB = b.port();
    a.holdMethod = b.holdMethod = "room.create";
    a.holdNext = b.holdNext = true;
    s.reload();
    s.coordinatorInflight = 1;
    s.coordinatorProbe = 200ms;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); })
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before.image
    );
    ASSERT_FALSE(s.authority->snapshot()
                     ->directory->find(id)
                     ->receipts.at(pending)
                     .applied);
    ASSERT_LT(
        s.authority->snapshot()
            ->directory->find(id)
            ->receipts.at(pending)
            .expiresAt,
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            s.now().time_since_epoch()
        )
            .count()
    );
    const auto rejected = s.coordinator->stats().rejected;
    const auto started = Authority::Clock::now();
    s.authority->requestTick();
    s.coordinator->wake();
    const bool applied = s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->image.logicalTick > before.image.logicalTick;
        },
        s.coordinatorProbe / 2
    );
    const auto observed = Authority::Clock::now();
    RecordProperty(
        "data_applied_while_control_held",
        applied ? "1" : "0"
    );
    RecordProperty(
        "data_progress_nanos",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                observed - started
            )
                .count()
        )
    );
    RecordProperty(
        "control_retry_nanos",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                s.coordinatorProbe
            )
                .count()
        )
    );
    EXPECT_TRUE(applied);
    EXPECT_LT(observed - started, s.coordinatorProbe);
    EXPECT_TRUE(bool(a.held) || bool(b.held));
    EXPECT_EQ(s.coordinator->stats().rejected, rejected)
        << "Data must progress before a Control transport timeout";
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(other),
        nullptr
    );
    const auto progressed = *s.authority->snapshot()->directory->find(
        id
    );
    EXPECT_TRUE(progressed.receipts.contains(expired));
    EXPECT_TRUE(progressed.receipts.contains(pending));
    EXPECT_TRUE(progressed.receipts.at(pending).applied);
    EXPECT_EQ(progressed.owner, before.owner);
    EXPECT_EQ(progressed.ownerEpoch, before.ownerEpoch);
    a.release();
    b.release();
    ASSERT_TRUE(s.until(
        [&] {
            return s.authority->snapshot()->directory->find(other) !=
                   nullptr;
        }
    ));
    EXPECT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return !route->receipts.contains(expired) &&
                   !route->receipts.contains(pending);
        }
    ));
    EXPECT_GT(
        s.authority->snapshot()
            ->directory->find(id)
            ->image.logicalTick,
        before.image.logicalTick
    );
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    ValidatedCreateGetsNextControlTurnBeforeOlderAdmin
)
{
    Stack s;
    const auto first = s.manual(7, 1);
    const auto second = s.manual(8, 2);
    s.stopCoordinator();
    const auto creating = s.reserve(9);
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdMethod = b.holdMethod = "room.create";
    a.holdNext = b.holdNext = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); })
    );

    const auto migrate = [&](RoomIdentity id, auto complete)
    {
        const auto image = s.authority->snapshot();
        const auto* route = image->directory->find(id);
        const std::string target = RoomClient::nodeOf(route->owner) ==
                                           "room-a"
                                       ? "room-b"
                                       : "room-a";
        return s.coordinator->startMigration(
            id,
            route->ownerEpoch,
            1,
            target,
            s.now() + 1s,
            std::move(complete)
        );
    };

    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    ASSERT_TRUE(migrate(first, [](auto) {}));
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_EQ(s.coordinator->stats().walInflight, 1U);

    struct Result
    {
        std::optional<std::expected<RoomHandoff, arena::rpc::Status>>
            migrated;
        bool roomPublished{false};
    };
    auto result = std::make_shared<Result>();
    ASSERT_TRUE(migrate(
        second,
        [&s, creating, result](auto reply)
        {
            result->roomPublished = s.authority->snapshot()
                                        ->directory->find(creating) !=
                                    nullptr;
            result->migrated.emplace(std::move(reply));
        }
    ));
    ASSERT_TRUE(s.until(
        [&]
        { return s.coordinator->stats().queuedControlActions == 1; }
    ));
    a.release();
    b.release();
    ASSERT_TRUE(s.until(
        [&]
        { return s.coordinator->stats().queuedControlActions == 2; }
    ));
    EXPECT_FALSE(s.authority->snapshot()->directory->find(creating));
    pause.release();
    ASSERT_TRUE(s.until([&] { return result->migrated.has_value(); })
    );
    ASSERT_TRUE(*result->migrated);
    EXPECT_TRUE(result->roomPublished);
}

namespace
{
enum class ProjectionCase
{
    Ready,
    LateReady,
    FirstCutoff
};

void exercisePriorityApply(
    std::size_t batch, ProjectionCase scenario = ProjectionCase::Ready
)
{
    Stack s(32, authorityCodecMaxBytes, 32, batch == 1 ? 1 : 4);
    const auto ordinary = s.manual(7, 1);
    const auto admin = s.manual(9, 3);
    RoomIdentity priority;
    if (scenario == ProjectionCase::FirstCutoff)
    {
        priority = s.reserve(8);
        ASSERT_TRUE(s.until(
            [&] {
                return s.authority->snapshot()->directory->find(
                    priority
                );
            }
        ));
        s.join(priority, 2);
    }
    else
        priority = s.manual(8, 2);
    s.stopCoordinator();
    const auto acceptReady = [&]
    {
        s.transact(
            [priority](auto& work, auto complete)
            {
                const auto& entries = work.base->core.registry
                                          .entries;
                const auto entry = std::find_if(
                    entries.begin(),
                    entries.end(),
                    [](const auto& value)
                    { return value.snapshot.playerId.value() == 2; }
                );
                if (entry == entries.end())
                    throw std::runtime_error(
                        "missing Ready test session"
                    );
                const auto& session = entry->snapshot;
                service::room::RuntimeCommand command;
                command
                    .kind = service::room::RuntimeCommandKind::Ready;
                command.caller = service::room::RuntimeAuthorization{
                    {session.playerId,
                     session.sessionId,
                     session.roomEpoch},
                    session.epoch,
                    session.connectionId,
                    true};
                command.incarnation = priority.incarnation;
                command.ready = true;
                const auto encoded = rw::encodeCommand(command);
                if (!encoded)
                    throw std::runtime_error(
                        "Ready test encoding failed"
                    );
                const auto* route = work.base->directory->find(
                    priority
                );
                work.roomChanges.push_back(RoomAccept{
                    priority,
                    route->ownerEpoch,
                    {"ready/2", RoomIngressKind::Ready, 0, *encoded}}
                );
                Stack::capture(complete);
            }
        );
    };
    if (scenario == ProjectionCase::Ready)
        acceptReady();

    s.elapsed += 50;
    s.authority->requestTick();
    const auto hasCutoff = [&](RoomIdentity id)
    {
        const auto* route = s.authority->snapshot()->directory->find(
            id
        );
        return !route->inbox.empty() &&
               route->inbox.back().operation.kind ==
                   RoomIngressKind::Tick;
    };
    ASSERT_TRUE(s.until(
        [&] { return hasCutoff(ordinary) && hasCutoff(priority); }
    ));

    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdMethod = b.holdMethod = "room.execute";
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorBatch = 1;
    s.coordinatorBatchOverride = batch;
    s.openCoordinator();
    auto held = [&](RoomIdentity id, bool send = false)
    {
        for (auto* proxy : {&a, &b})
            for (auto it = proxy->heldMatching.begin();
                 it != proxy->heldMatching.end();
                 ++it)
            {
                const auto peer = *it;
                arena::rpc::Response envelope;
                arena::room::ExecuteReply reply;
                if (envelope.ParseFromString(peer->response) &&
                    envelope.status() == arena::rpc::OK &&
                    reply.ParseFromString(envelope.payload()) &&
                    reply.image().room_id() == id.room &&
                    reply.image().incarnation() == id.incarnation)
                {
                    if (send)
                    {
                        proxy->heldMatching.erase(it);
                        peer->send();
                    }
                    return peer;
                }
            }
        return decltype(a.heldMatching)::value_type{};
    };
    ASSERT_TRUE(s.until(
        [&] { return bool(held(ordinary)) && bool(held(priority)); }
    ));
    if (scenario == ProjectionCase::LateReady)
        acceptReady();
    const auto before = s.authority->snapshot();
    const auto oldTick = before->directory->find(ordinary)
                             ->image.logicalTick;
    const auto oldPriorityTick = before->directory->find(priority)
                                     ->image.logicalTick;
    const auto* adminRoute = before->directory->find(admin);
    const std::string target = RoomClient::nodeOf(adminRoute->owner
                               ) == "room-a"
                                   ? "room-b"
                                   : "room-a";
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    ASSERT_TRUE(s.coordinator->startMigration(
        admin,
        adminRoute->ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [](auto) {}
    ));
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_EQ(s.coordinator->stats().walInflight, 1U);

    ASSERT_TRUE(held(ordinary, true));
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().queuedDataActions == 1; }
    ));
    ASSERT_TRUE(held(priority, true));
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().queuedDataActions == 2; }
    ));

    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    if (batch == 1)
    {
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        const auto middle = s.authority->snapshot();
        const auto* route = middle->directory->find(priority);
        if (scenario == ProjectionCase::FirstCutoff)
        {
            ASSERT_EQ(oldPriorityTick, 0u);
            EXPECT_EQ(route->image.logicalTick, 1u);
            const auto image = middle->roomImages.at(priority);
            ASSERT_EQ(image->actor.players.size(), 1u);
            EXPECT_EQ(
                image->actor.players.front().member.playerId.value(),
                2u
            );
        }
        else
        {
            EXPECT_EQ(
                route->receipts.at("ready/2").applied,
                scenario == ProjectionCase::Ready
            );
            EXPECT_GT(route->image.logicalTick, oldPriorityTick);
        }
        EXPECT_EQ(
            middle->directory->find(ordinary)->image.logicalTick,
            oldTick
        );
    }
    else
    {
        EXPECT_EQ(s.coordinator->stats().walInflight, 1U);
        EXPECT_EQ(s.coordinator->stats().queuedDataActions, 0U);
    }

    pause.release();
    a.holdAllMatching = b.holdAllMatching = false;
    if (scenario == ProjectionCase::LateReady)
    {
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto snap = s.authority->snapshot();
                return snap->directory->find(ordinary)
                               ->image.logicalTick > oldTick &&
                       snap->directory->find(priority)
                               ->image.logicalTick > oldPriorityTick;
            }
        ));
        s.elapsed += 50;
        s.authority->requestTick();
    }
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            const auto* route = current->directory->find(priority);
            return (scenario == ProjectionCase::FirstCutoff
                        ? route->image.logicalTick > oldPriorityTick
                        : route->receipts.at("ready/2").applied) &&
                   current->directory->find(ordinary)
                           ->image.logicalTick > oldTick;
        }
    ));
}
} // namespace

TEST(
    RoomCoordinator,
    BlockedControlAllowsOneDataBatchBeforeTakingItsTurn
)
{
    Stack s;
    const auto first = s.manual(7, 1);
    const auto bypassed = s.manual(8, 2);
    const auto remaining = s.manual(9, 3);
    const auto admin = s.manual(10, 4);
    s.stopCoordinator();
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto snapshot = s.authority->snapshot();
            for (const auto id : {first, bypassed, remaining})
            {
                const auto* route = snapshot->directory->find(id);
                if (route->inbox.empty() ||
                    route->inbox.back().operation.kind !=
                        RoomIngressKind::Tick)
                    return false;
            }
            return true;
        }
    ));
    const auto before = s.authority->snapshot();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorBatch = 1;
    s.coordinatorBatchOverride = 1;
    s.openCoordinator();
    auto held = [&](RoomIdentity id, bool send = false)
    {
        for (auto* proxy : {&a, &b})
            for (auto it = proxy->heldMatching.begin();
                 it != proxy->heldMatching.end();
                 ++it)
            {
                auto peer = *it;
                arena::rpc::Response response;
                arena::room::ExecuteReply reply;
                if (!response.ParseFromString(peer->response) ||
                    response.status() != arena::rpc::OK ||
                    !reply.ParseFromString(response.payload()) ||
                    reply.image().room_id() != id.room ||
                    reply.image().incarnation() != id.incarnation)
                    continue;
                if (send)
                {
                    proxy->heldMatching.erase(it);
                    peer->send();
                }
                return true;
            }
        return false;
    };
    ASSERT_TRUE(s.until(
        [&]
        { return held(first) && held(bypassed) && held(remaining); }
    ));
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    ASSERT_TRUE(held(first, true));
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_EQ(s.coordinator->stats().walInflight, 1u);
    const auto* adminRoute = before->directory->find(admin);
    const std::string target = RoomClient::nodeOf(adminRoute->owner
                               ) == "room-a"
                                   ? "room-b"
                                   : "room-a";
    ASSERT_TRUE(s.coordinator->startMigration(
        admin,
        adminRoute->ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [](auto) {}
    ));
    ASSERT_TRUE(s.until(
        [&]
        { return s.coordinator->stats().queuedControlActions == 1; }
    ));
    ASSERT_TRUE(held(bypassed, true));
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().walInflight == 2; },
        500ms
    ));
    EXPECT_EQ(s.authority->snapshot(), before);

    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_TRUE(held(remaining, true));
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto co = s.coordinator->stats();
            return co.walInflight == 1 && co.queuedDataActions == 1 &&
                   co.queuedControlActions == 1;
        }
    ));
    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    const auto afterData = s.authority->snapshot();
    EXPECT_EQ(afterData->revision, before->revision + 2);
    for (auto id : {first, bypassed})
        EXPECT_GT(
            afterData->directory->find(id)->image.logicalTick,
            before->directory->find(id)->image.logicalTick
        );
    EXPECT_EQ(
        afterData->directory->find(remaining)->image,
        before->directory->find(remaining)->image
    );
    EXPECT_FALSE(afterData->directory->find(admin)->handoff);

    pause.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                ->directory->find(admin)
                ->handoff.has_value();
        }
    ));
}

TEST(RoomCoordinator, DisjointApplyQueuesBehindCreateBeforeItsAck)
{
    Stack s;
    const auto applying = s.manual(7, 1);
    s.stopCoordinator();
    const auto creating = s.reserve(8);
    const auto input = s.input(applying, 1);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(applying);
            return !route->inbox.empty() &&
                   route->inbox.back().operation.kind ==
                       RoomIngressKind::Tick;
        }
    ));
    const auto before = s.authority->snapshot();
    ASSERT_FALSE(before->directory->find(creating));
    ASSERT_FALSE(
        before->directory->find(applying)->receipts.at(input).applied
    );

    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return lobbySyncEntered.load() &&
                   a.heldMatching.size() + b.heldMatching.size() == 1;
        }
    ));
    ASSERT_EQ(s.coordinator->stats().walInflight, 1u);
    EXPECT_EQ(s.authority->snapshot(), before);

    auto* proxy = a.heldMatching.empty() ? &b : &a;
    auto peer = std::move(proxy->heldMatching.front());
    proxy->heldMatching.erase(proxy->heldMatching.begin());
    arena::rpc::Response response;
    arena::room::ExecuteReply execution;
    ASSERT_TRUE(response.ParseFromString(peer->response));
    ASSERT_EQ(response.status(), arena::rpc::OK);
    ASSERT_TRUE(execution.ParseFromString(response.payload()));
    ASSERT_EQ(execution.image().room_id(), applying.room);
    peer->send();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto co = s.coordinator->stats();
            return co.walInflight == 2 && co.queuedDataActions == 0;
        },
        500ms
    ));
    EXPECT_EQ(s.authority->snapshot(), before);

    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    const auto created = s.authority->snapshot();
    EXPECT_EQ(created->revision, before->revision + 1);
    ASSERT_TRUE(created->directory->find(creating));
    EXPECT_EQ(
        created->directory->find(applying)->image,
        before->directory->find(applying)->image
    );
    EXPECT_FALSE(
        created->directory->find(applying)->receipts.at(input).applied
    );

    pause.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            return current->directory->find(applying)
                       ->receipts.at(input)
                       .applied &&
                   s.coordinator->stats().walInflight == 0;
        }
    ));
    const auto result = s.authority->snapshot();
    EXPECT_EQ(result->revision, created->revision + 1);
    EXPECT_EQ(
        result->directory->find(applying)->image.logicalTick,
        before->directory->find(applying)->image.logicalTick + 1
    );
    EXPECT_TRUE(result->directory->find(creating));
}

TEST(RoomCoordinator, FirstRosterApplyGetsNextDataTurnBeforeOlderTick)
{
    exercisePriorityApply(1, ProjectionCase::FirstCutoff);
}

TEST(RoomCoordinator, ReadyApplyGetsNextDataTurnBeforeOlderTick)
{
    exercisePriorityApply(1);
}
TEST(
    RoomCoordinator, ReadyApplySharesOneFullDataBatchWithOrdinaryTick
)
{
    exercisePriorityApply(2);
}
TEST(RoomCoordinator, PendingReadyAdvancesAnAlreadyDispatchedCutoff)
{
    exercisePriorityApply(1, ProjectionCase::LateReady);
}

namespace
{
void exerciseQueuedPruneAfterRealApplyAck(bool changeHandoff)
{
    Stack s;
    const auto id = s.manual();
    const auto expired = s.input(id, 1);
    s.tick(id);
    s.elapsed += 100;
    const auto fresh = s.input(id, 2);
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_TRUE(before.receipts.at(expired).applied);
    ASSERT_FALSE(before.receipts.at(fresh).applied);
    const auto expires = Authority::Clock::time_point(
        std::chrono::nanoseconds(before.receipts.at(expired).expiresAt
        )
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    expires - s.origin
                )
                    .count() -
                1;
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdMethod = b.holdMethod = "room.execute";
    a.holdNext = b.holdNext = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorProbe = 1000ms;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().ready; })
    );
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); })
    );
    const auto planned = *s.authority->snapshot()->directory->find(id
    );
    ASSERT_EQ(planned.image, before.image);
    ASSERT_TRUE(planned.receipts.contains(expired));
    ASSERT_FALSE(planned.receipts.at(fresh).applied);
    const auto rejected = s.coordinator->stats().rejected;
    // Release a real calculated Data reply only after arming the
    // exact Lobby inode. The Apply reaches fdatasync but cannot
    // publish its image yet.
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    a.release();
    b.release();
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(id)->image,
        before.image
    );
    s.elapsed += 2;
    ASSERT_LT(
        before.receipts.at(expired).expiresAt,
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            s.now().time_since_epoch()
        )
            .count()
    );
    ASSERT_GT(
        before.receipts.at(fresh).expiresAt,
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            s.now().time_since_epoch()
        )
            .count()
    );
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.inflight == 2 && stats.rpcInflight == 0 &&
                   stats.walInflight == 1;
        }
    ));
    // One Data loan owns the blocked Apply and one Control loan owns
    // the Prune captured from the preceding image. Neither is a fake
    // callback.
    auto intervening = std::make_shared<std::optional<Commit>>();
    const auto next = s.authority->submit(
        [id,
         before,
         changeHandoff,
         target = before.owner == s.a->stats().workerId
                      ? s.b->stats().workerId
                      : s.a->stats().workerId](
            auto& work,
            auto complete
        )
        {
            if (changeHandoff)
            {
                work.roomChanges.push_back(RoomPrepare{
                    id,
                    before.ownerEpoch,
                    before.migrationWatermark + 1,
                    target,
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch() + 8s
                    )
                        .count()});
            }
            else
            {
                const auto session = std::find_if(
                    work.base->core.registry.entries.begin(),
                    work.base->core.registry.entries.end(),
                    [](const auto& entry)
                    { return entry.snapshot.playerId.value() == 1; }
                );
                if (session == work.base->core.registry.entries.end())
                    throw std::runtime_error(
                        "pending input session missing"
                    );
                const auto& current = session->snapshot;
                service::room::RuntimeCommand command;
                command
                    .kind = service::room::RuntimeCommandKind::Input;
                command.caller = service::room::RuntimeAuthorization{
                    {current.playerId,
                     current.sessionId,
                     current.roomEpoch},
                    current.epoch,
                    current.connectionId,
                    true};
                command.incarnation = id.incarnation;
                command.sequence = 3;
                command.dx = 1;
                const auto encoded = rw::encodeCommand(command);
                if (!encoded)
                    throw std::runtime_error(
                        "pending input encoding failed"
                    );
                work.roomChanges.push_back(RoomAccept{
                    id,
                    before.ownerEpoch,
                    {"input/3", RoomIngressKind::Input, 0, *encoded}}
                );
            }
            Stack::capture(complete);
        },
        s.now() + 3s,
        [intervening](auto result)
        { intervening->emplace(std::move(result)); }
    );
    ASSERT_TRUE(next);
    pause.release();
    ASSERT_TRUE(s.until([&] { return intervening->has_value(); }));
    ASSERT_TRUE(**intervening);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            const auto* route = current->directory->find(id);
            return route->image.logicalTick >
                       before.image.logicalTick &&
                   (changeHandoff
                        ? s.coordinator->stats().rejected > rejected
                        : !route->receipts.contains(expired));
        }
    ));
    const auto after = *s.authority->snapshot()->directory->find(id);
    EXPECT_NE(after.image, before.image);
    EXPECT_TRUE(after.receipts.at(fresh).applied);
    EXPECT_EQ(
        after.receipts.at(fresh).expiresAt,
        before.receipts.at(fresh).expiresAt
    );
    EXPECT_EQ(
        s.authority->snapshot()
            ->roomImages.at(id)
            ->actor.players.front()
            .sequence,
        2U
    );
    if (changeHandoff)
    {
        ASSERT_TRUE(after.handoff);
        EXPECT_EQ(
            after.handoff->phase,
            RoomMigrationPhase::Preparing
        );
        EXPECT_EQ(after.owner, before.owner);
        EXPECT_EQ(after.ownerEpoch, before.ownerEpoch);
        EXPECT_TRUE(after.receipts.contains(expired));
        EXPECT_EQ(s.coordinator->stats().rejected, rejected + 1);
    }
    else
    {
        EXPECT_FALSE(after.receipts.contains(expired));
        ASSERT_TRUE(after.receipts.contains("input/3"));
        EXPECT_FALSE(after.receipts.at("input/3").applied);
        EXPECT_GT(
            after.receipts.at("input/3").expiresAt,
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                s.now().time_since_epoch()
            )
                .count()
        );
        EXPECT_EQ(after.owner, before.owner);
        EXPECT_EQ(after.ownerEpoch, before.ownerEpoch);
        EXPECT_EQ(after.handoff, before.handoff);
        EXPECT_EQ(
            s.coordinator->stats().rejected,
            rejected
        ) << "An image-only advance must not reject the queued Prune";
    }
}
} // namespace

TEST(RoomCoordinator, QueuedPruneUsesCurrentReceiptsAfterRealApplyAck)
{
    exerciseQueuedPruneAfterRealApplyAck(false);
}

TEST(RoomCoordinator, QueuedPruneStillRejectsAnInterveningHandoff)
{
    exerciseQueuedPruneAfterRealApplyAck(true);
}

namespace
{
/** @brief Uses actual Data replies and an inode-scoped WAL pause; no
 * completion or indexed job is manufactured by the fixture. */
void exerciseActionLaneRetention(bool stopWithFullControl)
{
    Stack s;
    const auto first = s.manual(7, 1);
    const auto second = s.manual(8, 2);
    const auto adminRoom = s.manual(9, 3);
    s.input(first, 1, 1);
    s.tick(first);
    s.elapsed += 100;
    const auto firstPending = s.input(first, 2, 1);
    const auto secondPending = s.input(second, 1, 2);
    s.stopCoordinator();
    const auto initial = s.authority->snapshot();
    const auto beforeFirst = *initial->directory->find(first);
    const auto beforeSecond = *initial->directory->find(second);
    const auto beforeAdmin = *initial->directory->find(adminRoom);
    std::optional<std::pair<std::string, std::int64_t>> oldest;
    for (const auto& [key, receipt] : beforeFirst.receipts)
        if (receipt.applied &&
            (!oldest || receipt.expiresAt < oldest->second))
            oldest = std::pair{key, receipt.expiresAt};
    ASSERT_TRUE(oldest.has_value());
    const auto expired = oldest->first;
    ASSERT_TRUE(beforeFirst.receipts.at("input/1").applied);
    const auto expires = Authority::Clock::time_point(
        std::chrono::nanoseconds(
            beforeFirst.receipts.at(expired).expiresAt
        )
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    expires - s.origin
                )
                    .count() -
                1;
    const auto preCross = std::chrono::duration_cast<
                              std::chrono::nanoseconds>(
                              s.now().time_since_epoch()
    )
                              .count();
    // Before crossing only the earliest room7 receipt, no room may
    // prune.
    for (const auto id : {first, second, adminRoom})
        for (const auto& [key, receipt] :
             initial->directory->find(id)->receipts)
            if (receipt.applied)
                ASSERT_GT(receipt.expiresAt, preCross)
                    << "unexpected pre-cross expiry room=" << id.room
                    << " key=" << key;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            const auto pendingTick = [&](RoomIdentity id)
            {
                const auto* route = current->directory->find(id);
                return std::any_of(
                    route->inbox.begin(),
                    route->inbox.end(),
                    [](const auto& input) {
                        return input.operation.kind ==
                               RoomIngressKind::Tick;
                    }
                );
            };
            return pendingTick(first) && pendingTick(second);
        }
    ));
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorInflight = 1;
    s.coordinatorBatch = 1;
    s.coordinatorProbe = 1000ms;
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        { return a.heldMatching.size() + b.heldMatching.size() == 2; }
    ));
    // Two real successful Execute replies are held. Aggregate
    // inflight also includes unrelated probe/hint owner posts; it is
    // not Data-only.
    ASSERT_EQ(s.coordinator->stats().queuedDataActions, 0U);
    ASSERT_EQ(s.coordinator->stats().queuedControlActions, 0U);
    const auto rejected = s.coordinator->stats().rejected;
    using AdminResult = std::
        expected<RoomHandoff, arena::rpc::Status>;
    struct CompletionState
    {
        unsigned calls{0};
        std::optional<AdminResult> result;
    };
    auto admin = std::make_shared<CompletionState>();
    const std::string target = *RoomClient::nodeOf(beforeAdmin.owner
                               ) == "room-a"
                                   ? "room-b"
                                   : "room-a";
    const auto startAdmin =
        [&](const std::shared_ptr<CompletionState>& result)
    {
        return s.coordinator->startMigration(
            adminRoom,
            beforeAdmin.ownerEpoch,
            1,
            target,
            s.now() + 1s,
            [result](auto reply)
            {
                ++result->calls;
                result->result.emplace(std::move(reply));
            }
        );
    };
    const auto releaseRoom = [&](RoomIdentity id)
    {
        for (auto* proxy : {&a, &b})
            for (auto it = proxy->heldMatching.begin();
                 it != proxy->heldMatching.end();
                 ++it)
            {
                arena::rpc::Response response;
                arena::room::ExecuteReply reply;
                if (!response.ParseFromString((*it)->response) ||
                    !reply.ParseFromString(response.payload()))
                    throw std::runtime_error(
                        "real held Execute reply malformed"
                    );
                if (reply.image().room_id() == id.room &&
                    reply.image().incarnation() == id.incarnation)
                {
                    auto peer = std::move(*it);
                    proxy->heldMatching.erase(it);
                    peer->send();
                    return true;
                }
            }
        return false;
    };
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    if (stopWithFullControl)
    {
        ASSERT_TRUE(releaseRoom(first));
    }
    else
    {
        ASSERT_TRUE(startAdmin(admin));
    }
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_EQ(s.coordinator->stats().walInflight, 1U);
    ASSERT_EQ(s.coordinator->stats().queuedControlActions, 0U);
    if (!stopWithFullControl)
    {
        ASSERT_EQ(s.coordinator->stats().migrations, 1U);
        ASSERT_EQ(admin->calls, 0U);
    }
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(first)->image,
        beforeFirst.image
    );
    ASSERT_EQ(
        s.authority->snapshot()->directory->find(second)->image,
        beforeSecond.image
    );
    s.elapsed += 2;
    const auto crossedNow = std::chrono::duration_cast<
                                std::chrono::nanoseconds>(
                                s.now().time_since_epoch()
    )
                                .count();
    ASSERT_LE(beforeFirst.receipts.at(expired).expiresAt, crossedNow);
    for (const auto id : {second, adminRoom})
        for (const auto& [key, receipt] :
             initial->directory->find(id)->receipts)
            if (receipt.applied)
                ASSERT_GT(receipt.expiresAt, crossedNow)
                    << "competing Prune room=" << id.room
                    << " key=" << key;
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        { return s.coordinator->stats().queuedControlActions == 1; }
    ));
    if (!stopWithFullControl)
    {
        ASSERT_TRUE(releaseRoom(first));
        ASSERT_TRUE(s.until(
            [&]
            { return s.coordinator->stats().queuedDataActions == 1; }
        ));
    }
    ASSERT_TRUE(releaseRoom(second));
    const auto wantedData = stopWithFullControl ? 1U : 2U;
    const bool retained = s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return (stats.queuedDataActions == wantedData &&
                    stats.queuedControlActions == 1 &&
                    stats.rpcInflight == 0) ||
                   stats.rejected > rejected;
        }
    );
    const auto retainedStats = s.coordinator->stats();
    EXPECT_EQ(
        retainedStats.rejected,
        rejected
    ) << "A completed real Data loan must retain its own lane credit";
    ASSERT_TRUE(
        retained && retainedStats.queuedDataActions == wantedData &&
        retainedStats.queuedControlActions == 1 &&
        retainedStats.rpcInflight == 0
    ) << "queuedData="
      << retainedStats.queuedDataActions
      << " queuedControl=" << retainedStats.queuedControlActions
      << " rejected=" << retainedStats.rejected;
    if (!stopWithFullControl)
    {
        EXPECT_EQ(
            s.coordinator->stats().queuedDataActions +
                s.coordinator->stats().queuedControlActions,
            3U
        ) << "Real Data2I and ControlI completions exceed the old "
             "shared2I queue";
        EXPECT_EQ(s.coordinator->stats().migrations, 1U);
        EXPECT_EQ(admin->calls, 0U);
        a.holdAllMatching = b.holdAllMatching = false;
        // Room7 Data is first. Its queued same-room Prune cannot use
        // the free slot until this Apply's real WAL ACK is delivered.
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        EXPECT_EQ(s.coordinator->stats().queuedDataActions, 1U);
        EXPECT_EQ(s.coordinator->stats().queuedControlActions, 1U);
        ASSERT_TRUE(admin->result.has_value());
        ASSERT_TRUE(*admin->result);
        ASSERT_EQ(admin->calls, 1U);
        const auto prepared = s.authority->snapshot()
                                  ->directory->find(adminRoom);
        ASSERT_TRUE(prepared->handoff.has_value());
        EXPECT_EQ(prepared->handoff->id, 1U);
        EXPECT_EQ(
            prepared->handoff->phase,
            RoomMigrationPhase::Preparing
        );
        EXPECT_EQ(prepared->owner, beforeAdmin.owner);
        EXPECT_EQ(prepared->ownerEpoch, beforeAdmin.ownerEpoch);
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.queuedDataActions == 0 &&
                       stats.queuedControlActions == 0 &&
                       stats.walInflight == 2;
            }
        ));
        EXPECT_EQ(s.authority->stats().pending, 2U);
        const auto afterFirstData = s.authority->snapshot();
        const auto appliedCount = [&](const auto& current)
        {
            return unsigned(current->directory->find(first)
                                ->receipts.at(firstPending)
                                .applied) +
                   unsigned(current->directory->find(second)
                                ->receipts.at(secondPending)
                                .applied);
        };
        EXPECT_EQ(appliedCount(afterFirstData), 1U);
        EXPECT_TRUE(afterFirstData->directory->find(first)
                        ->receipts.contains(expired));
        // Pure Prune7 and disjoint Data8 now occupy both slots and
        // may share one Authority transaction. Neither is visible
        // before that transaction's actual WAL ACK.
        EXPECT_TRUE(afterFirstData->directory->find(first)
                        ->receipts.at(firstPending)
                        .applied);
        EXPECT_FALSE(afterFirstData->directory->find(second)
                         ->receipts.at(secondPending)
                         .applied);
        pause.release();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto current = s.authority->snapshot();
                return admin->result.has_value() &&
                       current->directory->find(first)
                           ->receipts.at(firstPending)
                           .applied &&
                       current->directory->find(second)
                           ->receipts.at(secondPending)
                           .applied &&
                       !current->directory->find(first)
                            ->receipts.contains(expired);
            }
        ));
        ASSERT_TRUE(*admin->result);
        EXPECT_EQ(admin->calls, 1U);
        EXPECT_EQ(
            s.authority->snapshot()
                ->roomImages.at(first)
                ->actor.players.front()
                .sequence,
            2U
        );
        EXPECT_EQ(
            s.authority->snapshot()
                ->roomImages.at(second)
                ->actor.players.front()
                .sequence,
            1U
        );
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    }
    else
    {
        // Token0 Admin has its own caller admission budget, but no
        // reserved Control action slot. A full Control queue must
        // report OVERLOADED.
        ASSERT_TRUE(startAdmin(admin));
        ASSERT_TRUE(s.until([&] { return admin->result.has_value(); })
        );
        ASSERT_FALSE(*admin->result);
        EXPECT_EQ(admin->result->error(), arena::rpc::OVERLOADED);
        EXPECT_EQ(admin->calls, 1U);
        EXPECT_EQ(s.coordinator->stats().migrations, 0U);
        auto secondAdmin = std::make_shared<CompletionState>();
        ASSERT_TRUE(startAdmin(secondAdmin));
        ASSERT_TRUE(
            s.until([&] { return secondAdmin->result.has_value(); })
        );
        ASSERT_FALSE(*secondAdmin->result);
        EXPECT_EQ(
            secondAdmin->result->error(),
            arena::rpc::OVERLOADED
        );
        EXPECT_EQ(secondAdmin->calls, 1U);
        s.coordinator->stop();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.queuedDataActions == 0 &&
                       stats.queuedControlActions == 0;
            }
        ));
        EXPECT_TRUE(s.coordinator->stats().stopping);
        EXPECT_FALSE(s.coordinator->stats().stopped);
        EXPECT_EQ(s.coordinator->stats().walInflight, 1U);
        EXPECT_EQ(s.coordinator->stats().migrations, 0U);
        pause.release();
        ASSERT_TRUE(
            s.until([&] { return s.coordinator->stats().stopped; })
        );
        const auto stopped = s.coordinator->stats();
        EXPECT_EQ(stopped.inflight, 0U);
        EXPECT_EQ(stopped.rpcInflight, 0U);
        EXPECT_EQ(stopped.walInflight, 0U);
        EXPECT_EQ(stopped.queuedDataActions, 0U);
        EXPECT_EQ(stopped.queuedControlActions, 0U);
        EXPECT_EQ(admin->calls, 1U);
        EXPECT_EQ(secondAdmin->calls, 1U);
    }
}
} // namespace

TEST(
    RoomCoordinator,
    IndependentActionLanesRetainBothDataLoansBehindAdminWal
)
{
    exerciseActionLaneRetention(false);
}

TEST(
    RoomCoordinator,
    FullControlActionsRejectAdminOnceAndStopDrainsBothLanes
)
{
    exerciseActionLaneRetention(true);
}

namespace
{
enum class SubmitWindowScenario
{
    Drain,
    Stop,
    RejectSecond,
    SameRoomPrune,
    IndependentPrune
};
void exerciseRealSubmitWindow(SubmitWindowScenario scenario)
{
    Stack s;
    const auto first = s.manual(7, 1), second = s.manual(8, 2);
    const bool
        independentPrune = scenario ==
                           SubmitWindowScenario::IndependentPrune;
    const auto
        third = scenario == SubmitWindowScenario::RejectSecond ||
                        independentPrune
                    ? RoomIdentity{}
                    : s.manual(9, 3);
    s.stopCoordinator();
    const auto firstInput = s.input(first, 1, 1);
    const auto secondInput = s.input(second, 1, 2);
    const auto thirdInput = third.room ? s.input(third, 1, 3)
                                       : std::string{};
    const auto earliestAppliedReceipt = [&](RoomIdentity id)
    {
        const auto snapshot = s.authority->snapshot();
        const auto* route = snapshot->directory->find(id);
        std::pair<std::int64_t, std::string> earliest{INT64_MAX, {}};
        for (const auto& [key, receipt] : route->receipts)
            if (receipt.applied && receipt.expiresAt < earliest.first)
                earliest = {receipt.expiresAt, key};
        return earliest;
    };
    const auto elapsedAt = [&](std::int64_t expiry)
    {
        return std::chrono::duration_cast<std::chrono::milliseconds>(
                   Authority::Clock::time_point(
                       std::chrono::nanoseconds(expiry)
                   ) -
                   s.origin
        )
            .count();
    };
    std::string expired, independentExpired;
    std::int64_t independentExpiry = 0;
    if (scenario == SubmitWindowScenario::SameRoomPrune ||
        independentPrune)
    {
        auto [expiry, key] = earliestAppliedReceipt(first);
        ASSERT_FALSE(key.empty());
        expired = std::move(key);
        if (independentPrune)
        {
            auto [otherExpiry, otherKey] = earliestAppliedReceipt(
                second
            );
            ASSERT_FALSE(otherKey.empty());
            independentExpired = std::move(otherKey);
            independentExpiry = std::max(expiry, otherExpiry);
            expiry = std::min(expiry, otherExpiry);
        }
        s.elapsed = elapsedAt(expiry) - 1;
    }
    else
        s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            for (const auto id : {first, second, third})
                if (id.room)
                {
                    const auto* route = current->directory->find(id);
                    if (!std::any_of(
                            route->inbox.begin(),
                            route->inbox.end(),
                            [](const auto& input) {
                                return input.operation.kind ==
                                       RoomIngressKind::Tick;
                            }
                        ))
                        return false;
                }
            return true;
        }
    ));
    if (scenario == SubmitWindowScenario::RejectSecond)
    {
        s.authority->stop();
        ASSERT_TRUE(
            s.until([&] { return s.authority->stats().stopped; })
        );
        ASSERT_TRUE(s.authority->stats().journal.closed);
        s.authority.reset();
        Authority::Config config;
        config.bootId = "same-test-boot";
        config.journal.directory = s.directory / "lobby";
        config.autoTicks = false;
        config.rooms.maxPendingPerRoom = 256;
        config.rooms.maxRooms = 32;
        config.maxPending = 1;
        config.now = [&] { return s.now(); };
        config.wallNow = [] { return std::int64_t{1700000000}; };
        s.authority = std::make_shared<Authority>(
            s.io.get_executor(),
            std::move(config)
        );
        ASSERT_TRUE(s.until([&] { return s.authority->stats().ready; }
        ));
    }
    const auto before = s.authority->snapshot();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorInflight = 2;
    s.coordinatorBatch = 1;
    s.coordinatorProbe = 1000ms;
    s.openCoordinator();
    const auto roomCount = third.room ? 3u : 2u;
    ASSERT_TRUE(s.until(
        [&] {
            return a.heldMatching.size() + b.heldMatching.size() ==
                   roomCount;
        }
    ));
    auto releaseRoom = [&](RoomIdentity id)
    {
        for (auto* proxy : {&a, &b})
            for (auto it = proxy->heldMatching.begin();
                 it != proxy->heldMatching.end();
                 ++it)
            {
                arena::rpc::Response response;
                arena::room::ExecuteReply reply;
                if (!response.ParseFromString((*it)->response) ||
                    !reply.ParseFromString(response.payload()))
                    throw std::runtime_error(
                        "real held Execute reply malformed"
                    );
                if (reply.image().room_id() == id.room &&
                    reply.image().incarnation() == id.incarnation)
                {
                    auto peer = std::move(*it);
                    proxy->heldMatching.erase(it);
                    peer->send();
                    return true;
                }
            }
        return false;
    };
    const auto
        submittedFirst = scenario ==
                                 SubmitWindowScenario::SameRoomPrune
                             ? second
                         : scenario ==
                                 SubmitWindowScenario::RejectSecond
                             ? first
                             : third;
    const auto
        submittedSecond = scenario ==
                                  SubmitWindowScenario::RejectSecond
                              ? second
                              : first;
    const auto
        queuedThird = scenario == SubmitWindowScenario::SameRoomPrune
                          ? third
                          : second;
    const auto keyFor = [&](RoomIdentity id) -> const std::string&
    {
        return id == first    ? firstInput
               : id == second ? secondInput
                              : thirdInput;
    };
    const auto applied = [&](RoomIdentity id)
    {
        return s.authority->snapshot()
            ->directory->find(id)
            ->receipts.at(keyFor(id))
            .applied;
    };
    const auto rejectedBefore = s.coordinator->stats().rejected;
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    ASSERT_TRUE(releaseRoom(independentPrune ? first : submittedFirst)
    );
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    if (independentPrune)
    {
        // Room 7 is first in the Control scan and still owns its
        // Apply reservation. Room 8's Worker reply is still held.
        s.elapsed = elapsedAt(independentExpiry) + 1;
        s.coordinator->wake();
        EXPECT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.walInflight == 2 &&
                       stats.queuedControlActions == 1 &&
                       s.authority->stats().pending == 2;
            },
            300ms
        )) << "An unrelated Prune should use the second slot";
        EXPECT_FALSE(applied(first));
        EXPECT_FALSE(applied(second));
        EXPECT_TRUE(s.authority->snapshot()
                        ->directory->find(first)
                        ->receipts.contains(expired));
        EXPECT_TRUE(s.authority->snapshot()
                        ->directory->find(second)
                        ->receipts.contains(independentExpired));
        pause.release();
        ASSERT_TRUE(releaseRoom(second));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto snapshot = s.authority->snapshot();
                return snapshot->directory->find(first)
                               ->image.logicalTick >
                           before->directory->find(first)
                               ->image.logicalTick &&
                       snapshot->directory->find(second)
                               ->image.logicalTick >
                           before->directory->find(second)
                               ->image.logicalTick &&
                       !snapshot->directory->find(first)
                            ->receipts.contains(expired) &&
                       !snapshot->directory->find(second)
                            ->receipts.contains(independentExpired) &&
                       s.coordinator->stats().walInflight == 0;
            }
        ));
        EXPECT_EQ(s.coordinator->stats().rejected, rejectedBefore);
        return;
    }
    ASSERT_TRUE(releaseRoom(submittedSecond));
    const auto expectedAuthorityPending =
        scenario == SubmitWindowScenario::RejectSecond ? 1u : 2u;
    const bool two = s.until(
        [&]
        {
            return s.coordinator->stats().walInflight == 2 &&
                   s.authority->stats().pending ==
                       expectedAuthorityPending;
        },
        300ms
    );
    ::testing::Test::RecordProperty(
        "two_submissions_before_first_wal_ack",
        two ? "1" : "0"
    );
    EXPECT_TRUE(two
    ) << "Two disjoint calculated replies must own two bounded "
         "submissions before the first ACK";
    if (!two)
    {
        // Preserve the baseline failure while allowing every actual
        // callback to drain.
        pause.release();
        a.holdAllMatching = b.holdAllMatching = false;
        a.releaseAllMatching();
        b.releaseAllMatching();
        s.stopCoordinator();
        return;
    }
    EXPECT_EQ(s.coordinator->stats().rejected, rejectedBefore);
    EXPECT_FALSE(applied(first));
    EXPECT_FALSE(applied(second));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(first)->image,
        before->directory->find(first)->image
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(second)->image,
        before->directory->find(second)->image
    );
    if (scenario == SubmitWindowScenario::RejectSecond)
    {
        EXPECT_EQ(s.coordinator->stats().queuedDataActions, 0u);
        EXPECT_GE(s.coordinator->stats().inflight, 2u);
        s.coordinator->stop();
        EXPECT_TRUE(
            s.until([&] { return s.coordinator->stats().stopping; })
        );
        EXPECT_FALSE(s.coordinator->stats().stopped);
        EXPECT_EQ(s.coordinator->stats().walInflight, 2u);
        EXPECT_EQ(s.coordinator->stats().rejected, rejectedBefore);
        pause.release();
        ASSERT_TRUE(
            s.until([&] { return s.coordinator->stats().stopped; })
        );
        EXPECT_TRUE(applied(first));
        EXPECT_FALSE(applied(second));
        EXPECT_EQ(
            s.coordinator->stats().rejected,
            rejectedBefore + 1
        );
        EXPECT_EQ(s.coordinator->stats().walInflight, 0u);
        EXPECT_EQ(s.coordinator->stats().inflight, 0u);
        return;
    }
    if (scenario == SubmitWindowScenario::SameRoomPrune)
    {
        s.elapsed += 2;
        ASSERT_LE(
            before->directory->find(first)
                ->receipts.at(expired)
                .expiresAt,
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                s.now().time_since_epoch()
            )
                .count()
        );
        s.coordinator->wake();
        ASSERT_TRUE(s.until(
            [&] {
                return s.coordinator->stats().queuedControlActions ==
                       1;
            }
        ));
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        // A third real completion forces another owner pass while
        // room7 still owns the other submitted slot. A free slot is
        // not permission to overtake its queued Control action.
        ASSERT_TRUE(releaseRoom(queuedThird));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.queuedDataActions == 1 &&
                       stats.rpcInflight == 0;
            }
        ));
        EXPECT_TRUE(applied(second));
        EXPECT_FALSE(applied(first));
        EXPECT_EQ(s.coordinator->stats().walInflight, 1u)
            << "The free slot cannot admit Prune for the room "
               "retained by the other slot";
        EXPECT_EQ(s.coordinator->stats().queuedControlActions, 1u);
        EXPECT_EQ(s.authority->stats().pending, 1u);
        EXPECT_TRUE(s.authority->snapshot()
                        ->directory->find(first)
                        ->receipts.contains(expired));
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        EXPECT_TRUE(applied(first));
        EXPECT_TRUE(s.authority->snapshot()
                        ->directory->find(first)
                        ->receipts.contains(expired));
        EXPECT_EQ(s.coordinator->stats().walInflight, 2u);
        EXPECT_FALSE(applied(queuedThird));
        pause.release();
        ASSERT_TRUE(s.until(
            [&]
            {
                return !s.authority->snapshot()
                            ->directory->find(first)
                            ->receipts.contains(expired);
            }
        ));
    }
    else
    {
        ASSERT_TRUE(releaseRoom(queuedThird));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.walInflight == 2 &&
                       stats.queuedDataActions == 1 &&
                       stats.rpcInflight == 0;
            }
        ));
        EXPECT_EQ(s.authority->stats().pending, 2u);
        EXPECT_FALSE(applied(queuedThird));
        if (scenario == SubmitWindowScenario::Stop)
        {
            s.coordinator->stop();
            ASSERT_TRUE(s.until(
                [&] {
                    return s.coordinator->stats().queuedDataActions ==
                           0;
                }
            ));
            EXPECT_FALSE(s.coordinator->stats().stopped);
            EXPECT_EQ(s.coordinator->stats().walInflight, 2u);
        }
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        ASSERT_TRUE(s.until([&] { return applied(submittedFirst); }));
        EXPECT_FALSE(applied(submittedSecond));
        EXPECT_FALSE(applied(queuedThird));
        if (scenario == SubmitWindowScenario::Stop)
        {
            ASSERT_TRUE(s.until(
                [&]
                { return s.coordinator->stats().walInflight == 1; }
            ));
            EXPECT_FALSE(s.coordinator->stats().stopped);
            pause.release();
            ASSERT_TRUE(s.until(
                [&] { return s.coordinator->stats().stopped; }
            ));
            EXPECT_TRUE(applied(submittedSecond));
            EXPECT_FALSE(applied(queuedThird));
            EXPECT_EQ(s.coordinator->stats().walInflight, 0u);
            EXPECT_EQ(s.coordinator->stats().inflight, 0u);
            EXPECT_EQ(s.coordinator->stats().rpcInflight, 0u);
            return;
        }
        ASSERT_TRUE(s.until(
            [&]
            {
                return s.coordinator->stats().walInflight == 2 &&
                       s.coordinator->stats().queuedDataActions == 0;
            }
        ));
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        EXPECT_TRUE(applied(submittedSecond));
        EXPECT_FALSE(applied(queuedThird));
        pause.release();
    }
    ASSERT_TRUE(s.until(
        [&]
        {
            return applied(first) && applied(second) &&
                   applied(third) &&
                   s.coordinator->stats().walInflight == 0;
        }
    ));
    EXPECT_EQ(s.coordinator->stats().rejected, rejectedBefore);
    s.stopCoordinator();
}
} // namespace

TEST(
    RoomCoordinator,
    TwoDisjointSubmitsRemainBoundedUntilTheirOwnWalAcknowledgements
)
{
    exerciseRealSubmitWindow(SubmitWindowScenario::Drain);
}
TEST(
    RoomCoordinator,
    StopRetainsBothSubmittedPhysicalLoansAndCancelsOnlyQueuedThird
)
{
    exerciseRealSubmitWindow(SubmitWindowScenario::Stop);
}
TEST(
    RoomCoordinator,
    SecondAdmissionRejectWaitsForTheEarlierWalCompletion
)
{
    exerciseRealSubmitWindow(SubmitWindowScenario::RejectSecond);
}
TEST(
    RoomCoordinator,
    SameRoomPruneCannotUseFreeSlotWhileOtherApplyIsAwaitingAck
)
{
    exerciseRealSubmitWindow(SubmitWindowScenario::SameRoomPrune);
}
TEST(RoomCoordinator, IndependentPruneCanUseFreeSlotInSameLane)
{
    exerciseRealSubmitWindow(SubmitWindowScenario::IndependentPrune);
}

TEST(
    RoomCoordinator, TwoFullB64SubmissionsShareOneAuthorityTransaction
)
{
    // Provision this 128-request coalescing case for either owner
    // placement, including concurrent Control and health requests.
    Stack s(129, authorityCodecMaxBytes, 256);
    RecordProperty(
        "fixture_worker_max_inflight",
        std::to_string(s.workerMaxInflight)
    );
    s.stopCoordinator();
    s.coordinatorInflight = 128;
    s.coordinatorBatch = 64;
    s.coordinatorProbe = 1000ms;
    s.openCoordinator(128);
    std::vector<RoomIdentity> rooms;
    s.transact(
        [&](auto& work, auto complete)
        {
            for (std::uint64_t room = 1; room <= 129; ++room)
            {
                auto* pending = work.meta.add_pending_rooms();
                pending->set_room_id(room);
                pending->set_incarnation(
                    work.meta.incarnation_high_water() + 1
                );
                work.meta.set_incarnation_high_water(
                    pending->incarnation()
                );
                pending->set_created_unix_ms(1700000000000);
                pending->set_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch() + 10s
                    )
                        .count()
                );
                rooms.push_back({room, pending->incarnation()});
            }
            Stack::capture(complete);
        }
    );
    // Authority checks real deadlines; keep bootstrap's injected
    // clock current instead of leaving later Actions in the past.
    ASSERT_TRUE(s.until(
        [&]
        {
            s.elapsed = std::chrono::duration_cast<
                            std::chrono::milliseconds>(
                            Authority::Clock::now() - s.origin
            )
                            .count();
            const auto current = s.authority->snapshot();
            return std::all_of(
                rooms.begin(),
                rooms.end(),
                [&](const auto id)
                { return current->directory->find(id) != nullptr; }
            );
        },
        10s
    )) <<
        [&]
    {
        const auto current = s.authority->snapshot();
        const auto ah = s.authority->stats();
        const auto co = s.coordinator->stats();
        const auto domainNow = s.now();
        const auto realNow = Authority::Clock::now();
        std::string missing;
        for (const auto id : rooms)
        {
            if (!current->directory->find(id))
                missing += std::to_string(id.room) + "/" +
                           std::to_string(id.incarnation) + ",";
        }
        const auto nanos = [](const auto value)
        {
            return std::chrono::duration_cast<
                       std::chrono::nanoseconds>(value)
                .count();
        };
        return "directory=" +
               std::to_string(current->directory->size()) +
               " missing_ids=" + missing + " pending_meta=" +
               std::to_string(current->meta.pending_rooms_size()) +
               " ah_pending=" + std::to_string(ah.pending) +
               " ah_room_pending=" + std::to_string(ah.roomPending) +
               " ah_rejected=" + std::to_string(ah.rejected) +
               " ah_cancelled=" + std::to_string(ah.cancelled) +
               " ah_failed=" + std::to_string(ah.failed) +
               " ah_committed=" + std::to_string(ah.committed) +
               " journal_pending=" +
               std::to_string(ah.journal.pending) +
               " journal_committed=" +
               std::to_string(ah.journal.committed) +
               " journal_rejected=" +
               std::to_string(ah.journal.rejected) +
               " journal_conflicts=" +
               std::to_string(ah.journal.conflicts) +
               " journal_io_failures=" +
               std::to_string(ah.journal.ioFailures) +
               " journal_delivery_failures=" +
               std::to_string(ah.journal.deliveryFailures) +
               " journal_callback_failures=" +
               std::to_string(ah.journal.callbackFailures) +
               " journal_poisoned=" +
               std::to_string(ah.journal.poisoned) +
               " co_ready=" + std::to_string(co.ready) +
               " co_healthy_workers=" +
               std::to_string(co.healthyWorkers) +
               " co_created=" + std::to_string(co.created) +
               " co_applied=" + std::to_string(co.applied) +
               " co_migrated=" + std::to_string(co.migrated) +
               " co_rpc=" + std::to_string(co.rpcInflight) +
               " co_inflight=" + std::to_string(co.inflight) +
               " co_wal=" + std::to_string(co.walInflight) +
               " co_queued_data=" +
               std::to_string(co.queuedDataActions) +
               " co_queued_control=" +
               std::to_string(co.queuedControlActions) +
               " co_rejected=" + std::to_string(co.rejected) +
               " domain_now_ns=" +
               std::to_string(nanos(domainNow.time_since_epoch())) +
               " real_now_ns=" +
               std::to_string(nanos(realNow.time_since_epoch())) +
               " domain_minus_real_ns=" +
               std::to_string(nanos(domainNow - realNow)) +
               " action_deadline_slack_ns=" +
               std::to_string(nanos(domainNow + 1s - realNow));
    }();
    for (std::size_t i = 0; i < 128; ++i)
    {
        s.elapsed = std::chrono::duration_cast<
                        std::chrono::milliseconds>(
                        Authority::Clock::now() - s.origin
        )
                        .count();
        s.join(rooms[i], rooms[i].room);
    }
    // Keep the actual pending reservation for room129. Authority's
    // existing manualPending guard excludes it from the pulse while
    // its already-created Active directory route can migrate.
    s.stopCoordinator();
    // Authority deadlines use the real steady clock. Qualify the
    // injected domain clock after the large bootstrap, keeping every
    // unchanged one-second Action deadline in the real future.
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    Authority::Clock::now() - s.origin + 3s
    )
                    .count();
    ASSERT_GT(s.now() + 1s, Authority::Clock::now());
    const auto qualified = s.authority->snapshot();
    ASSERT_EQ(qualified->meta.pending_rooms_size(), 1);
    ASSERT_EQ(
        qualified->meta.pending_rooms(0).room_id(),
        rooms.back().room
    );
    auto domainNanos = std::chrono::duration_cast<
                           std::chrono::nanoseconds>(
                           s.now().time_since_epoch()
    )
                           .count();
    ASSERT_GT(
        qualified->meta.pending_rooms(0).deadline_nanos(),
        domainNanos
    );
    for (const auto id : rooms)
        for (const auto& [key, receipt] :
             qualified->directory->find(id)->receipts)
            if (receipt.applied)
                ASSERT_GT(receipt.expiresAt, domainNanos)
                    << "expired receipt room=" << id.room
                    << " key=" << key;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            for (std::size_t i = 0; i < 128; ++i)
            {
                const auto* route = current->directory->find(rooms[i]
                );
                if (!std::any_of(
                        route->inbox.begin(),
                        route->inbox.end(),
                        [](const auto& input) {
                            return input.operation.kind ==
                                   RoomIngressKind::Tick;
                        }
                    ))
                    return false;
            }
            return current->directory->find(rooms.back())
                       ->inbox.empty() &&
                   s.authority->stats().pending == 0;
        }
    ));
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = false;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.openCoordinator(256);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.ready && stats.healthyWorkers == 2;
        }
    ));
    // Complete a genuine first pulse with this same Coordinator and
    // proxies. Do not discard its installed-owner cache between the
    // warm and measured pulses. Warm-up rejects remain observable.
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            const auto stats = s.coordinator->stats();
            return stats.ready && stats.healthyWorkers == 2 &&
                   stats.rpcInflight == 0 && stats.walInflight == 0 &&
                   stats.inflight == 0 &&
                   stats.queuedDataActions == 0 &&
                   stats.queuedControlActions == 0 &&
                   s.authority->stats().pending == 0 &&
                   std::all_of(
                       rooms.begin(),
                       rooms.begin() + 128,
                       [&](const auto id) {
                           return current->directory->find(id)
                                      ->image.logicalTick == 1;
                       }
                   );
        }
    ));
    const auto warm = s.authority->snapshot();
    const auto warmStats = s.coordinator->stats();
    const auto warmActivations = a.activations.size() +
                                 b.activations.size();
    const auto warmAExecuteOK = a.executions,
               warmBExecuteOK = b.executions;
    const auto warmAStages = a.stages.size(),
               warmBStages = b.stages.size();
    const auto warmAActivations = a.activations.size(),
               warmBActivations = b.activations.size();
    RecordProperty(
        "warmup_proxy_a_execute_OK_replies",
        std::to_string(warmAExecuteOK)
    );
    RecordProperty(
        "warmup_proxy_b_execute_OK_replies",
        std::to_string(warmBExecuteOK)
    );
    RecordProperty(
        "warmup_proxy_a_stage_parsed_requests",
        std::to_string(warmAStages)
    );
    RecordProperty(
        "warmup_proxy_b_stage_parsed_requests",
        std::to_string(warmBStages)
    );
    RecordProperty(
        "warmup_proxy_a_activate_parsed_requests",
        std::to_string(warmAActivations)
    );
    RecordProperty(
        "warmup_proxy_b_activate_parsed_requests",
        std::to_string(warmBActivations)
    );
    RecordProperty(
        "warmup_rejected_unknown_origin",
        std::to_string(warmStats.rejected)
    );
    RecordProperty(
        "warmup_apply_callbacks",
        std::to_string(warmStats.applied)
    );
    ASSERT_EQ(warmStats.applied, 128u);
    ASSERT_TRUE(a.heldMatching.empty());
    ASSERT_TRUE(b.heldMatching.empty());
    // Qualify a monotonic local candidate before changing the domain
    // clock. The original reservation and receipt deadlines never
    // renew.
    const auto candidateElapsed = std::max<std::int64_t>(
        s.elapsed.load(),
        std::chrono::ceil<std::chrono::milliseconds>(
            Authority::Clock::now() - s.origin
        )
            .count()
    );
    const auto candidateNow = s.origin + std::chrono::milliseconds(
                                             candidateElapsed
                                         );
    ASSERT_GT(candidateNow + 1s, Authority::Clock::now());
    domainNanos = std::chrono::duration_cast<
                      std::chrono::nanoseconds>(
                      candidateNow.time_since_epoch()
    )
                      .count();
    ASSERT_EQ(warm->meta.pending_rooms_size(), 1);
    ASSERT_EQ(
        warm->meta.pending_rooms(0).room_id(),
        rooms.back().room
    );
    ASSERT_GT(
        warm->meta.pending_rooms(0).deadline_nanos(),
        domainNanos
    );
    for (const auto id : rooms)
        for (const auto& [key, receipt] :
             warm->directory->find(id)->receipts)
            if (receipt.applied)
                ASSERT_GT(receipt.expiresAt, domainNanos)
                    << "expired receipt room=" << id.room
                    << " key=" << key;
    s.elapsed = candidateElapsed;
    a.holdAllMatching = b.holdAllMatching = true;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            for (std::size_t i = 0; i < 128; ++i)
            {
                const auto* route = current->directory->find(rooms[i]
                );
                if (!std::any_of(
                        route->inbox.begin(),
                        route->inbox.end(),
                        [](const auto& input) {
                            return input.operation.kind ==
                                   RoomIngressKind::Tick;
                        }
                    ))
                    return false;
            }
            return current->directory->find(rooms.back())
                       ->inbox.empty() &&
                   s.authority->stats().pending == 0;
        }
    ));
    ASSERT_EQ(s.coordinator->stats().queuedDataActions, 0u);
    ASSERT_EQ(s.coordinator->stats().queuedControlActions, 0u);
    ASSERT_EQ(s.coordinator->stats().walInflight, 0u);
    ASSERT_EQ(s.coordinator->stats().rejected, warmStats.rejected);
    ASSERT_TRUE(s.coordinator->stats().ready);
    ASSERT_EQ(s.coordinator->stats().healthyWorkers, 2u);
    const auto adminRoom = rooms.back();
    const auto before = s.authority->snapshot();
    for (std::size_t i = 0; i < 128; ++i)
    {
        const auto* route = before->directory->find(rooms[i]);
        const auto* warmed = warm->directory->find(rooms[i]);
        ASSERT_EQ(route->owner, warmed->owner);
        ASSERT_EQ(route->ownerEpoch, warmed->ownerEpoch);
        ASSERT_EQ(route->image, warmed->image);
    }
    const auto* admin = before->directory->find(adminRoom);
    ASSERT_TRUE(admin->inbox.empty());
    ASSERT_EQ(admin->image.logicalTick, 0u);
    ASSERT_TRUE(std::any_of(
        before->meta.pending_rooms().begin(),
        before->meta.pending_rooms().end(),
        [&](const auto& pending)
        {
            return pending.room_id() == adminRoom.room &&
                   pending.incarnation() == adminRoom.incarnation;
        }
    ));
    const std::string target = *RoomClient::nodeOf(admin->owner) ==
                                       "room-a"
                                   ? "room-b"
                                   : "room-a";
    using AdminReply = std::expected<RoomHandoff, arena::rpc::Status>;
    auto adminResult = std::make_shared<std::optional<AdminReply>>();
    const auto rejected = warmStats.rejected;
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    ASSERT_GT(s.now() + 1s, Authority::Clock::now());
    ASSERT_GT(
        before->meta.pending_rooms(0).deadline_nanos(),
        domainNanos
    );
    ASSERT_TRUE(s.coordinator->startMigration(
        adminRoom,
        admin->ownerEpoch,
        1,
        target,
        s.now() + 1s,
        [adminResult](auto result)
        { adminResult->emplace(std::move(result)); }
    ));
    const auto adminDiagnostic = [&]
    {
        const auto co = s.coordinator->stats();
        const auto ah = s.authority->stats();
        const std::string
            status = !adminResult->has_value() ? "pending"
                     : adminResult->value()
                         ? "OK"
                         : std::to_string(static_cast<int>(
                               adminResult->value().error()
                           ));
        return "admin=" + status +
               " ready=" + std::to_string(co.ready) +
               " healthy=" + std::to_string(co.healthyWorkers) +
               " wal=" + std::to_string(co.walInflight) +
               " data=" + std::to_string(co.queuedDataActions) +
               " control=" + std::to_string(co.queuedControlActions) +
               " rpc=" + std::to_string(co.rpcInflight) +
               " rejected=" + std::to_string(co.rejected) +
               " ah_pending=" + std::to_string(ah.pending) +
               " ah_failed=" + std::to_string(ah.failed);
    };
    const bool adminSettled = s.until(
        [&] {
            return lobbySyncEntered.load() ||
                   adminResult->has_value();
        }
    );
    RecordProperty("admin_wal_gate_diagnostic", adminDiagnostic());
    ASSERT_TRUE(adminSettled && lobbySyncEntered.load())
        << adminDiagnostic();
    ASSERT_EQ(s.coordinator->stats().walInflight, 1u);
    std::set<RoomIdentity> heldRooms;
    std::string replyError;
    // Release each real response while pumping. The exclusive WAL
    // retains its Action without artificially holding its RPC for the
    // transport's entire one-second timeout.
    const bool queued = s.until(
        [&]
        {
            for (auto* proxy : {&a, &b})
                while (!proxy->heldMatching.empty())
                {
                    auto peer = std::move(proxy->heldMatching.back());
                    proxy->heldMatching.pop_back();
                    arena::rpc::Response response;
                    arena::room::ExecuteReply reply;
                    if (!response.ParseFromString(peer->response) ||
                        response.status() != arena::rpc::OK ||
                        !reply.ParseFromString(response.payload()))
                        replyError =
                            "malformed/non-OK held Execute response";
                    else
                    {
                        const RoomIdentity id{
                            reply.image().room_id(),
                            reply.image().incarnation()};
                        if (std::find(
                                rooms.begin(),
                                rooms.begin() + 128,
                                id
                            ) == rooms.begin() + 128)
                            replyError = "unexpected held room=" +
                                         std::to_string(id.room);
                        else if (!heldRooms.insert(id).second)
                            replyError = "duplicate held room=" +
                                         std::to_string(id.room);
                    }
                    peer->send();
                    if (!replyError.empty())
                        return true;
                }
            const auto stats = s.coordinator->stats();
            return heldRooms.size() == 128 &&
                   stats.queuedDataActions == 128 &&
                   stats.rpcInflight == 0;
        },
        10s
    );
    ASSERT_TRUE(replyError.empty())
        << replyError << " " << adminDiagnostic();
    ASSERT_TRUE(queued) << "unique=" << heldRooms.size() << " "
                        << adminDiagnostic();
    ASSERT_EQ(heldRooms.size(), 128u);
    ASSERT_EQ(s.coordinator->stats().queuedDataActions, 128u);
    ASSERT_EQ(s.coordinator->stats().rpcInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    EXPECT_EQ(s.coordinator->stats().walInflight, 1u);
    EXPECT_FALSE(adminResult->has_value());
    for (std::size_t i = 0; i < 128; ++i)
        EXPECT_EQ(
            s.authority->snapshot()->directory->find(rooms[i])->image,
            before->directory->find(rooms[i])->image
        );
    ASSERT_EQ(s.coordinator->stats().queuedControlActions, 0u);
    ASSERT_GT(s.now() + 1s, Authority::Clock::now());
    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().walInflight == 2 &&
                   s.coordinator->stats().queuedDataActions == 0;
        }
    ));
    ASSERT_TRUE(adminResult->has_value());
    ASSERT_TRUE(**adminResult);
    const auto prepared = s.authority->snapshot();
    EXPECT_EQ(prepared->revision, before->revision + 1);
    EXPECT_EQ(s.authority->stats().pending, 2u);
    for (std::size_t i = 0; i < 128; ++i)
        EXPECT_EQ(
            prepared->directory->find(rooms[i])->image,
            before->directory->find(rooms[i])->image
        );
    // Re-arm the following real WAL: no second Apply transaction may
    // be needed to publish the other half of the same 128-command
    // plan.
    ASSERT_TRUE(pause.releaseAndRearm());
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            return std::all_of(
                rooms.begin(),
                rooms.begin() + 128,
                [&](const auto id)
                {
                    return current->directory->find(id)
                               ->image.logicalTick ==
                           before->directory->find(id)
                                   ->image.logicalTick +
                               1;
                }
            );
        }
    ));
    const auto packed = s.authority->snapshot();
    EXPECT_EQ(packed->revision, prepared->revision + 1);
    ASSERT_TRUE(s.until(
        [&] {
            return s.coordinator->stats().applied >=
                   warmStats.applied + 128;
        }
    ));
    const auto measured = s.coordinator->stats();
    RecordProperty(
        "measured_rejected",
        std::to_string(measured.rejected)
    );
    RecordProperty(
        "measured_rejected_delta",
        std::to_string(measured.rejected - warmStats.rejected)
    );
    RecordProperty(
        "measured_apply_callback_delta",
        std::to_string(measured.applied - warmStats.applied)
    );
    RecordProperty("measured_image_logical_delta", 1);
    RecordProperty(
        "measured_owner_activation_delta",
        std::to_string(
            a.activations.size() + b.activations.size() -
            warmActivations
        )
    );
    // The existing Execute proxy counter excludes non-OK replies;
    // these are successful-response witnesses, not all attempts or
    // an explanation of the separate Coordinator reject counter.
    const auto executeOKDelta = (a.executions - warmAExecuteOK) +
                                (b.executions - warmBExecuteOK);
    const auto stageDelta = (a.stages.size() - warmAStages) +
                            (b.stages.size() - warmBStages);
    const auto activateDelta = (a.activations.size() -
                                warmAActivations) +
                               (b.activations.size() -
                                warmBActivations);
    RecordProperty(
        "measured_proxy_a_execute_OK_replies_delta",
        std::to_string(a.executions - warmAExecuteOK)
    );
    RecordProperty(
        "measured_proxy_b_execute_OK_replies_delta",
        std::to_string(b.executions - warmBExecuteOK)
    );
    RecordProperty(
        "measured_proxy_execute_OK_replies_delta",
        std::to_string(executeOKDelta)
    );
    RecordProperty(
        "measured_proxy_a_stage_parsed_requests_delta",
        std::to_string(a.stages.size() - warmAStages)
    );
    RecordProperty(
        "measured_proxy_b_stage_parsed_requests_delta",
        std::to_string(b.stages.size() - warmBStages)
    );
    RecordProperty(
        "measured_proxy_stage_parsed_requests_delta",
        std::to_string(stageDelta)
    );
    RecordProperty(
        "measured_proxy_a_activate_parsed_requests_delta",
        std::to_string(a.activations.size() - warmAActivations)
    );
    RecordProperty(
        "measured_proxy_b_activate_parsed_requests_delta",
        std::to_string(b.activations.size() - warmBActivations)
    );
    RecordProperty(
        "measured_proxy_activate_parsed_requests_delta",
        std::to_string(activateDelta)
    );
    EXPECT_EQ(executeOKDelta, 128u);
    EXPECT_EQ(stageDelta, 0u);
    EXPECT_EQ(activateDelta, 0u);
    EXPECT_EQ(measured.rejected, warmStats.rejected);
    EXPECT_EQ(measured.applied - warmStats.applied, 128u);
    EXPECT_EQ(
        a.activations.size() + b.activations.size(),
        warmActivations
    );
    for (std::size_t i = 0; i < 128; ++i)
    {
        const auto* route = packed->directory->find(rooms[i]);
        EXPECT_GT(
            route->image.cursor,
            before->directory->find(rooms[i])->image.cursor
        );
        EXPECT_TRUE(route->inbox.empty());
        EXPECT_EQ(
            route->image.logicalTick,
            before->directory->find(rooms[i])->image.logicalTick + 1
        );
        EXPECT_EQ(
            packed->roomImages.at(rooms[i])->actor.players.size(),
            1u
        );
    }
    RecordProperty("packed_apply_actions", 128);
    RecordProperty("coordinator_batch_limit", 64);
    RecordProperty(
        "authority_revision_delta_for_128_apply",
        packed->revision - prepared->revision
    );
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    pause.release();
    s.stopCoordinator();
}

TEST(
    RoomCoordinator, LocalDataPressureDoesNotDelayCanonicalCutoffs
)
{
    Stack s;
    const auto continuingA = s.manual(7, 1);
    const auto continuingB = s.manual(8, 2);
    const auto firstA = s.reserve(9);
    const auto firstB = s.reserve(10);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            return view->directory->find(firstA) &&
                   view->directory->find(firstB);
        }
    ));
    s.stopCoordinator();
    s.join(firstA, 3);
    s.join(firstB, 4);

    const auto before = s.authority->snapshot();
    EXPECT_GT(
        before->directory->find(continuingA)->image.logicalTick,
        0u
    );
    EXPECT_GT(
        before->directory->find(continuingB)->image.logicalTick,
        0u
    );
    EXPECT_EQ(before->directory->find(firstA)->image.logicalTick, 0u);
    EXPECT_EQ(before->directory->find(firstB)->image.logicalTick, 0u);

    // First rosters share one advance between ordinary admissions.
    const std::array order{firstA, continuingA, firstB, continuingB};
    std::array<std::uint64_t, order.size()> cutoffs{};
    s.elapsed = std::max<std::int64_t>(
        s.elapsed.load() + 50,
        std::chrono::duration_cast<std::chrono::milliseconds>(
            Authority::Clock::now() - s.origin
        )
                .count() +
            100
    );
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            for (std::size_t i = 0; i < order.size(); ++i)
            {
                const auto& inbox = view->directory->find(order[i])
                                        ->inbox;
                const auto cutoff = std::find_if(
                    inbox.begin(),
                    inbox.end(),
                    [](const auto& input) {
                        return input.operation.kind ==
                               RoomIngressKind::Tick;
                    }
                );
                if (cutoff == inbox.end())
                    return false;
                cutoffs[i] = cutoff->operation.tick;
            }
            return true;
        }
    ));

    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorProbe = 1000ms;
    constexpr auto budget = 8 * arena::internal_rpc::Client::maxFrame;
    s.openCoordinator(64, budget);

    const auto held = [&]
    { return a.heldMatching.size() + b.heldMatching.size(); };
    for (std::size_t i = 0; i < order.size(); ++i)
    {
        // Each new reply after releasing the previous loan must
        // arrive before the retry interval for a genuine remote
        // failure.
        ASSERT_TRUE(s.until([&] { return held() == 1; }, 500ms)) << i;
        auto& proxy = a.heldMatching.empty() ? b : a;
        arena::rpc::Response response;
        arena::room::ExecuteReply proposal;
        ASSERT_TRUE(response.ParseFromString(
            proxy.heldMatching.front()->response
        ));
        ASSERT_EQ(response.status(), arena::rpc::OK);
        ASSERT_TRUE(proposal.ParseFromString(response.payload()));
        EXPECT_EQ(proposal.image().room_id(), order[i].room);
        EXPECT_EQ(
            proposal.image().incarnation(),
            order[i].incarnation
        );
        EXPECT_EQ(proposal.image().logical_tick(), cutoffs[i]);
        EXPECT_LT(
            s.authority->snapshot()
                ->directory->find(order[i])
                ->image.logicalTick,
            cutoffs[i]
        );
        const auto stats = s.coordinator->stats();
        EXPECT_GT(stats.dataBytes, budget / 2);
        EXPECT_LE(stats.dataBytesPeak, budget);
        EXPECT_EQ(stats.rejected, 0u);
        if (i == 0)
        {
            EXPECT_GT(stats.dataByteRejected, 0u);
        }

        proxy.releaseMatching();
        ASSERT_TRUE(s.until(
            [&]
            {
                return s.authority->snapshot()
                           ->directory->find(order[i])
                           ->image.logicalTick >= cutoffs[i];
            },
            500ms
        ));
    }
    a.holdAllMatching = b.holdAllMatching = false;
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    DataRetainsCompactApplyAfterPhysicalRpcAndThroughWal
)
{
    Stack s;
    const auto first = s.manual(7, 1), second = s.manual(8, 2);
    s.stopCoordinator();
    const auto firstInput = s.input(first, 1, 1),
               secondInput = s.input(second, 1, 2);
    s.elapsed = std::max<std::int64_t>(
        s.elapsed.load() + 50,
        std::chrono::duration_cast<std::chrono::milliseconds>(
            Authority::Clock::now() - s.origin
        )
                .count() +
            200
    );
    ASSERT_GT(s.now() + 1s, Authority::Clock::now());
    s.authority->requestTick();
    const auto hasTick = [](const auto& snapshot, RoomIdentity id)
    {
        const auto* room = snapshot->directory->find(id);
        return std::any_of(
            room->inbox.begin(),
            room->inbox.end(),
            [](const auto& item)
            { return item.operation.kind == RoomIngressKind::Tick; }
        );
    };
    ASSERT_TRUE(s.until(
        [&]
        {
            return hasTick(s.authority->snapshot(), first) &&
                   hasTick(s.authority->snapshot(), second);
        }
    ));
    const auto before = s.authority->snapshot();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies()
        {
            stack.stopCoordinator();
        }
    } stop{s};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    const auto open = [&](std::size_t bytes)
    {
        RoomCoordinator::Config config;
        config.client.token = std::string(48, 'R');
        config.client.runtime = s.discovery;
        config.client.nodes = {
            {"room-a",
             {boost::asio::ip::address_v4::loopback(), s.a->port()}},
            {"room-b",
             {boost::asio::ip::address_v4::loopback(), s.b->port()}}};
        config.client.maxInflight = 64;
        config.maxInflight = 2;
        config.maxBatch = 1;
        config.maxDataBytes = bytes;
        config.poll = s.coordinatorPoll;
        config.probe = 1000ms;
        config.now = [&] { return s.now(); };
        config.wallNow = [] { return std::int64_t{1700000000}; };
        s.coordinator = std::make_unique<RoomCoordinator>(
            s.io.get_executor(),
            s.authority,
            config
        );
    };
    constexpr auto frame = arena::internal_rpc::Client::maxFrame;
    constexpr auto budget = frame * 8;
    open(budget);
    ASSERT_TRUE(s.until(
        [&]
        {
            return a.heldMatching.size() + b.heldMatching.size() ==
                       1 &&
                   s.coordinator->stats().dataByteRejected > 0;
        }
    ));
    const auto retained = s.coordinator->stats();
    ASSERT_GT(retained.dataBytes, frame * 4);
    ASSERT_LE(retained.dataBytes, budget);
    EXPECT_LE(retained.dataBytesPeak, budget);
    EXPECT_FALSE(before->directory->find(first)
                     ->receipts.at(firstInput)
                     .applied);
    EXPECT_FALSE(before->directory->find(second)
                     ->receipts.at(secondInput)
                     .applied);
    auto* source = a.heldMatching.empty() ? &b : &a;
    arena::rpc::Response response;
    arena::room::ExecuteReply reply;
    ASSERT_TRUE(response.ParseFromString(
        source->heldMatching.front()->response
    ));
    ASSERT_EQ(response.status(), arena::rpc::OK);
    ASSERT_TRUE(reply.ParseFromString(response.payload()));
    const RoomIdentity admitted{
        reply.image().room_id(),
        reply.image().incarnation()};
    ASSERT_TRUE(admitted == first || admitted == second);
    const auto deferred = admitted == first ? second : first;
    const auto& acceptedInput = admitted == first ? firstInput
                                                  : secondInput;
    const auto& deferredInput = deferred == first ? firstInput
                                                  : secondInput;
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    auto peer = std::move(source->heldMatching.front());
    source->heldMatching.erase(source->heldMatching.begin());
    peer->send();
    ASSERT_TRUE(s.until(
        [&]
        {
            return lobbySyncEntered.load() &&
                   s.coordinator->stats().walInflight == 1;
        }
    ));
    ASSERT_TRUE(s.until(
        [&]
        { return a.heldMatching.size() + b.heldMatching.size() == 1; }
    ));
    auto& next = a.heldMatching.empty() ? b : a;
    ASSERT_TRUE(
        response.ParseFromString(next.heldMatching.front()->response)
    );
    ASSERT_EQ(response.status(), arena::rpc::OK);
    ASSERT_TRUE(reply.ParseFromString(response.payload()));
    EXPECT_EQ(reply.image().room_id(), deferred.room);
    EXPECT_EQ(reply.image().incarnation(), deferred.incarnation);
    const auto mixed = s.coordinator->stats();
    EXPECT_GT(mixed.dataBytes, frame * 4);
    EXPECT_LE(mixed.dataBytes, budget);
    EXPECT_EQ(s.authority->snapshot(), before);

    // Both successful RPCs retire while the first real WAL is still
    // waiting. Each Apply still reserves its own retained payload.
    next.releaseMatching();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.rpcPhysicalCalls == 0 &&
                   stats.walInflight == 2 && stats.dataBytes > 0 &&
                   stats.dataBytes < frame * 4;
        }
    ));
    const auto compact = s.coordinator->stats();
    EXPECT_GE(compact.dataBytes, 2 * 4096u);
    EXPECT_LE(compact.dataBytesPeak, budget);
    EXPECT_EQ(s.authority->snapshot(), before);
    s.coordinator->stop();
    EXPECT_FALSE(s.coordinator->stats().stopped);
    EXPECT_EQ(s.coordinator->stats().dataBytes, compact.dataBytes);
    pause.release();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().stopped; }
    ));
    const auto stopped = s.authority->snapshot();
    EXPECT_TRUE(stopped->directory->find(admitted)
                    ->receipts.at(acceptedInput)
                    .applied);
    EXPECT_TRUE(stopped->directory->find(deferred)
                    ->receipts.at(deferredInput)
                    .applied);
    EXPECT_EQ(
        stopped->directory->find(deferred)->image.logicalTick,
        before->directory->find(deferred)->image.logicalTick + 1
    );
    EXPECT_EQ(
        stopped->directory->find(admitted)->image.logicalTick,
        before->directory->find(admitted)->image.logicalTick + 1
    );
    EXPECT_EQ(s.coordinator->stats().dataBytes, 0u);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
    EXPECT_EQ(s.coordinator->stats().walInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().rpcPhysicalCalls, 0u);
    s.stopCoordinator();
}

namespace
{
void configureExactWorkerProfiles(Stack& stack)
{
    stack.coordinatorProfiles.clear();
    for (const auto* node : {"room-a", "room-b"})
    {
        RoomClient::WorkerProfile profile;
        profile.nodeId = node;
        profile.maxInflight = stack.workerMaxInflight;
        stack.coordinatorProfiles.push_back(profile);
    }
    stack.reload(true);
}
bool hasDurableTick(const Stack& stack, RoomIdentity id)
{
    const auto* route = stack.authority->snapshot()->directory->find(
        id
    );
    return route && std::any_of(
                        route->inbox.begin(),
                        route->inbox.end(),
                        [](const auto& item) {
                            return item.operation.kind ==
                                   RoomIngressKind::Tick;
                        }
                    );
}
struct ReleaseMethodRepliesAndStop
{
    Stack& stack;
    ReplyProxy& proxy;
    ~ReleaseMethodRepliesAndStop()
    {
        proxy.holdAllMatching = proxy.holdNext = proxy.holdNextHint =
            false;
        proxy.release();
        proxy.releaseAllMatching();
        stack.stopCoordinator();
    }
};
} // namespace

TEST(
    RoomCoordinator,
    WarmReadyDispatchAdvancesOnceThenOrdinaryKeepsNextDataTurn
)
{
    Stack s(4);
    s.stopCoordinator();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct ReleaseRepliesAndStop
    {
        Stack& stack;
        ReplyProxy& a;
        ReplyProxy& b;
        ~ReleaseRepliesAndStop()
        {
            a.holdAllMatching = b.holdAllMatching = false;
            a.releaseAllMatching();
            b.releaseAllMatching();
            stack.stopCoordinator();
        }
    } cleanup{s, a, b};
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorProbe = 1000ms;
    constexpr auto budget = 8 * arena::internal_rpc::Client::maxFrame;
    s.openCoordinator(64, budget);
    qualifyMethodFixtureClock(s);
    std::vector<RoomIdentity> rooms;
    for (std::uint64_t index = 0; index != 4; ++index)
        rooms.push_back(s.manual(7 + index, 1 + index));
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       rooms.begin(),
                       rooms.end(),
                       [&](auto id)
                       {
                           const auto* route = snapshot->directory
                                                   ->find(id);
                           return route && route->inbox.empty() &&
                                  route->image.logicalTick > 0;
                       }
                   );
        }
    ));
    for (const auto id : rooms)
        ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 1u);
    const auto activations = a.activations.size() +
                             b.activations.size();
    const auto attempts = a.executeAttempts + b.executeAttempts;
    const auto before = s.coordinator->stats();
    a.holdAllMatching = b.holdAllMatching = true;
    const auto heldCount = [&]
    { return a.heldMatching.size() + b.heldMatching.size(); };
    const auto heldRoom = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        arena::rpc::Response envelope;
        arena::room::ExecuteReply reply;
        if (envelope.ParseFromString(
                proxy.heldMatching.front()->response
            ) &&
            envelope.status() == arena::rpc::OK &&
            reply.ParseFromString(envelope.payload()))
            return RoomIdentity{
                reply.image().room_id(),
                reply.image().incarnation()};
        ADD_FAILURE() << "invalid real Execute response";
        return RoomIdentity{};
    };
    const auto releaseHeld = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        proxy.releaseMatching();
    };
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return heldCount() == 1 &&
                   s.coordinator->stats().dataByteRejected >
                       before.dataByteRejected &&
                   std::all_of(
                       rooms.begin(),
                       rooms.end(),
                       [&](auto id) { return hasDurableTick(s, id); }
                   );
        }
    ));
    const auto gate = heldRoom();
    const auto found = std::find(rooms.begin(), rooms.end(), gate);
    ASSERT_NE(found, rooms.end());
    const auto position = static_cast<std::size_t>(
        std::distance(rooms.begin(), found)
    );
    // This real admission identifies the ordinary cursor without
    // observing or setting private Coordinator state.
    const auto ordinary = rooms[(position + 1) % rooms.size()];
    const std::array ready{
        rooms[(position + 2) % rooms.size()],
        rooms[(position + 3) % rooms.size()]};
    const auto blocked = s.authority->snapshot();
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 1);
    ASSERT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
    s.transact(
        [ready, rooms](auto& work, auto complete)
        {
            for (const auto id : ready)
            {
                const auto index = std::distance(
                    rooms.begin(),
                    std::find(rooms.begin(), rooms.end(), id)
                );
                const auto player = static_cast<std::uint64_t>(index
                                    ) +
                                    1;
                const auto& entries = work.base->core.registry
                                          .entries;
                const auto entry = std::find_if(
                    entries.begin(),
                    entries.end(),
                    [&](const auto& value) {
                        return value.snapshot.playerId.value() ==
                               player;
                    }
                );
                if (entry == entries.end())
                    throw std::runtime_error("missing Ready session");
                const auto& session = entry->snapshot;
                service::room::RuntimeCommand command;
                command
                    .kind = service::room::RuntimeCommandKind::Ready;
                command.caller = service::room::RuntimeAuthorization{
                    {session.playerId,
                     session.sessionId,
                     session.roomEpoch},
                    session.epoch,
                    session.connectionId,
                    true};
                command.incarnation = id.incarnation;
                command.ready = true;
                const auto bytes = rw::encodeCommand(command);
                if (!bytes)
                    throw std::runtime_error("invalid Ready command");
                work.roomChanges.push_back(RoomAccept{
                    id,
                    work.base->directory->find(id)->ownerEpoch,
                    {"dispatch-ready",
                     RoomIngressKind::Ready,
                     0,
                     *bytes}});
            }
            Stack::capture(complete);
        }
    );
    const auto canonical = s.authority->snapshot();
    for (const auto id : ready)
    {
        const auto& inbox = canonical->directory->find(id)->inbox;
        const auto cutoff = std::find_if(
            inbox.begin(),
            inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
        ASSERT_NE(cutoff, inbox.end());
        ASSERT_TRUE(std::any_of(
            std::next(cutoff),
            inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Ready; }
        ));
    }
    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    const auto promoted = heldRoom();
    ASSERT_TRUE(promoted == ready[0] || promoted == ready[1]);
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 2);
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances + 1
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    const auto waitingReady = promoted == ready[0] ? ready[1]
                                                   : ready[0];
    ASSERT_TRUE(hasDurableTick(s, ordinary));
    ASSERT_TRUE(hasDurableTick(s, waitingReady));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(ordinary)->image,
        blocked->directory->find(ordinary)->image
    );
    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    EXPECT_EQ(heldRoom(), ordinary);
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 3);
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances + 1
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_TRUE(hasDurableTick(s, waitingReady));
    EXPECT_EQ(
        a.activations.size() + b.activations.size(),
        activations
    );
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
    a.holdAllMatching = b.holdAllMatching = false;
    releaseHeld();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       rooms.begin(),
                       rooms.end(),
                       [&](auto id)
                       {
                           return snapshot->directory->find(id)
                                      ->image.logicalTick >
                                  blocked->directory->find(id)
                                      ->image.logicalTick;
                       }
                   );
        }
    ));
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
}

TEST(
    RoomCoordinator,
    ColdFirstRosterDispatchAdvancesOnceThenOrdinaryKeepsNextDataTurn
)
{
    Stack s(4);
    s.stopCoordinator();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct ReleaseRepliesAndStop
    {
        Stack& stack;
        ReplyProxy& a;
        ReplyProxy& b;
        ~ReleaseRepliesAndStop()
        {
            a.holdAllMatching = b.holdAllMatching = false;
            a.releaseAllMatching();
            b.releaseAllMatching();
            stack.stopCoordinator();
        }
    } cleanup{s, a, b};
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorProbe = 1000ms;
    constexpr auto budget = 8 * arena::internal_rpc::Client::maxFrame;
    s.openCoordinator(64, budget);
    qualifyMethodFixtureClock(s);
    const std::array warm{s.manual(7, 1), s.manual(10, 2)};
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id)
                       {
                           const auto* route = snapshot->directory
                                                   ->find(id);
                           return route && route->inbox.empty() &&
                                  route->image.logicalTick > 0;
                       }
                   );
        }
    ));
    for (const auto id : warm)
        ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 1u);
    const auto activations = a.activations.size() +
                             b.activations.size();
    const auto attempts = a.executeAttempts + b.executeAttempts;
    const auto before = s.coordinator->stats();
    a.holdAllMatching = b.holdAllMatching = true;
    const auto heldCount = [&]
    { return a.heldMatching.size() + b.heldMatching.size(); };
    const auto heldRoom = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        arena::rpc::Response envelope;
        arena::room::ExecuteReply reply;
        if (envelope.ParseFromString(
                proxy.heldMatching.front()->response
            ) &&
            envelope.status() == arena::rpc::OK &&
            reply.ParseFromString(envelope.payload()))
            return RoomIdentity{
                reply.image().room_id(),
                reply.image().incarnation()};
        ADD_FAILURE() << "invalid real Execute response";
        return RoomIdentity{};
    };
    const auto releaseHeld = [&]
    {
        auto& proxy = a.heldMatching.empty() ? b : a;
        proxy.releaseMatching();
    };
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return heldCount() == 1 &&
                   s.coordinator->stats().dataByteRejected >
                       before.dataByteRejected &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id) { return hasDurableTick(s, id); }
                   );
        }
    ));
    const auto gate = heldRoom();
    ASSERT_TRUE(gate == warm[0] || gate == warm[1]);
    const auto ordinary = gate == warm[0] ? warm[1] : warm[0];
    const auto older = s.authority->snapshot();
    ASSERT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);

    // Create uses the real Control lane while the ordinary Execute
    // retains its Data loan. Neither new image has been activated.
    // Keep the ordinary successor next in circular order after
    // inserting both competing routes.
    const std::uint64_t firstCold = gate == warm[0] ? 11 : 8;
    std::array<RoomIdentity, 2> cold;
    for (std::size_t i = 0; i < cold.size(); ++i)
    {
        cold[i] = s.reserve(firstCold + i);
        ASSERT_TRUE(s.until(
            [&] {
                return s.authority->snapshot()->directory->find(
                    cold[i]
                );
            }
        ));
        s.join(cold[i], 3 + i);
    }
    for (const auto id : cold)
    {
        const auto snapshot = s.authority->snapshot();
        const auto* route = snapshot->directory->find(id);
        ASSERT_FALSE(older->directory->find(id));
        ASSERT_EQ(route->image.logicalTick, 0u);
        ASSERT_TRUE(route->inbox.empty());
        ASSERT_TRUE(route->receipts.empty());
        ASSERT_FALSE(route->handoff);
        ASSERT_TRUE(snapshot->roomImages.at(id)->actor.players.empty()
        );
        ASSERT_EQ(a.activationCount(id) + b.activationCount(id), 0u);
    }
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return heldCount() == 1 &&
                   std::all_of(
                       cold.begin(),
                       cold.end(),
                       [&](auto id) { return hasDurableTick(s, id); }
                   );
        }
    ));
    const auto blocked = s.authority->snapshot();
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 1);
    EXPECT_EQ(
        a.activations.size() + b.activations.size(),
        activations
    );
    for (const auto id : cold)
    {
        const auto* route = blocked->directory->find(id);
        ASSERT_EQ(route->image.logicalTick, 0u);
        ASSERT_EQ(route->inbox.size(), 1u);
        ASSERT_EQ(
            route->inbox.front().operation.kind,
            RoomIngressKind::Tick
        );
        ASSERT_EQ(route->inbox.front().operation.tick, 1u);
        ASSERT_FALSE(route->handoff);
    }

    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    const auto promoted = heldRoom();
    ASSERT_TRUE(promoted == cold[0] || promoted == cold[1]);
    const auto waitingCold = promoted == cold[0] ? cold[1] : cold[0];
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 2);
    EXPECT_EQ(
        a.activationCount(promoted) + b.activationCount(promoted),
        1u
    );
    EXPECT_EQ(
        a.activationCount(waitingCold) +
            b.activationCount(waitingCold),
        0u
    );
    EXPECT_EQ(
        s.coordinator->stats().firstRosterDispatchAdvances,
        before.firstRosterDispatchAdvances + 1
    );
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    ASSERT_TRUE(hasDurableTick(s, ordinary));
    ASSERT_TRUE(hasDurableTick(s, waitingCold));
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(ordinary)->image,
        blocked->directory->find(ordinary)->image
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(promoted)->image,
        blocked->directory->find(promoted)->image
    );

    // Another eligible first roster cannot consume a second advance
    // before this known older ordinary cutoff gets its next turn.
    releaseHeld();
    ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
    EXPECT_EQ(heldRoom(), ordinary);
    EXPECT_EQ(a.executeAttempts + b.executeAttempts, attempts + 3);
    EXPECT_EQ(
        s.coordinator->stats().firstRosterDispatchAdvances,
        before.firstRosterDispatchAdvances + 1
    );
    EXPECT_EQ(
        s.coordinator->stats().readyDispatchAdvances,
        before.readyDispatchAdvances
    );
    EXPECT_EQ(
        a.activationCount(waitingCold) +
            b.activationCount(waitingCold),
        0u
    );
    EXPECT_GT(s.coordinator->stats().dataBytes, budget / 2);
    EXPECT_TRUE(hasDurableTick(s, waitingCold));
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
    a.holdAllMatching = b.holdAllMatching = false;
    releaseHeld();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            const auto snapshot = s.authority->snapshot();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.rpcPhysicalCalls && !stats.walInflight &&
                   !stats.dataBytes &&
                   std::all_of(
                       cold.begin(),
                       cold.end(),
                       [&](auto id)
                       {
                           const auto* route = snapshot->directory
                                                   ->find(id);
                           return route->image.logicalTick == 1 &&
                                  route->inbox.empty() &&
                                  snapshot->roomImages.at(id)
                                          ->actor.players.size() == 1;
                       }
                   ) &&
                   std::all_of(
                       warm.begin(),
                       warm.end(),
                       [&](auto id)
                       {
                           return snapshot->directory->find(id)
                                      ->image.logicalTick >
                                  blocked->directory->find(id)
                                      ->image.logicalTick;
                       }
                   );
        }
    ));
    for (const auto id : cold)
        EXPECT_EQ(a.activationCount(id) + b.activationCount(id), 1u);
    EXPECT_EQ(s.coordinator->stats().rejected, before.rejected);
    EXPECT_LE(s.coordinator->stats().dataBytesPeak, budget);
}

TEST(
    RoomCoordinator,
    ProfiledJ4ColdControlAndExecuteShareOnePhysicalWorkerBudget
)
{
    Stack s(4, authorityCodecMaxBytes, 4);
    s.stopCoordinator();
    configureExactWorkerProfiles(s);
    s.openCoordinator();
    const auto first = s.manual(7, 1), second = s.manual(8, 2);
    ASSERT_EQ(
        *RoomClient::nodeOf(
            s.authority->snapshot()->directory->find(first)->owner
        ),
        "room-a"
    );
    ASSERT_EQ(
        *RoomClient::nodeOf(
            s.authority->snapshot()->directory->find(second)->owner
        ),
        "room-a"
    );
    s.stopCoordinator();
    const auto firstInput = s.input(first, 1, 1),
               secondInput = s.input(second, 1, 2);
    qualifyMethodFixtureClock(s);
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&] {
            return hasDurableTick(s, first) &&
                   hasDurableTick(s, second);
        }
    ));
    const auto before = s.authority->snapshot();
    ReplyProxy proxy(s.io, s.a->port());
    ReleaseMethodRepliesAndStop cleanup{s, proxy};
    s.proxyA = proxy.port();
    s.reload(true);
    proxy.holdMethod = "room.activate";
    proxy.holdAllMatching = true;
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !proxy.heldMatching.empty() &&
                   s.coordinator->stats().healthyWorkers == 1;
        }
    ));
    const auto rejected = s.coordinator->stats().rejected;
    const auto probes = proxy.probes;
    ASSERT_TRUE(s.until([&] { return proxy.probes > probes; }));
    // Worker J4 permits two Control jobs. Co conservatively admits
    // only one.
    EXPECT_EQ(proxy.activations.size(), 1u);
    ASSERT_EQ(proxy.heldMatching.size(), 1u);
    EXPECT_EQ(proxy.executeAttempts, 0u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(first)->image,
        before->directory->find(first)->image
    );
    EXPECT_EQ(
        s.authority->snapshot()
            ->directory->find(second)
            ->nextSequence,
        before->directory->find(second)->nextSequence
    );
    proxy.holdMethod = "room.execute";
    proxy.releaseAllMatching();
    ASSERT_TRUE(s.until([&] { return proxy.heldMatching.size() == 2; }
    ));
    ASSERT_EQ(proxy.executeAttempts, 2u);
    EXPECT_EQ(proxy.activations.size(), 2u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    const auto createdBefore = s.coordinator->stats().created;
    qualifyMethodFixtureClock(s);
    const auto empty = s.reserve(9);
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()->directory->find(empty) !=
                       nullptr &&
                   s.coordinator->stats().created ==
                       createdBefore + 1;
        }
    ));
    EXPECT_EQ(s.coordinator->stats().created, createdBefore + 1);
    // Two retained Execute RPCs leave the third joint slot for actual
    // Create.
    EXPECT_EQ(proxy.heldMatching.size(), 2u);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(first)->image,
        before->directory->find(first)->image
    );
    const auto emptyRoute = *s.authority->snapshot()->directory->find(
        empty
    );
    proxy.holdNextHint = true;
    s.transact(
        [&](auto& work, auto complete)
        {
            work.roomChanges.push_back(RoomRetire{
                empty,
                emptyRoute.owner,
                emptyRoute.ownerEpoch,
                emptyRoute.image.cursor,
                roomImageFingerprint(empty, emptyRoute.image)});
            auto* pending = work.meta.mutable_pending_rooms();
            for (int index = pending->size(); index-- > 0;)
                if (pending->Get(index).room_id() == empty.room)
                    pending->DeleteSubrange(index, 1);
            Stack::capture(complete);
        }
    );
    ASSERT_TRUE(s.until([&] { return bool(proxy.held); }));
    ASSERT_EQ(proxy.held->method, "room.retire");
    arena::rpc::Response retired;
    ASSERT_TRUE(retired.ParseFromString(proxy.held->response));
    // Create returns an image without installing a Worker cache
    // record. Cleanup of this never-activated empty room must report
    // NOT_FOUND.
    ASSERT_EQ(retired.status(), arena::rpc::NOT_FOUND);
    const auto heldRevision = s.authority->snapshot()->revision;
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    proxy.releaseAllMatching();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return lobbySyncEntered.load() && stats.walInflight > 0 &&
                   stats.queuedDataActions == 0 &&
                   stats.queuedControlActions == 0 &&
                   stats.rpcInflight == 1 && stats.inflight == 3;
        }
    ));
    EXPECT_EQ(s.authority->snapshot()->revision, heldRevision);
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(first)
                     ->receipts.at(firstInput)
                     .applied);
    s.coordinator->stop();
    EXPECT_FALSE(s.coordinator->stats().stopped);
    // Client stop cancels the local Hint RPC even while its remote
    // reply is held. The already-submitted Data WAL must still drain.
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.rpcInflight == 0 &&
                   stats.cacheHintInflight == 0;
        }
    ));
    EXPECT_GT(s.coordinator->stats().dataBytes, 0u);
    EXPECT_GT(s.coordinator->stats().walInflight, 0u);
    EXPECT_FALSE(s.coordinator->stats().stopped);
    EXPECT_EQ(s.authority->snapshot()->revision, heldRevision);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(first)->image,
        before->directory->find(first)->image
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(second)->image,
        before->directory->find(second)->image
    );
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(first)
                     ->receipts.at(firstInput)
                     .applied);
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(second)
                     ->receipts.at(secondInput)
                     .applied);
    pause.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return stats.stopped && stats.dataBytes == 0 &&
                   stats.walInflight == 0 && stats.inflight == 0 &&
                   stats.rpcInflight == 0 &&
                   stats.cacheHintInflight == 0;
        }
    ));
    EXPECT_TRUE(s.authority->snapshot()
                    ->directory->find(first)
                    ->receipts.at(firstInput)
                    .applied);
    EXPECT_TRUE(s.authority->snapshot()
                    ->directory->find(second)
                    ->receipts.at(secondInput)
                    .applied);
    // These late proxy bytes are cleanup only; the local RPC already
    // completed exactly once through cancellation.
    proxy.release();
    EXPECT_TRUE(s.coordinator->stats().stopped);
    EXPECT_EQ(s.coordinator->stats().rpcInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().cacheHintInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
}

TEST(
    RoomCoordinator,
    ProfiledJ1ColdActivationDefersExecuteWithoutBurningTheCutoff
)
{
    Stack s(2, authorityCodecMaxBytes, 1);
    s.stopCoordinator();
    configureExactWorkerProfiles(s);
    s.openCoordinator();
    const auto id = s.manual(7, 1);
    s.stopCoordinator();
    const auto input = s.input(id, 1, 1);
    qualifyMethodFixtureClock(s);
    s.authority->requestTick();
    ASSERT_TRUE(s.until([&] { return hasDurableTick(s, id); }));
    const auto before = *s.authority->snapshot()->directory->find(id);
    ReplyProxy proxy(s.io, s.a->port());
    ReleaseMethodRepliesAndStop cleanup{s, proxy};
    s.proxyA = proxy.port();
    s.reload(true);
    proxy.holdMethod = "room.activate";
    proxy.holdAllMatching = true;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return proxy.heldMatching.size() == 1; }
    ));
    const auto rejected = s.coordinator->stats().rejected;
    const auto domain = s.now();
    EXPECT_EQ(proxy.executeAttempts, 0u);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->nextSequence,
        before.nextSequence
    );
    proxy.holdMethod = "room.execute";
    proxy.releaseAllMatching();
    ASSERT_TRUE(s.until([&] { return proxy.heldMatching.size() == 1; }
    ));
    ASSERT_EQ(proxy.heldMatching.front()->method, "room.execute");
    EXPECT_EQ(s.now(), domain);
    EXPECT_EQ(proxy.activationCount(id), 1u);
    EXPECT_EQ(proxy.executeAttempts, 1u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    EXPECT_FALSE(s.authority->snapshot()
                     ->directory->find(id)
                     ->receipts.at(input)
                     .applied);
    proxy.releaseAllMatching();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                ->directory->find(id)
                ->receipts.at(input)
                .applied;
        }
    ));
    const auto* after = s.authority->snapshot()->directory->find(id);
    EXPECT_EQ(after->nextSequence, before.nextSequence);
    EXPECT_EQ(after->image.logicalTick, before.image.logicalTick + 1);
    EXPECT_EQ(
        s.authority->snapshot()
            ->roomImages.at(id)
            ->actor.players.front()
            .sequence,
        1u
    );
    EXPECT_EQ(proxy.executeAttempts, 1u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    s.stopCoordinator();
}

TEST(
    RoomCoordinator,
    ConcurrentPublicWakeAndStopSealBeforeAuthorityRelease
)
{
    std::string pattern = "/tmp/arena-co-wake-stop-XXXXXX";
    std::vector<char> text(pattern.begin(), pattern.end());
    text.push_back(0);
    auto* created = ::mkdtemp(text.data());
    ASSERT_NE(created, nullptr);
    const std::filesystem::path directory(created);
    bool removable = true;
    struct DirectoryCleanup
    {
        const std::filesystem::path& path;
        bool& removable;
        ~DirectoryCleanup()
        {
            if (!removable)
            {
                ADD_FAILURE() << "owned wake-stop directory retained "
                                 "after incomplete drain: "
                              << path;
                return;
            }
            std::error_code error;
            std::filesystem::remove_all(path, error);
            EXPECT_FALSE(error);
        }
    } directoryCleanup{directory, removable};
    boost::asio::io_context io;
    auto work = boost::asio::make_work_guard(io);
    std::unique_ptr<service::room::RoomWorker> worker;
    std::shared_ptr<Authority> authority;
    std::unique_ptr<RoomCoordinator> coordinator;
    const auto drive = [&](const std::function<bool()>& ready)
    {
        const auto end = Authority::Clock::now() + 4s;
        while (!ready() && Authority::Clock::now() < end)
        {
            // Only this main thread ever runs or restarts this
            // executor.
            io.restart();
            io.run_for(1ms);
        }
        return ready();
    };
    struct DrainOwners
    {
        boost::asio::io_context& io;
        const decltype(drive)& runUntil;
        std::unique_ptr<service::room::RoomWorker>& worker;
        std::shared_ptr<Authority>& authority;
        std::unique_ptr<RoomCoordinator>& coordinator;
        bool& removable;
        ~DrainOwners() noexcept
        {
            bool drained = false;
            try
            {
                if (coordinator)
                    coordinator->stop();
                const bool coDone = runUntil(
                    [&] {
                        return !coordinator ||
                               coordinator->stats().stopped;
                    }
                );
                if (worker)
                    worker->stop();
                if (authority)
                    authority->stop();
                const bool ownedDone = runUntil(
                    [&]
                    {
                        return (!worker ||
                                (worker->stats().stopped &&
                                 worker->stats().journalClosed)) &&
                               (!authority ||
                                (authority->stats().stopped &&
                                 authority->stats().journal.closed));
                    }
                );
                drained = coDone && ownedDone;
                EXPECT_TRUE(drained);
            }
            catch (...)
            {
                ADD_FAILURE() << "owned wake-stop cleanup raised";
            }
            if (!drained)
                io.stop();
            coordinator.reset();
            authority.reset();
            worker.reset();
            removable = drained;
        }
    } cleanup{io, drive, worker, authority, coordinator, removable};
    removable = false;
    const auto wallNow = [] { return std::int64_t{1700000000}; };
    service::room::RoomWorker::Config workerConfig;
    workerConfig.nodeId = "wake-room";
    workerConfig.token = std::string(48, 'R');
    workerConfig.directory = directory / "worker";
    workerConfig.computeThreads = 2;
    worker = std::make_unique<service::room::RoomWorker>(
        io.get_executor(),
        workerConfig
    );
    Authority::Config authorityConfig;
    authorityConfig.bootId = "wake-stop-fixture";
    authorityConfig.autoTicks = false;
    authorityConfig.wallNow = wallNow;
    authorityConfig.journal.directory = directory / "authority";
    authority = std::make_shared<Authority>(
        io.get_executor(),
        authorityConfig
    );
    ASSERT_TRUE(drive(
        [&]
        { return authority->stats().ready && worker->stats().ready; }
    ));
    std::atomic<std::size_t> wakeCalls{0}, stopCalls{0};
    for (unsigned round = 0; round < 4; ++round)
    {
        RoomCoordinator::Config config;
        config.wallNow = wallNow;
        config.client.token = workerConfig.token;
        config.client.nodes = {
            {workerConfig.nodeId,
             {boost::asio::ip::address_v4::loopback(),
              worker->port()}}};
        coordinator = std::make_unique<RoomCoordinator>(
            io.get_executor(),
            authority,
            config
        );
        ASSERT_TRUE(drive([&] { return coordinator->stats().ready; })
        );
        std::latch begin{1};
        std::atomic<bool> callerFailed{false};
        std::vector<std::thread> callers;
        bool released = false;
        struct JoinCallers
        {
            std::latch& begin;
            std::vector<std::thread>& callers;
            bool& released;
            void release()
            {
                if (!std::exchange(released, true))
                    begin.count_down();
            }
            void join()
            {
                release();
                for (auto& caller : callers)
                    if (caller.joinable())
                        caller.join();
            }
            ~JoinCallers()
            {
                join();
            }
        } join{begin, callers, released};
        auto* current = coordinator.get();
        callers.emplace_back(
            [&, current]
            {
                begin.wait();
                try
                {
                    for (unsigned index = 0; index < 256; ++index)
                    {
                        current->wake();
                        wakeCalls.fetch_add(
                            1,
                            std::memory_order_relaxed
                        );
                        if (index % 8 == 0)
                            std::this_thread::yield();
                    }
                }
                catch (...)
                {
                    callerFailed.store(true);
                }
            }
        );
        callers.emplace_back(
            [&, current]
            {
                begin.wait();
                try
                {
                    for (unsigned index = 0; index < 32; ++index)
                    {
                        current->stop();
                        stopCalls.fetch_add(
                            1,
                            std::memory_order_relaxed
                        );
                        std::this_thread::yield();
                    }
                }
                catch (...)
                {
                    callerFailed.store(true);
                }
            }
        );
        join.release();
        const bool stopped = drive(
            [&] { return coordinator->stats().stopped; }
        );
        join.join();
        ASSERT_FALSE(callerFailed.load());
        ASSERT_TRUE(stopped);
        const auto stats = coordinator->stats();
        EXPECT_TRUE(stats.stopped);
        EXPECT_EQ(stats.rpcInflight, 0u);
        EXPECT_EQ(stats.walInflight, 0u);
        EXPECT_EQ(stats.inflight, 0u);
        EXPECT_EQ(stats.dataBytes, 0u);
        if (round != 3)
            coordinator.reset();
    }
    EXPECT_EQ(wakeCalls.load(), 1024u);
    EXPECT_EQ(stopCalls.load(), 128u);
    worker->stop();
    authority->stop();
    ASSERT_TRUE(drive(
        [&]
        {
            return worker->stats().stopped &&
                   worker->stats().journalClosed &&
                   authority->stats().stopped &&
                   authority->stats().journal.closed;
        }
    ));
    // Release the fixture references after the coordinator stops.
    // Keep its wrapper alive to exercise the late-public-call boundary.
    worker.reset();
    authority.reset();
    bool quiet = false;
    io.restart();
    for (unsigned count = 0; count < 512; ++count)
        if (io.poll_one() == 0)
        {
            quiet = true;
            break;
        }
    ASSERT_TRUE(quiet);
    for (unsigned index = 0; index < 256; ++index)
    {
        coordinator->wake();
        if (index % 8 == 0)
            coordinator->stop();
    }
    // All owners have drained; these public calls must add no ready handler.
    io.restart();
    EXPECT_EQ(io.poll_one(), 0u);
    EXPECT_TRUE(coordinator->stats().stopped);
    EXPECT_EQ(coordinator->stats().rpcInflight, 0u);
    EXPECT_EQ(coordinator->stats().walInflight, 0u);
    EXPECT_EQ(coordinator->stats().inflight, 0u);
    RecordProperty("wake_stop_rounds", 4);
    RecordProperty(
        "foreign_wake_calls",
        std::to_string(wakeCalls.load())
    );
    RecordProperty(
        "foreign_stop_calls",
        std::to_string(stopCalls.load())
    );
    RecordProperty("io_threads", 1);
    RecordProperty("foreign_caller_threads", 2);
    RecordProperty("exact_gap_injection", "not performed");
    coordinator.reset();
}

TEST(
    RoomJobIndex, BorrowedLookupPreservesOwnedOrderingAndRetryIdentity
)
{
    using Key = service::lobby::detail::RoomJobKey;
    using View = service::lobby::detail::RoomJobKeyView;
    using Less = service::lobby::detail::RoomJobKeyLess;
    using Lane = service::lobby::detail::RoomJobLane;
    const auto max = std::numeric_limits<std::uint64_t>::max();
    const std::vector<std::string> owners{
        "",
        "worker:old",
        "worker:new",
        std::string(2048, 'u'),
        std::string("worker:a\0tail", 13),
        std::string("worker:a\0other", 14)};
    std::vector<Key> keys;
    for (const auto& owner : owners)
        for (const auto lane : {Lane::Data, Lane::Control})
        {
            keys.push_back({{7, 3}, owner, 1, lane});
            keys.push_back({{7, 3}, owner, max, lane});
            keys.push_back({{7, max}, owner, 1, lane});
            keys.push_back({{max, 3}, owner, 1, lane});
        }
    const auto view = [](const Key& key) {
        return View{key.room, key.owner, key.epoch, key.lane};
    };
    Less less;
    for (const auto& left : keys)
        for (const auto& right : keys)
        {
            const bool expected = left < right;
            EXPECT_EQ(less(left, view(right)), expected);
            EXPECT_EQ(less(view(left), right), expected);
            EXPECT_EQ(less(view(left), view(right)), expected);
        }
    std::map<Key, std::size_t> owned;
    std::map<Key, std::size_t, Less> borrowed;
    for (std::size_t index = 0; index != keys.size(); ++index)
    {
        owned.emplace(keys[index], index);
        borrowed.emplace(keys[index], index);
    }
    keys.push_back({{8, 3}, "absent", 2, Lane::Data});
    keys.push_back(
        {{7, 3},
         std::string("worker:a\0absent", 15),
         2,
         Lane::Control}
    );
    for (const auto& key : keys)
    {
        // The view is a length-qualified slice, not a C string.
        const std::string storage = "[" + key.owner + "]";
        const View query{
            key.room,
            std::string_view(storage).substr(1, key.owner.size()),
            key.epoch,
            key.lane};
        const auto expected = owned.find(Key{
            query.room,
            std::string(query.owner),
            query.epoch,
            query.lane});
        const auto actual = borrowed.find(query);
        ASSERT_EQ(actual == borrowed.end(), expected == owned.end());
        if (actual != borrowed.end())
        {
            EXPECT_EQ(actual->first, expected->first);
            EXPECT_EQ(actual->second, expected->second);
        }
    }
}

TEST(
    RoomJobIndex,
    BorrowedQueriesDoNotRetainStorageOrReleaseAnotherGeneration
)
{
    using Index = service::lobby::detail::RoomJobIndex;
    using Key = Index::Key;
    using View = service::lobby::detail::RoomJobKeyView;
    using Lane = Index::Lane;
    const RoomIdentity room{7, 3}, reincarnated{7, 4};
    const Key old{
        room,
        std::string("worker:old\0uuid", 15),
        1,
        Lane::Data};
    const Key next{room, std::string(2048, 'n'), 2, Lane::Data};
    const Key control{room, "worker:control", 1, Lane::Control};
    Index jobs;
    ASSERT_TRUE(jobs.insert(1, old));
    ASSERT_TRUE(jobs.insert(2, next));
    ASSERT_TRUE(jobs.insert(3, control));
    const auto* stable = jobs.find(2);
    ASSERT_NE(stable, nullptr);
    {
        std::string transient = next.owner;
        EXPECT_TRUE(jobs.contains(View{room, transient, 2, Lane::Data}
        ));
        transient.assign("not-an-owner");
        EXPECT_FALSE(
            jobs.contains(View{room, transient, 2, Lane::Data})
        );
    }
    EXPECT_TRUE(jobs.contains(next));
    EXPECT_TRUE(
        jobs.contains(View{room, "another-owner", 999, Lane::Control})
    );
    EXPECT_FALSE(jobs.contains(
        View{reincarnated, control.owner, 1, Lane::Control}
    ));
    EXPECT_FALSE(
        jobs.insert(4, {room, "replacement", 999, Lane::Control})
    );
    ASSERT_TRUE(jobs.insert(
        4,
        {reincarnated, "replacement", 999, Lane::Control}
    ));
    EXPECT_FALSE(jobs.release(1, reincarnated));
    EXPECT_TRUE(
        jobs.contains(View{room, old.owner, old.epoch, old.lane})
    );
    ASSERT_TRUE(jobs.release(1, room));
    EXPECT_FALSE(jobs.release(1, room));
    EXPECT_FALSE(
        jobs.contains(View{room, old.owner, old.epoch, old.lane})
    );
    EXPECT_TRUE(
        jobs.contains(View{room, next.owner, next.epoch, next.lane})
    );
    EXPECT_EQ(jobs.find(2), stable);
    EXPECT_EQ(*stable, next);
    ASSERT_TRUE(jobs.release(3, room));
    ASSERT_TRUE(
        jobs.insert(5, {room, "replacement", 999, Lane::Control})
    );
    EXPECT_FALSE(jobs.release(3, room));
    EXPECT_TRUE(jobs.contains(
        View{room, control.owner, control.epoch, Lane::Control}
    ));
    ASSERT_TRUE(jobs.release(2, room));
    ASSERT_TRUE(jobs.release(4, reincarnated));
    ASSERT_TRUE(jobs.release(5, room));
    EXPECT_TRUE(jobs.empty());
}

TEST(
    RoomCoordinator,
    FullExecuteMethodKeepsColdDataCutoffUntilActualRepliesDrain
)
{
    Stack s(6, authorityCodecMaxBytes, 4);
    s.stopCoordinator();
    configureExactWorkerProfiles(s);
    s.openCoordinator();
    std::vector<RoomIdentity> ids;
    for (std::uint64_t index = 0; index != 3; ++index)
    {
        qualifyMethodFixtureClock(s);
        ids.push_back(s.manual(7 + index, 1 + index));
    }
    s.stopCoordinator();
    std::vector<std::string> inputs;
    for (std::size_t index = 0; index != ids.size(); ++index)
    {
        ASSERT_EQ(
            *RoomClient::nodeOf(s.authority->snapshot()
                                    ->directory->find(ids[index])
                                    ->owner),
            "room-a"
        );
        inputs.push_back(s.input(ids[index], 1, 1 + index));
    }
    qualifyMethodFixtureClock(s);
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](auto id) { return hasDurableTick(s, id); }
            );
        }
    ));
    const auto before = s.authority->snapshot();
    ReplyProxy proxy(s.io, s.a->port());
    ReleaseMethodRepliesAndStop cleanup{s, proxy};
    s.proxyA = proxy.port();
    s.reload(true);
    proxy.holdMethod = "room.execute";
    proxy.holdAllMatching = true;
    s.openCoordinator();
    const auto rejected = s.coordinator->stats().rejected;
    ASSERT_TRUE(s.until(
        [&]
        {
            return proxy.heldMatching.size() == 2 &&
                   proxy.activations.size() == 3 &&
                   s.coordinator->stats().rpcInflight == 2;
        }
    ));
    std::set<RoomIdentity> heldRooms;
    for (const auto& peer : proxy.heldMatching)
    {
        arena::rpc::Response frame;
        arena::room::ExecuteReply reply;
        ASSERT_TRUE(frame.ParseFromString(peer->response));
        ASSERT_EQ(frame.status(), arena::rpc::OK);
        ASSERT_TRUE(reply.ParseFromString(frame.payload()));
        ASSERT_TRUE(heldRooms
                        .insert(
                            {reply.image().room_id(),
                             reply.image().incarnation()}
                        )
                        .second);
    }
    ASSERT_EQ(heldRooms.size(), 2u);
    const auto deferred = std::find_if(
        ids.begin(),
        ids.end(),
        [&](auto id) { return !heldRooms.contains(id); }
    );
    ASSERT_NE(deferred, ids.end());
    // Cold Activate is Worker Control even though this work holds a
    // Co Data token.
    for (const auto id : ids)
        EXPECT_EQ(proxy.activationCount(id), 1u);
    const auto probes = proxy.probes;
    ASSERT_TRUE(s.until([&] { return proxy.probes > probes; }));
    EXPECT_EQ(proxy.executeAttempts, 2u);
    EXPECT_EQ(proxy.heldMatching.size(), 2u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    for (std::size_t index = 0; index != ids.size(); ++index)
    {
        const auto* route = s.authority->snapshot()->directory->find(
            ids[index]
        );
        ASSERT_NE(route, nullptr);
        EXPECT_EQ(
            route->image,
            before->directory->find(ids[index])->image
        );
        EXPECT_EQ(
            route->nextSequence,
            before->directory->find(ids[index])->nextSequence
        );
        EXPECT_FALSE(route->receipts.at(inputs[index]).applied);
        EXPECT_TRUE(hasDurableTick(s, ids[index]));
    }
    EXPECT_EQ(s.coordinator->stats().walInflight, 0u);
    const auto frozen = s.now();
    const auto blockedView = s.authority->snapshot();
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    auto released = std::move(proxy.heldMatching.back());
    proxy.heldMatching.pop_back();
    released->send();
    ASSERT_TRUE(s.until(
        [&]
        {
            return lobbySyncEntered.load() &&
                   proxy.executeAttempts == 3 &&
                   proxy.heldMatching.size() == 2 &&
                   s.coordinator->stats().walInflight != 0;
        }
    ));
    // A returned physical RPC permit must wake this same semantic
    // view before any Authority WAL acknowledgement can publish.
    EXPECT_EQ(s.authority->snapshot(), blockedView);
    EXPECT_EQ(proxy.activations.size(), 3u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    for (std::size_t index = 0; index != ids.size(); ++index)
        EXPECT_FALSE(s.authority->snapshot()
                         ->directory->find(ids[index])
                         ->receipts.at(inputs[index])
                         .applied);
    pause.release();
    proxy.holdAllMatching = false;
    proxy.releaseAllMatching();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto view = s.authority->snapshot();
            return std::all_of(
                       ids.begin(),
                       ids.end(),
                       [&](auto id)
                       {
                           const auto index = static_cast<
                               std::size_t>(
                               std::find(ids.begin(), ids.end(), id) -
                               ids.begin()
                           );
                           return view->directory->find(id)
                               ->receipts.at(inputs[index])
                               .applied;
                       }
                   ) &&
                   !s.coordinator->stats().inflight &&
                   !s.coordinator->stats().rpcInflight &&
                   !s.coordinator->stats().walInflight;
        }
    ));
    EXPECT_EQ(s.now(), frozen);
    EXPECT_EQ(proxy.executeAttempts, 3u);
    EXPECT_EQ(s.coordinator->stats().rejected, rejected);
    for (std::size_t index = 0; index != ids.size(); ++index)
    {
        const auto* route = s.authority->snapshot()->directory->find(
            ids[index]
        );
        EXPECT_EQ(
            route->image.logicalTick,
            before->directory->find(ids[index])->image.logicalTick + 1
        );
        EXPECT_EQ(
            route->image.cursor,
            before->directory->find(ids[index])->inbox.back().sequence
        );
        EXPECT_EQ(
            route->nextSequence,
            before->directory->find(ids[index])->nextSequence
        );
        EXPECT_EQ(proxy.activationCount(ids[index]), 1u);
    }
}

TEST(
    RoomCoordinator,
    ProfiledDataGateKeepsReceiptPruningWithoutDataOrExternalPublication
)
{
    Stack s(6, authorityCodecMaxBytes, 4);
    s.stopCoordinator();
    configureExactWorkerProfiles(s);
    s.openCoordinator();
    const auto id = s.manual();
    const auto input = s.input(id, 1);
    s.tick(id);
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto stats = s.coordinator->stats();
            return !stats.inflight && !stats.rpcInflight &&
                   !stats.walInflight;
        }
    ));
    const auto before = s.authority->snapshot();
    const auto receipt = before->directory->find(id)->receipts.at(
        input
    );
    ASSERT_TRUE(receipt.applied);
    ASSERT_FALSE(hasDurableTick(s, id));
    s.coordinator->wake();
    s.until([] { return false; }, 10ms);
    ASSERT_EQ(s.authority->snapshot(), before);
    const auto expires = Authority::Clock::time_point(
        std::chrono::nanoseconds(receipt.expiresAt)
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    expires - s.origin
                )
                    .count() +
                1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            return !s.authority->snapshot()
                        ->directory->find(id)
                        ->receipts.contains(input);
        }
    ));
    const auto after = s.authority->snapshot();
    EXPECT_GT(after->revision, before->revision);
    EXPECT_EQ(
        after->directory->controlRevision(),
        before->directory->controlRevision()
    );
    EXPECT_EQ(
        after->directory->find(id)->image,
        before->directory->find(id)->image
    );
    s.stopCoordinator();
}

namespace
{
enum class ProfiledWindowScenario
{
    Drain,
    Stop,
    Reject
};
void exerciseProfiledSubmissionWindow(ProfiledWindowScenario scenario)
{
    Stack s;
    const bool rejecting = scenario == ProfiledWindowScenario::Reject;
    const std::size_t roomCount = rejecting ? 3 : 9;
    std::vector<RoomIdentity> rooms;
    for (std::size_t index = 0; index < roomCount; ++index)
    {
        qualifyMethodFixtureClock(s);
        rooms.push_back(s.manual(7 + index, 1 + index));
    }
    s.stopCoordinator();
    std::vector<std::string> inputs;
    for (std::size_t index = 0; index < roomCount; ++index)
    {
        qualifyMethodFixtureClock(s);
        inputs.push_back(s.input(rooms[index], 1, 1 + index));
    }
    qualifyMethodFixtureClock(s);
    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            return std::all_of(
                       rooms.begin(),
                       rooms.end(),
                       [&](auto room)
                       { return hasDurableTick(s, room); }
                   ) &&
                   !s.authority->stats().pending;
        }
    ));
    if (rejecting)
    {
        s.authority->stop();
        ASSERT_TRUE(
            s.until([&] { return s.authority->stats().stopped; })
        );
        ASSERT_TRUE(s.authority->stats().journal.closed);
        s.authority.reset();
        Authority::Config config;
        config.bootId = "same-test-boot";
        config.journal.directory = s.directory / "lobby";
        config.autoTicks = false;
        config.rooms.maxPendingPerRoom = 256;
        config.rooms.maxRooms = 32;
        config.maxPending = 1;
        config.now = [&] { return s.now(); };
        config.wallNow = [] { return std::int64_t{1700000000}; };
        s.authority = std::make_shared<Authority>(
            s.io.get_executor(),
            std::move(config)
        );
        ASSERT_TRUE(s.until([&] { return s.authority->stats().ready; }
        ));
    }
    const auto before = s.authority->snapshot();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct ReleaseAndStop
    {
        Stack& stack;
        ReplyProxy& a;
        ReplyProxy& b;
        ~ReleaseAndStop()
        {
            a.holdAllMatching = b.holdAllMatching = false;
            a.releaseAllMatching();
            b.releaseAllMatching();
            stack.stopCoordinator();
        }
    } cleanup{s, a, b};
    a.holdAllMatching = b.holdAllMatching = true;
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    configureExactWorkerProfiles(s);
    s.reload();
    s.coordinatorProbe = 1000ms;
    qualifyMethodFixtureClock(s);
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&] {
            return a.heldMatching.size() + b.heldMatching.size() ==
                   roomCount;
        }
    ));
    const auto releaseRoom = [&](RoomIdentity room)
    {
        for (auto* proxy : {&a, &b})
            for (auto it = proxy->heldMatching.begin();
                 it != proxy->heldMatching.end();
                 ++it)
            {
                arena::rpc::Response response;
                arena::room::ExecuteReply reply;
                if (!response.ParseFromString((*it)->response) ||
                    response.status() != arena::rpc::OK ||
                    !reply.ParseFromString(response.payload()))
                    throw std::runtime_error(
                        "held Execute was not a real success"
                    );
                if (reply.image().room_id() == room.room &&
                    reply.image().incarnation() == room.incarnation)
                {
                    auto peer = std::move(*it);
                    proxy->heldMatching.erase(it);
                    peer->send();
                    return true;
                }
            }
        return false;
    };
    const auto applied = [&](std::size_t index)
    {
        return s.authority->snapshot()
            ->directory->find(rooms[index])
            ->receipts.at(inputs[index])
            .applied;
    };
    const auto rejectedBefore = s.coordinator->stats().rejected;
    constexpr auto
        wireBytesPerRoom = 4 * arena::internal_rpc::Client::maxFrame;
    constexpr std::size_t minRetainedBytesPerRoom = 4096;
    auto dataBytes = s.coordinator->stats().dataBytes;
    ASSERT_GE(
        dataBytes,
        roomCount * (wireBytesPerRoom + minRetainedBytesPerRoom)
    );
    LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
    const std::size_t submitted = rejecting ? 3 : 8;
    for (std::size_t index = 0; index < submitted; ++index)
    {
        ASSERT_GT(s.now() + 1s, Authority::Clock::now());
        ASSERT_TRUE(releaseRoom(rooms[index]));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return lobbySyncEntered.load() &&
                       stats.walInflight == index + 1 &&
                       s.authority->stats().pending ==
                           (rejecting ? 1 : index + 1) &&
                       stats.dataBytes < dataBytes;
            }
        )) << "submitted index="
           << index;
        const auto stats = s.coordinator->stats();
        // Still-held RPCs own their wire budget. Completed RPCs
        // retain their Apply budget until the FIFO can retire them.
        const auto held = roomCount - index - 1;
        EXPECT_GE(
            stats.dataBytes,
            held * wireBytesPerRoom +
                roomCount * minRetainedBytesPerRoom
        );
        dataBytes = stats.dataBytes;
        EXPECT_EQ(stats.rejected, rejectedBefore);
    }
    ::testing::Test::RecordProperty(
        "submissions_before_first_wal_ack",
        submitted
    );
    for (std::size_t index = 0; index < roomCount; ++index)
    {
        EXPECT_FALSE(applied(index));
        EXPECT_EQ(
            s.authority->snapshot()
                ->directory->find(rooms[index])
                ->image,
            before->directory->find(rooms[index])->image
        );
    }
    if (!rejecting)
    {
        ASSERT_TRUE(releaseRoom(rooms.back()));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.walInflight == 8 &&
                       stats.queuedDataActions == 1 &&
                       stats.rpcPhysicalCalls == 0 &&
                       stats.dataBytes < wireBytesPerRoom;
            }
        ));
        const auto stats = s.coordinator->stats();
        EXPECT_EQ(s.authority->stats().pending, 8u);
        EXPECT_EQ(stats.rejected, rejectedBefore);
        dataBytes = stats.dataBytes;
    }
    // Once every RPC retires, only queued or submitted Apply owners
    // retain byte credits, even if Authority refused later
    // submissions.
    EXPECT_GE(dataBytes, roomCount * minRetainedBytesPerRoom);
    EXPECT_LT(dataBytes, wireBytesPerRoom);
    if (scenario != ProfiledWindowScenario::Drain)
    {
        s.coordinator->stop();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.stopping &&
                       stats.queuedDataActions == 0 &&
                       (rejecting || stats.dataBytes < dataBytes);
            }
        ));
        const auto stats = s.coordinator->stats();
        EXPECT_FALSE(stats.stopped);
        EXPECT_EQ(stats.walInflight, submitted);
        EXPECT_GE(
            stats.dataBytes,
            submitted * minRetainedBytesPerRoom
        );
        EXPECT_EQ(
            stats.rejected,
            rejectedBefore + (rejecting ? 0 : 1)
        );
        if (rejecting)
            EXPECT_EQ(stats.dataBytes, dataBytes);
        dataBytes = stats.dataBytes;
    }
    if (rejecting)
    {
        // The two refused Applies still own their compact payloads
        // until the oldest real WAL is acknowledged.
        pause.release();
        ASSERT_TRUE(
            s.until([&] { return s.coordinator->stats().stopped; })
        );
        EXPECT_TRUE(applied(0));
        EXPECT_FALSE(applied(1));
        EXPECT_FALSE(applied(2));
        EXPECT_EQ(
            s.coordinator->stats().rejected,
            rejectedBefore + 2
        );
    }
    else
    {
        ASSERT_TRUE(pause.releaseAndRearm());
        ASSERT_TRUE(s.until([] { return lobbySyncEntered.load(); }));
        const std::size_t
            stillPending = scenario == ProfiledWindowScenario::Drain
                               ? 8
                               : 7;
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return applied(0) && stats.queuedDataActions == 0 &&
                       stats.walInflight == stillPending &&
                       stats.dataBytes < dataBytes;
            }
        ));
        for (std::size_t index = 1; index < roomCount; ++index)
        {
            EXPECT_FALSE(applied(index));
        }
        EXPECT_GE(
            s.coordinator->stats().dataBytes,
            stillPending * minRetainedBytesPerRoom
        );
        if (scenario == ProfiledWindowScenario::Stop)
        {
            EXPECT_FALSE(s.coordinator->stats().stopped);
        }
        // Draining the first slot refills the wrapped ring with
        // room9; room2..8 still require this second actual WAL
        // acknowledgement.
        pause.release();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                const auto
                    count = scenario == ProfiledWindowScenario::Stop
                                ? 8u
                                : 9u;
                for (std::size_t index = 0; index < count; ++index)
                    if (!applied(index))
                        return false;
                return !stats.walInflight && !stats.inflight &&
                       !stats.rpcInflight && !stats.dataBytes &&
                       (scenario != ProfiledWindowScenario::Stop ||
                        stats.stopped);
            }
        ));
        EXPECT_EQ(
            s.coordinator->stats().rejected,
            rejectedBefore +
                (scenario == ProfiledWindowScenario::Stop ? 1 : 0)
        );
        if (scenario == ProfiledWindowScenario::Stop)
        {
            EXPECT_FALSE(applied(8));
        }
        else
        {
            for (std::size_t index = 0; index < roomCount; ++index)
            {
                EXPECT_EQ(
                    s.authority->snapshot()
                        ->directory->find(rooms[index])
                        ->image.logicalTick,
                    before->directory->find(rooms[index])
                            ->image.logicalTick +
                        1
                );
            }
        }
    }
    EXPECT_EQ(s.coordinator->stats().walInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().inflight, 0u);
    EXPECT_EQ(s.coordinator->stats().rpcInflight, 0u);
    EXPECT_EQ(s.coordinator->stats().dataBytes, 0u);
    EXPECT_EQ(s.authority->stats().pending, 0u);
}
} // namespace

TEST(
    RoomCoordinator,
    ProfiledEightSubmissionsWrapOnlyAfterTheHeadWalAck
)
{
    exerciseProfiledSubmissionWindow(ProfiledWindowScenario::Drain);
}
TEST(
    RoomCoordinator,
    ProfiledStopDrainsEightWalLoansAndCancelsOnlyQueuedNinth
)
{
    exerciseProfiledSubmissionWindow(ProfiledWindowScenario::Stop);
}
TEST(
    RoomCoordinator,
    ProfiledLaterAdmissionFailuresRetainFifoAndDataBodies
)
{
    exerciseProfiledSubmissionWindow(ProfiledWindowScenario::Reject);
}

TEST(
    RoomCoordinator,
    CacheOptInReachesAllThreeClientsAndPhysicalStopDrains
)
{
    Stack s;
    s.stopCoordinator();
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct Cleanup
    {
        Stack& stack;
        ReplyProxy& a;
        ReplyProxy& b;
        ~Cleanup()
        {
            for (auto* proxy : {&a, &b})
            {
                proxy->holdNextHint = false;
                proxy->release();
            }
            stack.stopCoordinator();
        }
    } cleanup{s, a, b};
    s.proxyA = a.port();
    s.proxyB = b.port();
    s.reload();
    s.coordinatorCache = {1, 500ms};
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().healthyWorkers == 2; }
    ));
    const auto id = s.manual();
    const auto before = *s.authority->snapshot()->directory->find(id);
    const bool sourceA = *RoomClient::nodeOf(before.owner) ==
                         "room-a";
    auto& source = sourceA ? a : b;
    source.holdNextHint = true;
    auto prepared = std::make_shared<std::optional<
        std::expected<RoomHandoff, arena::rpc::Status>>>();
    ASSERT_TRUE(s.coordinator->startMigration(
        id,
        before.ownerEpoch,
        1,
        sourceA ? "room-b" : "room-a",
        s.now() + 1s,
        [prepared](auto result) { *prepared = std::move(result); }
    ));
    ASSERT_TRUE(s.until(
        [&]
        {
            return source.held && s.authority->snapshot()
                                          ->directory->find(id)
                                          ->ownerEpoch == 2;
        }
    ));
    std::set<std::string> methods;
    for (const auto* proxy : {&a, &b})
        for (const auto& [method, requested] : proxy->reuseRequests)
        {
            EXPECT_TRUE(requested) << method;
            methods.insert(method);
        }
    // Create/probe, Execute and Freeze use control, data and hint
    // clients.
    for (const auto* method :
         {"health.ready",
          "room.create",
          "room.execute",
          "room.freeze"})
        EXPECT_TRUE(methods.contains(method)) << method;
    EXPECT_GT(s.coordinator->stats().rpcPhysicalCalls, 0u);
    EXPECT_LE(s.coordinator->stats().rpcIdleConnections, 3u);
    s.coordinator->stop();
    EXPECT_FALSE(s.coordinator->stats().stopped);
    source.release();
    ASSERT_TRUE(s.until([&] { return s.coordinator->stats().stopped; }
    ));
    const auto ended = s.coordinator->stats();
    EXPECT_EQ(ended.rpcPhysicalCalls, 0u);
    EXPECT_EQ(ended.rpcPhysicalConnections, 0u);
    EXPECT_EQ(ended.rpcIdleConnections, 0u);
    EXPECT_EQ(ended.rpcPendingIdleHandlers, 0u);
}

namespace
{
std::size_t nativePrecheckDescriptors()
{
    return static_cast<std::size_t>(std::distance(
        std::filesystem::directory_iterator("/proc/self/fd"),
        std::filesystem::directory_iterator{}
    ));
}

void exerciseNativeDataCapacity(bool cache)
{
    const auto descriptors = nativePrecheckDescriptors();
    {
        Stack s(6);
        s.stopCoordinator();
        ReplyProxy proxy(s.io, s.a->port());
        ReleaseMethodRepliesAndStop cleanup{s, proxy};
        s.proxyA = proxy.port();
        s.reload(true);
        s.coordinatorProbe = 1000ms;
        s.coordinatorCache = {cache ? 1u : 0u, 100ms};
        s.openCoordinator(1);
        std::vector<RoomIdentity> ids;
        for (std::uint64_t index = 0; index != 3; ++index)
        {
            qualifyMethodFixtureClock(s);
            ids.push_back(s.manual(7 + index, 1 + index));
        }
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return !stats.inflight && !stats.rpcInflight &&
                       !stats.rpcPhysicalCalls &&
                       !stats.walInflight &&
                       std::none_of(
                           ids.begin(),
                           ids.end(),
                           [&](auto id)
                           { return hasDurableTick(s, id); }
                       );
            }
        ));
        // Confirm real owner qualification before the Data capacity
        // wave; independent control probes may still proceed.
        const auto probes = proxy.probes;
        ASSERT_TRUE(s.until([&] { return proxy.probes > probes; }));
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.healthyWorkers == 1 &&
                       !stats.rpcInflight && !stats.rpcPhysicalCalls;
            }
        ));
        const auto rejected = s.coordinator->stats().rejected;
        const auto attempts = proxy.executeAttempts;
        const auto activations = proxy.activations.size();
        proxy.holdMethod = "room.execute";
        proxy.holdAllMatching = true;
        std::vector<std::string> inputs;
        for (std::size_t index = 0; index != ids.size(); ++index)
            inputs.push_back(s.input(ids[index], 1, 1 + index));
        qualifyMethodFixtureClock(s);
        s.authority->requestTick();
        ASSERT_TRUE(s.until(
            [&]
            {
                return proxy.heldMatching.size() == 1 &&
                       std::all_of(
                           ids.begin(),
                           ids.end(),
                           [&](auto id)
                           { return hasDurableTick(s, id); }
                       );
            }
        ));
        const auto blocked = s.authority->snapshot();
        EXPECT_EQ(proxy.executeAttempts, attempts + 1);
        EXPECT_GE(s.coordinator->stats().rpcInflight, 1u);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        const auto charged = s.coordinator->stats().dataBytes;
        for (unsigned index = 0; index != 8; ++index)
        {
            s.coordinator->wake();
            s.io.restart();
            s.io.run_for(1ms);
        }
        EXPECT_EQ(s.authority->snapshot(), blocked);
        EXPECT_EQ(proxy.executeAttempts, attempts + 1);
        EXPECT_EQ(proxy.activations.size(), activations);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        EXPECT_EQ(s.coordinator->stats().dataBytes, charged);
        EXPECT_EQ(s.coordinator->stats().queuedDataActions, 0u);
        for (std::size_t index = 0; index != ids.size(); ++index)
            EXPECT_FALSE(blocked->directory->find(ids[index])
                             ->receipts.at(inputs[index])
                             .applied);

        LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
        proxy.releaseMatching();
        ASSERT_TRUE(s.until(
            [&]
            {
                return lobbySyncEntered.load() &&
                       proxy.executeAttempts == attempts + 2 &&
                       proxy.heldMatching.size() == 1;
            },
            500ms
        ));
        ASSERT_TRUE(lobbySyncEntered.load());
        ASSERT_EQ(proxy.executeAttempts, attempts + 2);
        ASSERT_EQ(proxy.heldMatching.size(), 1u);
        EXPECT_EQ(s.authority->snapshot(), blocked);
        EXPECT_EQ(proxy.activations.size(), activations);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        pause.release();
        proxy.holdAllMatching = false;
        proxy.releaseAllMatching();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto view = s.authority->snapshot();
                const auto stats = s.coordinator->stats();
                return std::all_of(
                           ids.begin(),
                           ids.end(),
                           [&](auto id)
                           {
                               const auto
                                   index = static_cast<std::size_t>(
                                       std::find(
                                           ids.begin(),
                                           ids.end(),
                                           id
                                       ) -
                                       ids.begin()
                                   );
                               return view->directory->find(id)
                                   ->receipts.at(inputs[index])
                                   .applied;
                           }
                       ) &&
                       !stats.inflight && !stats.rpcInflight &&
                       !stats.rpcPhysicalCalls && !stats.walInflight;
            }
        ));
        EXPECT_EQ(proxy.executeAttempts, attempts + ids.size());
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        s.stopCoordinator();
    }
    EXPECT_EQ(nativePrecheckDescriptors(), descriptors);
}
} // namespace

TEST(
    RoomCoordinator,
    LegacyNativeN1FillsMidPassAndResumesWithoutRejectedChurn
)
{
    exerciseNativeDataCapacity(false);
}
TEST(
    RoomCoordinator,
    CachedNativeN1DefersFullDataAndReopensTheSameSourceView
)
{
    exerciseNativeDataCapacity(true);
}

TEST(
    RoomCoordinator,
    NativeFullColdActivateUsesDataAndDoesNotHidePruneOrProbes
)
{
    const auto descriptors = nativePrecheckDescriptors();
    {
        Stack s(4);
        s.stopCoordinator();
        s.reload(true);
        s.openCoordinator();
        qualifyMethodFixtureClock(s);
        const auto first = s.manual(7, 1);
        const auto retained = s.input(first, 1, 1);
        s.tick(first);
        qualifyMethodFixtureClock(s);
        const auto second = s.manual(8, 2);
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return !stats.inflight && !stats.rpcInflight &&
                       !stats.walInflight;
            }
        ));
        s.stopCoordinator();
        const auto old = s.authority->snapshot();
        ASSERT_TRUE(
            old->directory->find(first)->receipts.at(retained).applied
        );
        const auto expires = Authority::Clock::time_point(
            std::chrono::nanoseconds(old->directory->find(first)
                                         ->receipts.at(retained)
                                         .expiresAt)
        );
        s.elapsed = std::chrono::duration_cast<
                        std::chrono::milliseconds>(expires - s.origin)
                        .count() +
                    1;
        s.input(first, 2, 1);
        s.input(second, 1, 2);
        s.authority->requestTick();
        ASSERT_TRUE(s.until(
            [&] {
                return hasDurableTick(s, first) &&
                       hasDurableTick(s, second);
            }
        ));
        const auto before = s.authority->snapshot();
        ReplyProxy proxy(s.io, s.a->port());
        ReleaseMethodRepliesAndStop cleanup{s, proxy};
        s.proxyA = proxy.port();
        s.reload(true);
        proxy.holdMethod = "room.activate";
        proxy.holdAllMatching = true;
        s.openCoordinator(1);
        ASSERT_TRUE(
            s.until([&] { return proxy.heldMatching.size() == 1; })
        );
        const auto probes = proxy.probes;
        ASSERT_TRUE(s.until(
            [&]
            {
                return proxy.probes > probes &&
                       !s.authority->snapshot()
                            ->directory->find(first)
                            ->receipts.contains(retained);
            },
            300ms
        ));
        EXPECT_EQ(proxy.activations.size(), 1u);
        EXPECT_EQ(proxy.executeAttempts, 0u);
        EXPECT_EQ(s.coordinator->stats().rejected, 0u);
        const auto after = s.authority->snapshot();
        EXPECT_GT(after->revision, before->revision);
        for (const auto id : {first, second})
        {
            EXPECT_EQ(
                after->directory->find(id)->image,
                before->directory->find(id)->image
            );
            EXPECT_TRUE(hasDurableTick(s, id));
        }
        s.coordinator->stop();
        proxy.holdAllMatching = false;
        proxy.releaseAllMatching();
        ASSERT_TRUE(
            s.until([&] { return s.coordinator->stats().stopped; })
        );
        const auto stopped = s.coordinator->stats();
        EXPECT_EQ(stopped.rpcPhysicalCalls, 0u);
        EXPECT_EQ(stopped.rpcPhysicalConnections, 0u);
        EXPECT_EQ(stopped.rpcPendingIdleHandlers, 0u);
        EXPECT_EQ(stopped.dataBytes, 0u);
        s.stopCoordinator();
    }
    EXPECT_EQ(nativePrecheckDescriptors(), descriptors);
}

namespace
{
void exerciseNativeStageCapacity(bool cache, bool legacy)
{
    const auto descriptors = nativePrecheckDescriptors();
    {
        Stack s(6);
        s.stopCoordinator();
        // One original owner isolates Stage from live-owner recovery.
        s.reload(true);
        std::vector<RoomIdentity> ids;
        if (!legacy)
        {
            s.openCoordinator();
            for (std::uint64_t index = 0; index != 3; ++index)
            {
                qualifyMethodFixtureClock(s);
                ids.push_back(s.manual(7 + index, 1 + index));
            }
            s.stopCoordinator();
        }
        ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
        struct Cleanup
        {
            Stack& stack;
            ReplyProxy& a;
            ReplyProxy& b;
            ~Cleanup()
            {
                for (auto* proxy : {&a, &b})
                {
                    proxy->holdAllMatching = false;
                    proxy->releaseAllMatching();
                }
                stack.stopCoordinator();
            }
        } cleanup{s, a, b};
        s.proxyA = a.port();
        s.proxyB = b.port();
        s.reload(legacy);
        s.coordinatorProbe = 1000ms;
        s.coordinatorCache = {cache ? 1u : 0u, 100ms};
        s.openCoordinator(1);
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto stats = s.coordinator->stats();
                return stats.healthyWorkers == (legacy ? 1u : 2u) &&
                       !stats.inflight && !stats.rpcInflight &&
                       !stats.rpcPhysicalCalls && !stats.walInflight;
            }
        ));
        for (auto* proxy : {&a, &b})
        {
            proxy->holdMethod = "room.stage";
            proxy->holdAllMatching = true;
        }
        qualifyMethodFixtureClock(s);
        const auto rejected = s.coordinator->stats().rejected;
        if (legacy)
        {
            // Seed valid tick-zero legacy values through the real
            // Authority transaction, preserving its policy and
            // ledger.
            s.transact(
                [](auto& work, auto complete)
                {
                    const auto& policy = work.legacyRooms.policy;
                    service::room::RuntimePolicy runtime{
                        policy.actor,
                        policy.maxPendingPerRoom,
                        policy.battleDurationTicks,
                        policy.readyTimeoutTicks,
                        policy.resultRetention.count() * 1'000'000};
                    for (std::uint64_t index = 0; index != 3; ++index)
                    {
                        const auto incarnation =
                            work.meta.incarnation_high_water() + 1;
                        auto image = service::room::RoomRuntime::
                            create(
                                arena::domain::RoomId{7 + index},
                                incarnation,
                                runtime
                            );
                        if (!image)
                            throw std::runtime_error(
                                "legacy Stage fixture image invalid"
                            );
                        work.meta.set_incarnation_high_water(
                            incarnation
                        );
                        work.legacyRooms.actors.push_back(image->actor
                        );
                        work.legacyRooms.roomCounters.push_back(
                            {image->actor.roomId, 0, true, {}}
                        );
                    }
                    Stack::capture(complete);
                }
            );
            for (const auto& actor :
                 s.authority->snapshot()->core.rooms.actors)
                ids.push_back(
                    {actor.roomId.value(), actor.incarnation}
                );
        }
        else
        {
            const auto target = s.b->stats().workerId;
            s.transact(
                [ids, target](auto& work, auto complete)
                {
                    const auto
                        deadline = std::chrono::duration_cast<
                                       std::chrono::nanoseconds>(
                                       work.now.time_since_epoch() +
                                       1s
                        )
                                       .count();
                    for (auto id : ids)
                    {
                        const auto& route = *work.base->directory
                                                 ->find(id);
                        work.roomChanges.push_back(RoomPrepare{
                            id,
                            route.ownerEpoch,
                            1,
                            target,
                            deadline});
                        work.roomChanges.push_back(
                            RoomFreeze{id, 1, true}
                        );
                    }
                    Stack::capture(complete);
                }
            );
        }
        ASSERT_EQ(ids.size(), 3u);
        const auto stageCount = [&]
        { return a.stages.size() + b.stages.size(); };
        const auto heldCount = [&]
        { return a.heldMatching.size() + b.heldMatching.size(); };
        ASSERT_TRUE(s.until([&] { return heldCount() == 1; }));
        const auto blocked = s.authority->snapshot();
        EXPECT_EQ(stageCount(), 1u);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        for (unsigned index = 0; index != 8; ++index)
        {
            s.coordinator->wake();
            s.io.restart();
            s.io.run_for(1ms);
        }
        // Counting wire frames alone would miss pre-TCP OVERLOADED
        // churn. A full native client must also leave rejected
        // intact.
        EXPECT_EQ(s.authority->snapshot(), blocked);
        EXPECT_EQ(stageCount(), 1u);
        EXPECT_EQ(heldCount(), 1u);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        // inflight includes both room jobs and transport deliveries.
        // rpcInflight is native logical work across three clients;
        // unrelated hint tails must not be mistaken for extra Stages.
        EXPECT_GE(s.coordinator->stats().rpcInflight, heldCount());

        LobbyWalPause pause(s.directory / "lobby" / "authority.wal");
        a.releaseMatching();
        b.releaseMatching();
        ASSERT_TRUE(s.until(
            [&]
            {
                return lobbySyncEntered.load() && stageCount() == 2 &&
                       heldCount() == 1;
            },
            500ms
        ));
        // The first genuine Stage completion is awaiting fdatasync.
        // The next candidate resumes against the identical source.
        EXPECT_EQ(s.authority->snapshot(), blocked);
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        for (const auto* proxy : {&a, &b})
            for (const auto& request : proxy->stages)
            {
                const RoomIdentity id{
                    request.image().room_id(),
                    request.image().incarnation()};
                EXPECT_EQ(request.version(), 1u);
                EXPECT_EQ(request.image().version(), 1u);
                EXPECT_EQ(request.owner_epoch(), legacy ? 1u : 2u);
                const auto transfer = std::string(
                                          legacy ? "initial-"
                                                 : "migration-"
                                      ) +
                                      std::to_string(id.room) + "-" +
                                      std::to_string(id.incarnation) +
                                      (legacy ? "" : "-1");
                EXPECT_EQ(request.transfer_id(), transfer);
                if (legacy)
                {
                    const auto values = splitLegacyRooms(
                        blocked->core.rooms
                    );
                    ASSERT_TRUE(values);
                    const auto found = std::find_if(
                        values->images.begin(),
                        values->images.end(),
                        [&](const auto& image)
                        {
                            return image.actor.roomId.value() ==
                                       id.room &&
                                   image.actor.incarnation ==
                                       id.incarnation;
                        }
                    );
                    ASSERT_NE(found, values->images.end());
                    const auto image = rw::packImage(*found, 0);
                    ASSERT_TRUE(image);
                    EXPECT_EQ(
                        request.image().SerializeAsString(),
                        image->SerializeAsString()
                    );
                    EXPECT_EQ(
                        request.worker_id(),
                        s.a->stats().workerId
                    );
                }
                else
                {
                    const auto* route = blocked->directory->find(id);
                    ASSERT_TRUE(route);
                    EXPECT_EQ(
                        request.worker_id(),
                        route->handoff->target
                    );
                    EXPECT_EQ(
                        request.image().opaque(),
                        route->image.checkpoint
                    );
                    EXPECT_EQ(
                        request.image().physical_tick(),
                        route->image.tick
                    );
                    EXPECT_EQ(
                        request.image().logical_tick(),
                        route->image.logicalTick
                    );
                    EXPECT_EQ(
                        request.image().cursor(),
                        route->image.cursor
                    );
                    EXPECT_EQ(
                        request.image().checksum(),
                        route->image.checksum
                    );
                    EXPECT_EQ(
                        request.image().fingerprint(),
                        roomImageFingerprint(id, route->image)
                    );
                }
            }
        pause.release();
        a.holdAllMatching = b.holdAllMatching = false;
        a.releaseAllMatching();
        b.releaseAllMatching();
        ASSERT_TRUE(s.until(
            [&]
            {
                const auto view = s.authority->snapshot();
                const auto stats = s.coordinator->stats();
                return std::all_of(
                           ids.begin(),
                           ids.end(),
                           [&](auto id)
                           {
                               const auto* route = view->directory
                                                       ->find(id);
                               return route &&
                                      (legacy ||
                                       (route->ownerEpoch == 2 &&
                                        route->handoff &&
                                        route->handoff->phase ==
                                            RoomMigrationPhase::
                                                Committed));
                           }
                       ) &&
                       !stats.inflight && !stats.rpcInflight &&
                       !stats.rpcPhysicalCalls && !stats.walInflight;
            }
        ));
        EXPECT_EQ(stageCount(), ids.size());
        EXPECT_EQ(s.coordinator->stats().rejected, rejected);
        if (legacy)
            EXPECT_TRUE(
                s.authority->snapshot()->core.rooms.actors.empty()
            );
        // Probes share the full control client, so they are expected
        // to resume only after Stage releases it.
        const auto probes = a.probes + b.probes;
        ASSERT_TRUE(
            s.until([&] { return a.probes + b.probes > probes; })
        );
        s.stopCoordinator();
    }
    EXPECT_EQ(nativePrecheckDescriptors(), descriptors);
}
} // namespace

TEST(
    RoomCoordinator,
    LegacyNativeN1DefersFrozenStageWithoutRejectedChurn
)
{
    exerciseNativeStageCapacity(false, false);
}
TEST(RoomCoordinator, CachedNativeN1ResumesFrozenStageOnTheSameSource)
{
    exerciseNativeStageCapacity(true, false);
}
TEST(
    RoomCoordinator, LegacyNativeN1DefersLegacyAdoptionBeforeEncoding
)
{
    exerciseNativeStageCapacity(false, true);
}
TEST(
    RoomCoordinator,
    CachedNativeN1ResumesLegacyAdoptionOnTheSameSource
)
{
    exerciseNativeStageCapacity(true, true);
}
