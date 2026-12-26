#include <functional>
#include <iostream>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "../../services/lobby/src/HotOfferAudit.h"
#include "../../services/lobby/src/HotReceiptSweep.h"
#include "lobby/LobbyService.h"
#include "lobby/ReplayArchive.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"
#include "rpc/Server.h"

namespace
{
std::atomic<bool> holdLobbySync{false}, lobbySyncHeld{false},
    failLobbySync{false};
std::mutex lobbySyncMutex;
std::condition_variable lobbySyncChanged;
bool releaseLobbySync{true};
std::string lobbySyncMarker;
void unblockLobbySync()
{
    std::lock_guard lock(lobbySyncMutex);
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
    const auto lobby = count > 0 &&
                       std::string_view(
                           path.data(),
                           static_cast<std::size_t>(count)
                       )
                           .ends_with("/lobby/authority.wal");
    if (lobby && holdLobbySync.load())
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
    if (lobby && failLobbySync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    return __real_fdatasync(descriptor);
}
namespace service::lobby
{
namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Server = arena::internal_rpc::Server;
namespace wire = arena::protocol;
namespace rpc = arena::rpc;
const std::string gatewayId(32, '1');
std::int64_t civilNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
    )
        .count();
}
/** @brief Auth/Storage are outer health/ID collaborators; all
 * WAL/Room paths are real. */
struct Harness
{
    boost::asio::io_context io;
    std::filesystem::path directory;
    LobbyService::Config config;
    std::unique_ptr<LobbyService> service;
    std::array<std::unique_ptr<::service::room::RoomWorker>, 2>
        workers;
    std::unique_ptr<Server> auth, storage;
    std::function<void()> rootHeartbeatStep;
    std::uint64_t nextId{1000};
    Harness()
    {
        std::string pattern = (std::filesystem::temp_directory_path(
                               ) /
                               "arena-hot-service-XXXXXX")
                                  .string();
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error(
                "cannot create private HOT fixture"
            );
        directory = pattern;
        Server::Config dependency;
        dependency.service = "auth";
        dependency.callerTokens = {{"lobby", std::string(48, 'a')}};
        Server::Handlers handlers;
        handlers.emplace(
            "health.ready",
            [](auto, auto, auto complete)
            {
                complete(arena::rpc::Response{});
                return Server::Cancellation{};
            }
        );
        auth = std::make_unique<Server>(
            io.get_executor(),
            dependency,
            handlers
        );
        dependency.service = "storage";
        dependency.callerTokens = {{"lobby", std::string(48, 's')}};
        handlers.emplace(
            "match.allocate_ids",
            [this](auto request, auto, auto complete)
            {
                arena::storage::AllocateIdsRequest input;
                arena::rpc::Response response;
                if (!input.ParseFromString(request.payload()) ||
                    !input.count())
                    response.set_status(rpc::INVALID_ARGUMENT);
                else
                {
                    arena::storage::AllocateIdsReply reply;
                    reply.set_first(nextId);
                    nextId += input.count();
                    reply.set_last(nextId - 1);
                    reply.SerializeToString(response.mutable_payload()
                    );
                }
                complete(std::move(response));
                return Server::Cancellation{};
            }
        );
        storage = std::make_unique<Server>(
            io.get_executor(),
            dependency,
            handlers
        );
        config.authority.journal.directory = directory / "lobby";
        std::filesystem::create_directories(
            config.authority.journal.directory
        );
        config.authority.bootId = "hot-service-test-boot";
        config.authority.wallNow = civilNow;
        config.authority.rooms.externalTicks = true;
        config.authority.rooms.externalSettlement = true;
        config.authority.rooms.battleDurationTicks = 20'000;
        config.auth.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            auth->port()};
        config.auth.token = std::string(48, 'a');
        config.storage.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            storage->port()};
        config.storage.token = std::string(48, 's');
        config.rooms.token = std::string(48, 'r');
        config.rooms.maxInflight = 32;
        config.rooms.timeout = 1s;
        config.maxJobs = 16;
        config.transportLease = 1s;
        config.normalAckObservation = true;
        config.hotOfferObservation = true;
        config.hotOfferPollBudget = 1;
        for (std::size_t index = 0; index < workers.size(); ++index)
        {
            ::service::room::RoomWorker::Config worker;
            worker.nodeId = index ? "room-b" : "room-a";
            worker.token = config.rooms.token;
            worker.directory = directory / worker.nodeId;
            workers[index] = std::make_unique<
                ::service::room::RoomWorker>(
                io.get_executor(),
                worker
            );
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
                "real HOT fixture workers not ready"
            );
    }
    template <class Predicate>
    bool
    until(Predicate predicate, std::chrono::milliseconds budget = 4s)
    {
        const auto end = Clock::now() + budget;
        while (!predicate() && Clock::now() < end)
        {
            if (rootHeartbeatStep)
                rootHeartbeatStep();
            io.restart();
            io.run_for(1ms);
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    void start()
    {
        service = std::make_unique<LobbyService>(
            io.get_executor(),
            config
        );
        if (!until(
                [&] {
                    return service->stats().initialized ||
                           service->stats().failed;
                }
            ) ||
            service->stats().failed ||
            !until([&] { return service->stats().ready; }))
            throw std::runtime_error(
                "HOT fixture recovery/readiness failed"
            );
    }
    void stop()
    {
        if (!service)
            return;
        service->stop();
        EXPECT_TRUE(until([&] { return service->stats().stopped; }));
        EXPECT_EQ(service->stats().active, 0u);
        EXPECT_EQ(service->stats().coordinatorPending, 0u);
        service.reset();
        io.restart();
        io.poll();
    }
    ~Harness()
    {
        unblockLobbySync();
        holdLobbySync = failLobbySync = false;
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
            EXPECT_EQ(worker->stats().rpcPeers, 0u);
            EXPECT_EQ(worker->stats().rpcActive, 0u);
            EXPECT_TRUE(worker->stats().journalClosed);
            worker.reset();
        }
        auth->stop();
        storage->stop();
        EXPECT_TRUE(until(
            [&] {
                return auth->stats().stopped &&
                       storage->stats().stopped;
            }
        ));
        auth.reset();
        storage.reset();
        io.restart();
        io.poll();
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);
    }
};

// Reuse the already validated public aggregate/codec/WAL/bootstrap
// sequence from LobbyServiceTest, without changing that frozen
// fixture or its tests. It creates all1001 real Playing rooms and
// contiguous tick0->tick2 replay.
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
HotOfferStatus hotStatus(Harness& h)
{
    auto reply = std::make_shared<
        std::optional<LobbyService::Result<HotOfferStatus>>>();
    auto admitted = h.service->hotOfferStatus(
        [reply](auto value) { reply->emplace(std::move(value)); }
    );
    if (!admitted || !h.until([&] { return reply->has_value(); }) ||
        !**reply)
        throw std::runtime_error("HOT scalar status failed");
    return ***reply;
}
NormalAckStatus normalStatus(Harness& h)
{
    auto reply = std::make_shared<
        std::optional<LobbyService::Result<NormalAckStatus>>>();
    auto admitted = h.service->normalAckStatus(
        [reply](auto value) { reply->emplace(std::move(value)); }
    );
    if (!admitted || !h.until([&] { return reply->has_value(); }) ||
        !**reply)
        throw std::runtime_error("NORMAL scalar status failed");
    return ***reply;
}
LobbyService::Result<NormalAckStatus>
arm(Harness& h, NormalAckManifest manifest)
{
    auto reply = std::make_shared<
        std::optional<LobbyService::Result<NormalAckStatus>>>();
    auto admitted = h.service->armNormalAck(
        manifest,
        [reply](auto value) { reply->emplace(std::move(value)); }
    );
    if (!admitted || !h.until([&] { return reply->has_value(); }))
        throw std::runtime_error("paired arm callback missing");
    return **reply;
}
arena::lobby::ExecuteRequest
input(RoomIdentity room, std::uint64_t sequence)
{
    arena::lobby::ExecuteRequest request;
    request.set_gateway_instance(gatewayId);
    request.set_connection_id(2001);
    request.set_player_id(2001);
    request.set_session_epoch(2001);
    request.mutable_message()->set_request_id(9000 + sequence);
    request.mutable_message()->set_msg_id(wire::MSG_ROOM_INPUT_REQUEST
    );
    auto* message = request.mutable_message()
                        ->mutable_room_input_request();
    message->set_actor_incarnation(room.incarnation);
    message->set_membership_epoch(1);
    message->set_seq(sequence);
    message->set_dx(sequence % 2 ? 1 : -1);
    return request;
}
std::string inputMarker(RoomIdentity room)
{
    service::room::RuntimeCommand command;
    command.kind = service::room::RuntimeCommandKind::Input;
    command.incarnation = room.incarnation;
    command.caller = service::room::RuntimeAuthorization{
        {arena::domain::PlayerId{2001},
         arena::domain::SessionId{2001},
         1},
        2001,
        2001,
        true};
    command.sequence = 1;
    command.dx = 1;
    const auto bytes = service::room::wire::encodeCommand(command);
    if (!bytes)
        throw std::runtime_error("cannot encode actual input marker");
    return *bytes;
}
std::size_t descriptors()
{
    return static_cast<std::size_t>(std::distance(
        std::filesystem::directory_iterator("/proc/self/fd"),
        std::filesystem::directory_iterator{}
    ));
}
std::uint64_t terminalCount(const HotOfferCounts& counts)
{
    return counts.applied + counts.gap + counts.duplicate +
           counts.stale + counts.conflict + counts.notMember +
           counts.invalid + counts.domainReject +
           counts.workerOverload + counts.malformedReceipt;
}
} // namespace

TEST(
    HotOfferService,
    ReceiptSweepRestartsAtZeroAndVisitsSwapRemovedTailOnce
)
{
    using Audit = detail::HotOfferAudit;
    using Receipt = Audit::Receipt;
    static_assert(
        sizeof(detail::HotReceiptSweep) == 2 * sizeof(std::size_t)
    );
    Audit audit;
    constexpr RoomIdentity room{71, 8};
    constexpr std::int64_t start = 1'000'000'000;
    const auto identity = Audit::Identity::make(
        room,
        101,
        201,
        301,
        401,
        "0123456789abcdef0123456789abcdef"
    );
    ASSERT_TRUE(identity);
    ASSERT_TRUE(audit.begin(*identity, start));
    const auto admit = [&](std::uint64_t sequence)
    {
        const auto token = audit.prepare(
            *identity,
            sequence,
            sequence % 2 ? 1 : -1,
            0
        );
        const auto due = start +
                         static_cast<std::int64_t>(sequence - 1) *
                             10'000;
        audit.finishOffer(token, due, due);
        audit.completeIngress(
            token,
            {Audit::Completion::WalAdmitted,
             Audit::ApiError::InvalidState,
             room,
             900 + sequence}
        );
    };
    for (std::uint64_t sequence = 1; sequence <= 5; ++sequence)
        admit(sequence);
    ASSERT_EQ(audit.awaitingCount(), 5u);
    detail::HotReceiptSweep sweep;
    sweep.begin(audit.awaitingCount());
    // Three budget-one turns leave the old publication cursor at
    // position three.
    for (std::size_t turn = 0; turn < 3; ++turn)
    {
        const auto position = sweep.next(audit.awaitingCount());
        ASSERT_TRUE(position);
        const auto selected = audit.awaiting(*position);
        ASSERT_TRUE(selected);
        const auto before = audit.awaitingCount();
        audit.observeReceipt(
            selected->token,
            selected->room,
            selected->operationSequence,
            Receipt::Pending
        );
        sweep.observed(before, audit.awaitingCount());
    }
    // A changed publication starts a new sweep; terminal removals use
    // the actual audit list.
    sweep.begin(audit.awaitingCount());
    std::array<std::size_t, 6> visits{};
    for (std::size_t turn = 0; turn < 5; ++turn)
    {
        const auto position = sweep.next(audit.awaitingCount());
        ASSERT_TRUE(position);
        const auto selected = audit.awaiting(*position);
        ASSERT_TRUE(selected);
        const auto sequence = selected->operationSequence - 900;
        ASSERT_GE(sequence, 1u);
        ASSERT_LE(sequence, 5u);
        ++visits[sequence];
        const auto before = audit.awaitingCount();
        audit.observeReceipt(
            selected->token,
            selected->room,
            selected->operationSequence,
            sequence == 1 || sequence == 3 ? Receipt::Applied
                                           : Receipt::Pending
        );
        sweep.observed(before, audit.awaitingCount());
    }
    EXPECT_EQ(visits, (std::array<std::size_t, 6>{0, 1, 1, 1, 1, 1}));
    EXPECT_FALSE(sweep.pending());
    EXPECT_FALSE(sweep.next(audit.awaitingCount()));
    EXPECT_EQ(audit.counts().applied, 2u);
    EXPECT_EQ(audit.awaitingCount(), 3u);
    // New WAL admission also restarts the same bounded sweep and can
    // resolve every tail.
    admit(6);
    sweep.begin(audit.awaitingCount());
    for (std::size_t turn = 0; turn < 4; ++turn)
    {
        const auto position = sweep.next(audit.awaitingCount());
        ASSERT_TRUE(position);
        const auto selected = audit.awaiting(*position);
        ASSERT_TRUE(selected);
        const auto before = audit.awaitingCount();
        audit.observeReceipt(
            selected->token,
            selected->room,
            selected->operationSequence,
            Receipt::Applied
        );
        sweep.observed(before, audit.awaitingCount());
    }
    EXPECT_EQ(audit.counts().applied, 6u);
    EXPECT_EQ(audit.awaitingCount(), 0u);
    EXPECT_FALSE(sweep.pending());
    sweep.begin(0);
    EXPECT_FALSE(sweep.next(0));
    EXPECT_EQ(audit.errors(), 0u);
    EXPECT_TRUE(audit.conservation());
}

TEST(
    HotOfferService, OptInValidationAndDefaultOffDoNotExposeAnObserver
)
{
    static_assert(sizeof(HotOfferReport) <= 1024);
    Harness h;
    auto invalid = h.config;
    invalid.normalAckObservation = false;
    invalid.hotOfferObservation = true;
    EXPECT_THROW(
        LobbyService(h.io.get_executor(), invalid),
        std::invalid_argument
    );
    invalid.normalAckObservation = true;
    invalid.hotOfferPollBudget = 0;
    EXPECT_THROW(
        LobbyService(h.io.get_executor(), invalid),
        std::invalid_argument
    );
    invalid.hotOfferPollBudget = 2049;
    EXPECT_THROW(
        LobbyService(h.io.get_executor(), invalid),
        std::invalid_argument
    );
    h.config.normalAckObservation = false;
    h.config.hotOfferObservation = false;
    h.start();
    const auto status = h.service->hotOfferStatus([](auto) {});
    ASSERT_FALSE(status);
    EXPECT_EQ(status.error(), rpc::UNAVAILABLE);
    EXPECT_FALSE(h.service->finalHotOfferReport());
    EXPECT_FALSE(h.service->finalNormalAckReport());
}
TEST(
    HotOfferService,
    ScalarStatusSharesTheOriginalOneCommandLoanAndWeakCancellation
)
{
    Harness h;
    h.start();
    auto payload = std::make_shared<int>(17);
    std::weak_ptr<int> released = payload;
    auto reply = std::make_shared<
        std::optional<LobbyService::Result<HotOfferStatus>>>();
    auto first = h.service->hotOfferStatus(
        [payload, reply](auto value)
        { reply->emplace(std::move(value)); }
    );
    ASSERT_TRUE(first);
    payload.reset();
    auto blocked = h.service->normalAckStatus([](auto) {});
    ASSERT_FALSE(blocked);
    EXPECT_EQ(blocked.error(), rpc::OVERLOADED);
    ASSERT_TRUE(h.until([&] { return reply->has_value(); }));
    ASSERT_TRUE(**reply);
    EXPECT_TRUE((***reply).enabled);
    EXPECT_FALSE((***reply).begun);
    EXPECT_TRUE(h.until([&] { return released.expired(); }));
    auto next = h.service->hotOfferStatus(
        [reply](auto value) { reply->emplace(std::move(value)); }
    );
    ASSERT_TRUE(next);
    (*first
    )(); // Old weak epoch cannot cancel the later owner command.
    reply->reset();
    ASSERT_TRUE(h.until([&] { return reply->has_value(); }));
    EXPECT_TRUE(**reply);
}
TEST(HotOfferService, PairValidationFailsBeforeEitherOriginalBegin)
{
    Harness h;
    const auto manifest = seedNormalAckRooms(h);
    h.config.authority.directoryLimits.maxOperationBytes = 64 * 1024;
    h.start();
    const auto rejected = arm(h, manifest);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), rpc::INVALID_ARGUMENT);
    EXPECT_FALSE(normalStatus(h).begun);
    EXPECT_FALSE(hotStatus(h).begun);
    EXPECT_FALSE(h.service->finalHotOfferReport());
    EXPECT_FALSE(h.service->finalNormalAckReport());
}
TEST(
    HotOfferService,
    RealWalSelectorsSurvivePublicTimeoutAndExportOneDrainedAlias
)
{
    const auto before = descriptors();
    std::shared_ptr<const HotOfferReport> retained;
    const std::uint8_t* bitmap = nullptr;
    {
        Harness h;
        const auto manifest = seedNormalAckRooms(h);
        h.start();
        const auto normal = arm(h, manifest);
        ASSERT_TRUE(normal);
        const auto hot = hotStatus(h);
        ASSERT_TRUE(hot.begun);
        EXPECT_EQ(hot.start, normal->start);
        EXPECT_EQ(hot.end, normal->end);
        EXPECT_EQ(hot.end - hot.start, 60s);
        EXPECT_FALSE(hot.finalized);
        EXPECT_FALSE(hot.originalHotGate);
        // These few requests intentionally precede original T0. The
        // time/count gate must fail; this is a real Service/WAL seam
        // test, not an SLO run.
        lobbySyncHeld = false;
        {
            std::lock_guard lock(lobbySyncMutex);
            releaseLobbySync = false;
            lobbySyncMarker = inputMarker(manifest.hot);
        }
        struct RootHeartbeatCounts { unsigned sent=0, completed=0, refused=0, errors=0, revoked=0; };
        auto rootHeartbeats = std::make_shared<RootHeartbeatCounts>();
        auto rootNextHeartbeat = Clock::now() + 250ms;
        h.rootHeartbeatStep = [&h, rootHeartbeats, rootNextHeartbeat]() mutable
        {
            if (!h.service || h.service->stats().stopping || Clock::now() < rootNextHeartbeat)
                return;
            rootNextHeartbeat += 250ms;
            arena::lobby::HeartbeatRequest heartbeat;
            heartbeat.set_gateway_instance(gatewayId);
            heartbeat.add_connection_ids(2001);
            ++rootHeartbeats->sent;
            auto admitted = h.service->heartbeat(std::move(heartbeat),
                {Clock::now() + 1s, "root-real-current-transport-heartbeat", {"gateway", "lobby"}},
                [rootHeartbeats](auto value)
                {
                    ++rootHeartbeats->completed;
                    if (!value) ++rootHeartbeats->errors;
                    else rootHeartbeats->revoked += value->revoked_connection_ids_size();
                });
            if (!admitted) ++rootHeartbeats->refused;
        };
        holdLobbySync = true;
        auto reply = std::make_shared<std::optional<
            LobbyService::Result<arena::lobby::ExecuteReply>>>();
        const auto accepted = h.service->execute(
            input(manifest.hot, 1),
            {Clock::now() + 1s,
             "hot-public-original-deadline",
             {"gateway", "lobby"}},
            [reply](auto value) { reply->emplace(std::move(value)); }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(h.until([&] { return lobbySyncHeld.load(); }));
        const auto held = hotStatus(h);
        EXPECT_EQ(held.counts.offered, 1u);
        EXPECT_EQ(held.counts.uniqueOffered, 1u);
        EXPECT_EQ(held.counts.apiAccepted, 1u);
        EXPECT_EQ(held.counts.callbacksPending, 1u);
        EXPECT_EQ(held.counts.walAdmitted, 0u);
        EXPECT_EQ(held.counts.applied, 0u);
        EXPECT_GE(held.physicalCaptures, 1u);
        EXPECT_FALSE(h.service->finalHotOfferReport());
        ASSERT_TRUE(h.until([&] { return reply->has_value(); }, 2s));
        ASSERT_FALSE(**reply);
        EXPECT_EQ((**reply).error(), rpc::DEADLINE_EXCEEDED);
        EXPECT_EQ(hotStatus(h).counts.walAdmitted, 0u);
        EXPECT_GE(hotStatus(h).physicalCaptures, 1u);
        unblockLobbySync();
        ASSERT_TRUE(h.until(
            [&] { return hotStatus(h).counts.walAdmitted == 1; },
            8s
        ));
        const bool rootTerminal = h.until(
            [&] { return terminalCount(hotStatus(h).counts) == 1; },
            8s
        );
        const auto rootHot = hotStatus(h);
        const auto rootService = h.service->stats();
        std::cerr << "ROOT_HEARTBEAT sent=" << rootHeartbeats->sent
                  << " completed=" << rootHeartbeats->completed << " refused=" << rootHeartbeats->refused
                  << " errors=" << rootHeartbeats->errors << " revoked=" << rootHeartbeats->revoked << '\n';
        std::cerr << "ROOT_HOT offered=" << rootHot.counts.offered
                  << " wal=" << rootHot.counts.walAdmitted
                  << " terminal=" << terminalCount(rootHot.counts)
                  << " unresolved=" << rootHot.counts.unresolved
                  << " slots=" << rootHot.liveSlots
                  << " physical=" << rootHot.physicalCaptures
                  << " turns=" << rootHot.pollTurns
                  << " lookups=" << rootHot.receiptLookups
                  << " skips=" << rootHot.unchangedSkips
                  << " changes=" << rootHot.recordChanges
                  << " observer_errors=" << rootHot.observerErrors << '\n';
        std::cerr << "ROOT_SERVICE active=" << rootService.active
                  << " ready=" << rootService.ready << " failed=" << rootService.failed
                  << " online=" << rootService.onlineActive << " retained=" << rootService.onlineRetained
                  << " transports=" << rootService.transports
                  << " co_pending=" << rootService.coordinatorPending
                  << " room_rpc=" << rootService.roomInflight
                  << " ah_pending=" << rootService.authority.pending
                  << " ah_room=" << rootService.authority.roomPending
                  << " due=" << rootService.authority.autoDue
                  << " admitted=" << rootService.authority.autoAdmitted
                  << " applied=" << rootService.authority.autoApplied
                  << " debt=" << rootService.authority.pendingAutoDebt
                  << " rejected=" << rootService.authority.rejected
                  << " write=" << rootService.authority.writeInFlight << '\n';
        for (const auto& rootWorker : h.workers)
        {
            const auto w = rootWorker->stats();
            std::cerr << "ROOT_WORKER routes=" << w.activeRoutes
                      << " stages=" << w.stages << " active=" << w.activeJobs
                      << " pending_ops=" << w.pendingOperations
                      << " computing=" << w.computing
                      << " dropped=" << w.dropped << " wal=" << w.journalPending
                      << " peers=" << w.rpcPeers << " rpc=" << w.rpcActive << '\n';
        }
        if (!rootTerminal)
        {
            h.stop();
            AtomicJournal rootReader(h.io.get_executor(), h.config.authority.journal);
            RoomMigration rootMigration(h.config.authority.directoryLimits, h.config.authority.bootId);
            const auto rootDirectory = rootMigration.load(rootReader);
            if (rootDirectory)
            {
                const auto* row = (*rootDirectory)->find(manifest.hot);
                if (row)
                {
                    std::cerr << "ROOT_FINAL_ROUTE owner=" << row->owner << " epoch=" << row->ownerEpoch
                              << " cursor=" << row->image.cursor
                              << " logical=" << row->image.logicalTick
                              << " next=" << row->nextSequence
                              << " admitted_tick=" << row->admittedTick
                              << " inbox=" << row->inbox.size()
                              << " receipts=" << row->receipts.size()
                              << " handoff=" << bool(row->handoff)
                              << " lifecycle=" << unsigned(row->lifecycle) << '\n';
                    for (const auto& [key, value] : row->receipts)
                        if (value.sequence < 16 || !value.response.empty())
                            std::cerr << "ROOT_FINAL_RECEIPT key=" << key
                                      << " sequence=" << value.sequence
                                      << " applied=" << value.applied
                                      << " response_bytes=" << value.response.size() << '\n';
                }
            }
        }
        ASSERT_TRUE(rootTerminal);
        const auto observed = hotStatus(h);
        EXPECT_EQ(observed.counts.offered, 1u);
        EXPECT_EQ(observed.counts.callbacksPending, 0u);
        EXPECT_EQ(observed.counts.unresolved, 0u);
        EXPECT_EQ(observed.counts.unknownReceipts, 0u);
        EXPECT_GE(observed.receiptLookups, 1u);
        EXPECT_TRUE(observed.conservation);
        EXPECT_FALSE(observed.originalHotGate);
        h.service->stop();
        ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }
        ));
        retained = h.service->finalHotOfferReport();
        ASSERT_TRUE(retained);
        EXPECT_EQ(
            h.service->finalHotOfferReport().get(),
            retained.get()
        );
        EXPECT_TRUE(retained->status.authorityWalClosed);
        EXPECT_TRUE(retained->status.auditResolved);
        EXPECT_EQ(retained->status.physicalCaptures, 0u);
        EXPECT_GE(retained->status.peakPhysicalCaptures, 1u);
        EXPECT_FALSE(retained->status.originalHotGate);
        EXPECT_EQ(
            retained->status.counts.generatorMissed,
            5'999'999u
        );
        EXPECT_EQ(retained->uniqueness.size(), 750'000u);
        EXPECT_EQ(retained->uniqueness.front(), 1u);
        EXPECT_EQ(retained->status.bracketSampleCount, 1u);
        EXPECT_EQ(retained->status.bracketSampleSeen[0], 1u);
        EXPECT_EQ(retained->status.bracketSampleSeen[1], 0u);
        EXPECT_EQ(
            retained->bracketSamples[0].originalDueNanos,
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                retained->status.start.time_since_epoch()
            )
                .count()
        );
        EXPECT_LE(
            retained->bracketSamples[0].beforeNanos,
            retained->bracketSamples[0].afterNanos
        );
        bitmap = retained->uniqueness.data();
        h.service.reset();
        // Read the actual final durable key, not public
        // reqid/inputseq guesses.
        AtomicJournal reader(
            h.io.get_executor(),
            h.config.authority.journal
        );
        RoomMigration migration(
            h.config.authority.directoryLimits,
            h.config.authority.bootId
        );
        auto directory = migration.load(reader);
        ASSERT_TRUE(directory);
        const auto* route = (*directory)->find(manifest.hot);
        ASSERT_TRUE(route);
        unsigned inputs = 0;
        for (const auto& [key, receipt] : route->receipts)
        {
            if (receipt.response.empty())
                continue;
            wire::Envelope actual;
            ASSERT_TRUE(actual.ParseFromString(receipt.response));
            ++inputs;
            EXPECT_TRUE(receipt.applied);
            EXPECT_EQ(key, std::to_string(receipt.sequence));
            EXPECT_NE(receipt.sequence, 1u);
            EXPECT_NE(receipt.sequence, 9001u);
            const auto& c = retained->status.counts;
            if (actual.has_room_input_response())
            {
                switch (actual.room_input_response().result())
                {
                case wire::ROOM_INPUT_APPLIED:
                    EXPECT_EQ(c.applied, 1u);
                    break;
                case wire::ROOM_INPUT_GAP:
                    EXPECT_EQ(c.gap, 1u);
                    break;
                case wire::ROOM_INPUT_DUPLICATE:
                    EXPECT_EQ(c.duplicate, 1u);
                    break;
                case wire::ROOM_INPUT_STALE:
                    EXPECT_EQ(c.stale, 1u);
                    break;
                case wire::ROOM_INPUT_CONFLICT:
                    EXPECT_EQ(c.conflict, 1u);
                    break;
                case wire::ROOM_INPUT_NOT_MEMBER:
                    EXPECT_EQ(c.notMember, 1u);
                    break;
                case wire::ROOM_INPUT_INVALID:
                    EXPECT_EQ(c.invalid, 1u);
                    break;
                default:
                    FAIL() << "unexpected canonical Input result";
                }
            }
            else
            {
                ASSERT_TRUE(actual.has_error());
                if (actual.error().code() == wire::ERR_UNAVAILABLE)
                    EXPECT_EQ(c.workerOverload, 1u);
                else
                    EXPECT_EQ(c.domainReject, 1u);
            }
        }
        EXPECT_EQ(inputs, 1u);
        reader.stop();
        EXPECT_TRUE(h.until([&] { return reader.stats().closed; }));
    }
    ASSERT_TRUE(retained);
    EXPECT_EQ(retained->uniqueness.data(), bitmap);
    EXPECT_EQ(retained->uniqueness.front(), 1u);
    EXPECT_EQ(descriptors(), before);
}
TEST(
    HotOfferService,
    FailedRealWalCannotBecomeAnAppliedOrSuccessfulHotOffer
)
{
    Harness h;
    const auto manifest = seedNormalAckRooms(h);
    h.start();
    ASSERT_TRUE(arm(h, manifest));
    lobbySyncHeld = false;
    {
        std::lock_guard lock(lobbySyncMutex);
        releaseLobbySync = false;
        lobbySyncMarker = inputMarker(manifest.hot);
    }
    holdLobbySync = true;
    auto reply = std::make_shared<std::optional<
        LobbyService::Result<arena::lobby::ExecuteReply>>>();
    auto accepted = h.service->execute(
        input(manifest.hot, 1),
        {Clock::now() + 1s,
         "hot-real-wal-failure",
         {"gateway", "lobby"}},
        [reply](auto value) { reply->emplace(std::move(value)); }
    );
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(h.until([&] { return lobbySyncHeld.load(); }));
    EXPECT_EQ(hotStatus(h).counts.offered, 1u);
    EXPECT_EQ(hotStatus(h).counts.apiAccepted, 1u);
    failLobbySync = true;
    unblockLobbySync();
    ASSERT_TRUE(h.until([&] { return reply->has_value(); }));
    h.service->stop();
    ASSERT_TRUE(h.until([&] { return h.service->stats().stopped; }));
    const auto report = h.service->finalHotOfferReport();
    ASSERT_TRUE(report);
    EXPECT_EQ(report->status.counts.offered, 1u);
    EXPECT_EQ(report->status.counts.walAdmitted, 0u);
    EXPECT_EQ(report->status.counts.applied, 0u);
    EXPECT_EQ(
        report->status.counts.apiRejected +
            report->status.counts.completionRejected +
            report->status.counts.outcomeUnknown,
        1u
    );
    EXPECT_FALSE(report->status.originalHotGate);
    EXPECT_EQ(report->status.physicalCaptures, 0u);
}
} // namespace service::lobby
