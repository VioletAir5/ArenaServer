#include "lobby/LobbyAuthority.h"

#include <sys/stat.h>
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
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <numeric>
#include <optional>
#include <random>
#include <set>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/strand.hpp>
#include <boost/crc.hpp>
#include <gtest/gtest.h>

#include "lobby/AckLatencyHistogram.h"
#include "lobby/LegacyRoomImport.h"
#include "lobby/Protocol.h"
#include "lobby/ReplayArchive.h"
#include "lobby/ReplayArchiver.h"
#include "lobby_state.pb.h"
#include "room/RoomRuntime.h"
#include "room/RoomWire.h"
#include "storage.pb.h"

namespace
{
std::atomic<bool> holdArchiveSync{false}, archiveSyncEntered{false};
std::atomic<ino_t> archiveSyncInode{0};
std::string archiveSyncPrefix;
std::mutex archiveSyncMutex;
std::condition_variable archiveSyncWake;
struct ArchiveSyncBarrier
{
    explicit ArchiveSyncBarrier(const std::filesystem::path& path)
    {
        archiveSyncPrefix = (path / ".tmp-").string();
        archiveSyncInode = 0;
        archiveSyncEntered = false;
        holdArchiveSync = true;
    }
    void release()
    {
        holdArchiveSync = false;
        archiveSyncWake.notify_all();
    }
    ~ArchiveSyncBarrier()
    {
        release();
    }
};
std::atomic<bool> holdArchiveRead{false}, archiveReadEntered{false};
std::atomic<ino_t> archiveReadInode{0};
std::mutex archiveReadMutex;
std::condition_variable archiveReadWake;
struct ArchiveReadBarrier
{
    explicit ArchiveReadBarrier(const std::filesystem::path& path)
    {
        struct stat info
        {
        };
        if (::stat(path.c_str(), &info))
            throw std::runtime_error("archive read target missing");
        archiveReadInode = info.st_ino;
        archiveReadEntered = false;
        holdArchiveRead = true;
    }
    void release()
    {
        holdArchiveRead = false;
        archiveReadWake.notify_all();
    }
    ~ArchiveReadBarrier()
    {
        release();
    }
};
std::atomic<bool> holdNextSync{false}, failNextSync{false},
    syncHeld{false};
std::mutex syncMutex;
std::condition_variable syncChanged;
bool releaseSync{true};
void unblockSync()
{
    std::lock_guard lock(syncMutex);
    releaseSync = true;
    syncChanged.notify_all();
}
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int descriptor)
{
    std::array<char, 4096> path{};
    const auto name = "/proc/self/fd/" + std::to_string(descriptor);
    const auto count = ::readlink(
        name.c_str(),
        path.data(),
        path.size()
    );
    if (count > 0 && holdArchiveSync.load() &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .starts_with(archiveSyncPrefix))
    {
        struct stat info
        {
        };
        if (::fstat(descriptor, &info) == 0)
        {
            archiveSyncInode = info.st_ino;
            archiveSyncEntered = true;
            std::unique_lock lock(archiveSyncMutex);
            archiveSyncWake.wait(
                lock,
                [] { return !holdArchiveSync.load(); }
            );
        }
    }
    if (count > 0 &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/authority.wal"))
    {
        if (holdNextSync.exchange(false))
        {
            std::unique_lock lock(syncMutex);
            syncHeld = true;
            syncChanged.notify_all();
            syncChanged.wait(lock, [] { return releaseSync; });
        }
        if (failNextSync.exchange(false))
        {
            errno = EIO;
            return -1;
        }
    }
    return __real_fdatasync(descriptor);
}

extern "C" ssize_t __real_pread(int, void*, std::size_t, off_t);
extern "C" ssize_t
__wrap_pread(int fd, void* bytes, std::size_t size, off_t offset)
{
    struct stat info
    {
    };
    if (holdArchiveRead.load() && ::fstat(fd, &info) == 0 &&
        info.st_ino == archiveReadInode.load())
    {
        archiveReadEntered = true;
        std::unique_lock lock(archiveReadMutex);
        archiveReadWake.wait(
            lock,
            [] { return !holdArchiveRead.load(); }
        );
    }
    return __real_pread(fd, bytes, size, offset);
}

namespace
{
using namespace std::chrono_literals;
using Authority = service::lobby::LobbyAuthority;
using namespace service::lobby;
using arena::domain::PlayerId;
using arena::domain::RoomId;
using Result = std::
    expected<Authority::CommitReply, Authority::Error>;

arena::protocol::Envelope pong(std::uint64_t value = 0)
{
    arena::protocol::Envelope reply;
    reply.set_msg_id(arena::protocol::MSG_PONG);
    reply.set_request_id(value);
    reply.mutable_pong();
    return reply;
}
std::string bytes(const std::filesystem::path& path)
{
    std::ifstream file(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(file), {}};
}
std::set<std::string> lastWalKeys(const std::filesystem::path& path)
{
    const auto file = bytes(path);
    std::string_view data(file);
    const auto number = [](std::string_view value)
    {
        if (value.size() < 4)
            throw std::runtime_error("short WAL number");
        std::uint32_t result = 0;
        for (unsigned char c : value.substr(0, 4))
            result = (result << 8) | c;
        return result;
    };
    const auto crc = [](std::string_view value)
    {
        boost::crc_32_type result;
        result.process_bytes(value.data(), value.size());
        return result.checksum();
    };
    if (data.size() < 16 || data.substr(0, 8) != "ARLOBBY1" ||
        number(data.substr(8)) != 1 ||
        crc(data.substr(0, 12)) != number(data.substr(12)))
        throw std::runtime_error("unexpected test WAL header");
    data.remove_prefix(16);
    std::set<std::string> keys;
    while (!data.empty())
    {
        const auto magic = data.substr(0, 4);
        const unsigned expectedSplices = magic == "KVDS"   ? 2
                                         : magic == "KVSP" ? 1
                                                           : 0;
        if (data.size() < 24 ||
            (!expectedSplices && magic != "KVTX") ||
            crc(data.substr(0, 20)) != number(data.substr(20)))
            throw std::runtime_error("invalid test WAL frame");
        const auto length = number(data.substr(4));
        if (length > data.size() - 24)
            throw std::runtime_error("short test WAL frame");
        auto payload = data.substr(24, length);
        if (crc(payload) != number(data.substr(16)))
            throw std::runtime_error("test WAL CRC mismatch");
        const auto count = number(payload);
        payload.remove_prefix(4);
        if (!count || count > 65536)
            throw std::runtime_error("invalid test WAL count");
        keys.clear();
        unsigned splices = 0;
        for (std::uint32_t i = 0; i < count; ++i)
        {
            if (payload.size() < 9)
                throw std::runtime_error("short test WAL mutation");
            const auto tag = static_cast<unsigned char>(payload[0]);
            const auto key = number(payload.substr(1)),
                       value = number(payload.substr(5));
            payload.remove_prefix(9);
            if (tag > (expectedSplices ? 2 : 1) || !key ||
                key > 256 || (!tag && value) ||
                (tag == 2 &&
                 (++splices > expectedSplices || value < 12)) ||
                key > payload.size() ||
                value > payload.size() - key ||
                !keys.emplace(payload.substr(0, key)).second)
                throw std::runtime_error("invalid test WAL mutation");
            payload.remove_prefix(key + value);
        }
        if (!payload.empty() || splices != expectedSplices)
            throw std::runtime_error("trailing test WAL payload");
        data.remove_prefix(24 + length);
    }
    return keys;
}

struct AutoAckCapture
{
    Authority* owner{nullptr};
    std::array<Authority::AutoAckObservation, 4> observations{};
    std::array<std::uint64_t, 4> revisions{}, logical{}, counters{};
    AckLatencyHistogram histogram;
    std::size_t count{0};
    bool invalid{false};

    void observe(const Authority::AutoAckObservation& observation)
    {
        if (!owner || count == observations.size())
        {
            invalid = true;
            return;
        }
        const auto committed = owner->snapshot();
        const auto stats = owner->stats();
        const auto image = committed->roomImages.find(observation.room
        );
        if (image == committed->roomImages.end())
        {
            invalid = true;
            return;
        }
        observations[count] = observation;
        revisions[count] = committed->revision;
        logical[count] = image->second->logicalCutoff;
        counters[count] = stats.autoApplied;
        if (observation.acknowledged < observation.due)
            histogram.recordInvalidLag();
        else
            histogram.recordLagNanos(static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    observation.acknowledged - observation.due
                )
                    .count()
            ));
        ++count;
    }
};

struct Pending
{
    std::shared_ptr<std::optional<Result>> result;
    Authority::Cancellation cancel;
};
class LobbyAuthorityTest : public testing::Test
{
protected:
    boost::asio::io_context context;
    // Optional independent queues stay alive through fixture
    // teardown.
    std::unique_ptr<boost::asio::io_context> storeCompletionIo,
        archiverIo;
    std::filesystem::path directory;
    std::atomic<std::int64_t> milliseconds{0}, wall{1700000000};
    Authority::Config config;
    std::unique_ptr<Authority> authority;
    std::unique_ptr<ReplayArchiver> archiver;
    std::shared_ptr<ReplayArchiveStore> archives;
    std::unique_ptr<service::auth::JwtTokens> tokens;

    void SetUp() override
    {
        std::array<char, 64> pattern{};
        const std::string name = "/tmp/arena-lobby-owner-XXXXXX";
        std::copy(name.begin(), name.end(), pattern.begin());
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error("mkdtemp failed");
        directory = pattern.data();
        config.journal.directory = directory;
        config.bootId = "same-linux-test-boot";
        config.autoTicks = false;
        config.registry.grace = 100ms;
        config.rooms.battleDurationTicks = 1000;
        config.now = [this]
        {
            return Authority::Clock::time_point{} +
                   std::chrono::milliseconds(milliseconds.load());
        };
        config.wallNow = [this] { return wall.load(); };
        service::auth::JwtConfig jwt;
        jwt.key = "0123456789abcdef0123456789abcdef";
        jwt.now = [this] { return wall.load(); };
        tokens = std::make_unique<service::auth::JwtTokens>(
            std::move(jwt)
        );
    }
    bool until(
        const std::function<bool()>& predicate,
        std::chrono::milliseconds budget = 4s
    )
    {
        const auto end = Authority::Clock::now() + budget;
        while (Authority::Clock::now() < end)
        {
            context.restart();
            context.run_for(2ms);
            if (storeCompletionIo)
            {
                storeCompletionIo->restart();
                storeCompletionIo->poll();
            }
            if (archiverIo)
            {
                archiverIo->restart();
                archiverIo->poll();
            }
            if (predicate())
                return true;
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    void open()
    {
        authority = std::make_unique<Authority>(
            context.get_executor(),
            config
        );
        if (!until([&] { return authority->stats().initialized; }) ||
            !authority->stats().ready)
            throw std::runtime_error("authority did not initialize");
    }
    void close()
    {
        if (!authority)
            return;
        authority->stop();
        if (!until([&] { return authority->stats().stopped; }))
            throw std::runtime_error(
                "authority physical shutdown timed out"
            );
        if (!authority->stats().journal.closed ||
            authority->stats().pending)
            throw std::runtime_error(
                "authority retained physical work after shutdown"
            );
        authority.reset();
        context.restart();
        context.poll();
    }
    void TearDown() override
    {
        holdArchiveSync = false;
        archiveSyncWake.notify_all();
        holdArchiveRead = false;
        archiveReadWake.notify_all();
        holdNextSync = false;
        failNextSync = false;
        unblockSync();
        if (archiver)
        {
            archiver->stop();
            EXPECT_TRUE(until([&]
                              { return archiver->stats().stopped; }));
            archiver.reset();
        }
        if (authority)
        {
            authority->stop();
            EXPECT_TRUE(
                until([&] { return authority->stats().stopped; })
            );
            authority.reset();
            context.restart();
            context.poll();
        }
        if (archives)
        {
            archives->stop();
            EXPECT_TRUE(until([&] { return archives->stats().closed; }
            ));
            config.archiveStore.reset();
            archives.reset();
            context.restart();
            context.poll();
        }
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);
    }
    Pending submit(Authority::Mutation mutation, bool tick = false)
    {
        Pending pending{
            std::make_shared<std::optional<Result>>(),
            {}};
        auto admitted = authority->submit(
            std::move(mutation),
            Authority::Clock::now() + 3s,
            [result = pending.result](Result value)
            { result->emplace(std::move(value)); },
            tick
        );
        if (!admitted)
            throw std::runtime_error("fixture transaction rejected");
        pending.cancel = std::move(*admitted);
        return pending;
    }
    Result await(Pending& pending)
    {
        if (!until([&] { return pending.result->has_value(); }))
            throw std::runtime_error("transaction completion missing"
            );
        return std::move(**pending.result);
    }
    Authority::CommitReply
    call(Authority::Mutation mutation, bool tick = false)
    {
        auto pending = submit(std::move(mutation), tick);
        if (tick)
        {
            milliseconds += 50;
            authority->requestTick();
        }
        auto result = await(pending);
        if (!result)
            throw std::runtime_error(
                "transaction did not commit: " +
                std::to_string(int(result.error()))
            );
        return std::move(*result);
    }
    arena::protocol::LoginResponse
    login(std::uint64_t player, std::uint64_t room = 0)
    {
        auto reserved = call(
            [](auto& candidate, auto capture)
            {
                candidate.meta.set_reserved_epoch(
                    candidate.meta.reserved_epoch() + 1
                );
                capture(pong());
            }
        );
        auto signedToken = tokens->issue(
            PlayerId{player},
            reserved.committed->meta.reserved_epoch()
        );
        if (!signedToken)
            throw std::runtime_error("real token signing failed");
        auto result = call(
            [token = std::move(*signedToken),
             room](auto& candidate, auto capture)
            {
                const auto handle = candidate.meta
                                        .transport_high_water() +
                                    1;
                candidate.meta.set_transport_high_water(handle);
                const auto binding = SessionBinding{
                    token.claims.playerId,
                    handle,
                    token.claims.epoch};
                auto installed = candidate.online->installVerified(
                    token,
                    handle,
                    {},
                    candidate.leaseClock(),
                    candidate.kickFactory()(binding)
                );
                if (!installed)
                    throw std::runtime_error(
                        "verified candidate install failed"
                    );
                if (room && !candidate.online
                                 ->joinRoom(binding, RoomId{room}))
                    throw std::runtime_error("manual room join failed"
                    );
                auto* transport = candidate.meta.add_transports();
                transport->set_gateway_instance("test-gateway");
                transport->set_connection_id(handle + 100);
                transport->set_handle(handle);
                transport->set_player_id(token.claims.playerId.value()
                );
                transport->set_epoch(token.claims.epoch);
                transport->set_token_expires_at_unix(
                    token.claims.expiresAt
                );
                transport->set_lease_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        candidate.now.time_since_epoch() + 1h
                    )
                        .count()
                );
                arena::protocol::Envelope reply;
                reply.set_msg_id(arena::protocol::MSG_LOGIN_RESPONSE);
                auto* body = reply.mutable_login_response();
                body->set_accepted(true);
                body->set_session_token(installed->token);
                body->set_player_id(token.claims.playerId.value());
                body->set_session_epoch(installed->snapshot.epoch);
                body->set_session_id(
                    installed->snapshot.sessionId.value()
                );
                body->set_room_id(room);
                capture(std::move(reply));
            }
        );
        const auto reply = result.reply->login_response();
        if (!tokens->verify(reply.session_token()))
            throw std::runtime_error("real token verification failed"
            );
        return reply;
    }
    service::room::RuntimePolicy workerPolicy() const
    {
        return {
            config.rooms.actor,
            config.rooms.maxPendingPerRoom,
            config.rooms.battleDurationTicks,
            config.rooms.readyTimeoutTicks,
            config.rooms.resultRetention.count() * 1'000'000};
    }
    RoomWorkerImage workerImage(
        const service::room::RuntimeImage& image, std::uint64_t cursor
    )
    {
        const auto opaque = service::room::wire::encodeImage(image);
        if (!opaque)
            throw std::runtime_error("worker image encoding failed");
        return {
            image.actor.tick,
            image.actor.checksum,
            cursor,
            *opaque,
            image.logicalCutoff};
    }
    RoomIdentity
    createPending(const arena::lobby_meta::PendingRoom& reservation)
    {
        std::optional<service::room::RuntimeAllocation> allocation;
        if (reservation.match_id())
        {
            const auto snapshot = authority->snapshot();
            const auto found = std::find_if(
                snapshot->core.registry.rooms.begin(),
                snapshot->core.registry.rooms.end(),
                [&](const auto& room) {
                    return room.roomId.value() ==
                           reservation.room_id();
                }
            );
            if (found == snapshot->core.registry.rooms.end() ||
                !found->managed)
                throw std::runtime_error("missing reserved cohort");
            const auto& a = found->managed->members[0];
            const auto& b = found->managed->members[1];
            allocation = service::room::RuntimeAllocation{
                reservation.match_id(),
                {{{a.playerId, a.sessionId, a.roomEpoch},
                  {b.playerId, b.sessionId, b.roomEpoch}}},
                {a.initialMmr, b.initialMmr}};
        }
        auto image = service::room::RoomRuntime::create(
            RoomId{reservation.room_id()},
            reservation.incarnation(),
            workerPolicy(),
            allocation,
            reservation.created_unix_ms()
        );
        if (!image)
            throw std::runtime_error(
                "real worker initialization failed"
            );
        const RoomIdentity id{
            reservation.room_id(),
            reservation.incarnation()};
        const auto value = workerImage(*image, 0);
        call(
            [id, value, reservation](auto& work, auto capture)
            {
                work.roomChanges.push_back(
                    RoomCreate{id, "worker-a", value}
                );
                if (reservation.match_id() &&
                    !work.queue->release(
                        reservation.match_id(),
                        work.now,
                        RoomId{id.room}
                    ))
                    throw std::runtime_error(
                        "assignment pin release failed"
                    );
                auto* pending = work.meta.mutable_pending_rooms();
                for (int i = pending->size(); i-- > 0;)
                    if (pending->Get(i).room_id() == id.room)
                        pending->DeleteSubrange(i, 1);
                capture(pong());
            }
        );
        return id;
    }
    RoomIdentity manual(std::uint64_t room = 55)
    {
        auto reserved = call(
            [room](auto& work, auto capture)
            {
                auto* pending = work.meta.add_pending_rooms();
                pending->set_room_id(room);
                pending->set_incarnation(
                    work.meta.incarnation_high_water() + 1
                );
                work.meta.set_incarnation_high_water(
                    pending->incarnation()
                );
                pending->set_created_unix_ms(
                    static_cast<std::uint64_t>(work.wallNow) * 1000
                );
                pending->set_deadline_nanos(
                    work.now.time_since_epoch().count() +
                    10'000'000'000LL
                );
                capture(pong());
            }
        );
        return createPending(reserved.committed->meta.pending_rooms(0)
        );
    }
    RoomIdentity match()
    {
        const auto first = login(7), second = login(8);
        call(
            [first, second](auto& work, auto capture)
            {
                work.meta.set_ticket_next(10);
                work.meta.set_ticket_last(1000);
                if (!work.queue->join(
                        PlayerId{7},
                        arena::domain::SessionId{first.session_id()},
                        1,
                        1000,
                        work.now
                    ) ||
                    !work.queue->join(
                        PlayerId{8},
                        arena::domain::SessionId{second.session_id()},
                        1,
                        1000,
                        work.now
                    ))
                    throw std::runtime_error(
                        "matching admission failed"
                    );
                capture(pong());
            }
        );
        milliseconds += 50;
        authority->requestTick();
        if (!until(
                [&] {
                    return authority->snapshot()
                               ->meta.pending_rooms_size() == 1;
                }
            ))
            throw std::runtime_error("durable pending room missing");
        if (!authority->snapshot()->core.rooms.actors.empty() ||
            !authority->snapshot()->roomImages.empty() ||
            authority->snapshot()
                    ->core.queue.metrics.assignedPlayers != 2)
            throw std::runtime_error(
                "pending match ran a local kernel or lost its pin"
            );
        return createPending(
            authority->snapshot()->meta.pending_rooms(0)
        );
    }
    service::room::RuntimeCommand workerCommand(
        RoomIdentity id,
        service::room::RuntimeCommandKind kind,
        std::uint64_t player
    )
    {
        service::room::RuntimeCommand command;
        command.kind = kind;
        command.incarnation = id.incarnation;
        const auto snapshot = authority->snapshot();
        for (const auto& entry : snapshot->core.registry.entries)
            if (entry.snapshot.playerId.value() == player)
                command.caller = service::room::RuntimeAuthorization{
                    {entry.snapshot.playerId,
                     entry.snapshot.sessionId,
                     entry.snapshot.roomEpoch},
                    entry.snapshot.epoch,
                    entry.snapshot.connectionId,
                    entry.snapshot.presence == Presence::Online};
        return command;
    }
    Authority::CommitReply workerStep(
        RoomIdentity id,
        std::vector<service::room::RuntimeCommand> commands = {},
        bool retire = false,
        bool blockSettlement = false
    )
    {
        const auto base = authority->snapshot();
        const auto* route = base->directory->find(id);
        const auto image = base->roomImages.at(id);
        service::room::RuntimeCutoff cutoff;
        milliseconds += 50;
        cutoff.nowNanos = milliseconds.load() * 1'000'000;
        cutoff.wallMillis = static_cast<std::uint64_t>(wall.load()) *
                            1000;
        for (const auto& entry : base->core.registry.entries)
        {
            const auto& v = entry.snapshot;
            service::room::RuntimeAuthorization auth{
                {v.playerId, v.sessionId, v.roomEpoch},
                v.epoch,
                v.connectionId,
                v.presence == Presence::Online};
            cutoff.currentAuthorizations.push_back(auth);
            if (v.roomId && v.roomId->value() == id.room)
                cutoff.roster.push_back(auth);
        }
        std::vector<RoomDirectoryCommand> accept;
        for (std::size_t i = 0; i != commands.size(); ++i)
        {
            auto bytes = service::room::wire::encodeCommand(
                commands[i]
            );
            if (!bytes)
                throw std::runtime_error(
                    "worker command encoding failed"
                );
            accept.push_back(RoomAccept{
                id,
                route->ownerEpoch,
                {"op/" + std::to_string(image->logicalCutoff + 1) +
                     "/" + std::to_string(i),
                 commands[i].kind ==
                         service::room::RuntimeCommandKind::Ready
                     ? RoomIngressKind::Ready
                 : commands[i].kind ==
                         service::room::RuntimeCommandKind::
                             SettlementAck
                     ? RoomIngressKind::Settlement
                     : RoomIngressKind::Input,
                 0,
                 std::move(*bytes)}});
        }
        auto context = service::room::wire::encodeCutoff(cutoff);
        if (!context)
            throw std::runtime_error("worker cutoff encoding failed");
        accept.push_back(RoomAccept{
            id,
            route->ownerEpoch,
            {"tick/" + std::to_string(image->logicalCutoff + 1),
             RoomIngressKind::Tick,
             image->logicalCutoff + 1,
             std::move(*context)}});
        call(
            [accept](auto& work, auto capture)
            {
                work.roomChanges.insert(
                    work.roomChanges.end(),
                    accept.begin(),
                    accept.end()
                );
                capture(pong());
            }
        );
        if (authority->snapshot()->roomImages.at(id) != image)
            throw std::runtime_error(
                "ingress replaced an unchanged immutable view"
            );
        cutoff.commands = std::move(commands);
        auto proposal = service::room::RoomRuntime::step(
            *image,
            cutoff
        );
        if (!proposal)
            throw std::runtime_error("real worker cutoff failed");
        const auto cursor = route->nextSequence + accept.size() - 1;
        const auto value = workerImage(proposal->image, cursor);
        std::vector<RoomAppliedReply> replies;
        for (std::size_t i = 0; i != accept.size(); ++i)
            replies.push_back(
                {route->nextSequence + i,
                 i + 1 == accept.size()
                     ? std::string{}
                     : pong(proposal->image.actor.checksum)
                           .SerializeAsString()}
            );
        std::optional<RoomReplayExtent> replay;
        if (proposal->replay)
        {
            auto bytes = service::room::wire::encodeReplayLog(
                {image->policy.actor,
                 image->actor,
                 {*proposal->replay}}
            );
            if (!bytes)
                throw std::runtime_error(
                    "worker replay encoding failed"
                );
            replay = RoomReplayExtent{
                proposal->replay->tick,
                proposal->replay->tick,
                std::move(*bytes)};
        }
        const auto release = proposal->releaseMembership;
        const auto matchId = proposal->image.managed
                                 ? proposal->image.managed->allocation
                                       .matchId
                                 : 0;
        return call(
            [id,
             owner = route->owner,
             epoch = route->ownerEpoch,
             value,
             replies,
             replay,
             release,
             retire,
             blockSettlement,
             matchId](auto& work, auto capture)
            {
                work.roomChanges.push_back(RoomApply{
                    id,
                    owner,
                    epoch,
                    value,
                    replies,
                    replay});
                if (release && !work.online->finishMatch(
                                   RoomId{id.room},
                                   matchId
                               ))
                    throw std::runtime_error(
                        "membership release failed"
                    );
                if (retire)
                {
                    const auto registry = work.online->checkpoint();
                    for (const auto& entry : registry.entries)
                        if (entry.snapshot.roomId &&
                            entry.snapshot.roomId->value() == id.room)
                            work.online->leaveRoom(entry.binding);
                    work.roomChanges.push_back(RoomRetire{
                        id,
                        owner,
                        epoch,
                        value.cursor,
                        roomImageFingerprint(id, value)});
                }
                if (blockSettlement)
                    work.meta.mutable_settlements(0)->set_phase(
                        arena::lobby_meta::SettlementDelivery::BLOCKED
                    );
                capture(pong(value.checksum));
            }
        );
    }
    RoomApply prepareAcceptedCutoff(RoomIdentity id)
    {
        const auto base = authority->snapshot();
        const auto* route = base->directory->find(id);
        const auto image = base->roomImages.at(id);
        auto tick = std::find_if(
            route->inbox.begin(),
            route->inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
        if (tick == route->inbox.end())
            throw std::runtime_error("durable cutoff missing");
        auto cutoff = service::room::wire::decodeCutoff(
            tick->operation.payload
        );
        if (!cutoff)
            throw std::runtime_error("durable cutoff invalid");
        for (auto input = route->inbox.begin(); input != tick;
             ++input)
        {
            auto command = service::room::wire::decodeCommand(
                input->operation.payload
            );
            if (!command)
                throw std::runtime_error("durable command invalid");
            cutoff->commands.push_back(std::move(*command));
        }
        auto proposal = service::room::RoomRuntime::step(
            *image,
            *cutoff
        );
        if (!proposal)
            throw std::runtime_error(
                "accepted cutoff could not execute"
            );
        const auto value = workerImage(
            proposal->image,
            tick->sequence
        );
        std::vector<RoomAppliedReply> replies;
        for (const auto& input : route->inbox)
        {
            if (input.sequence > tick->sequence)
                break;
            replies.push_back(
                {input.sequence,
                 input.operation.kind == RoomIngressKind::Tick
                     ? std::string{}
                     : pong(value.checksum).SerializeAsString()}
            );
        }
        std::optional<RoomReplayExtent> replay;
        if (proposal->replay)
        {
            auto encoded = service::room::wire::encodeReplayLog(
                {image->policy.actor,
                 image->actor,
                 {*proposal->replay}}
            );
            if (!encoded)
                throw std::runtime_error(
                    "accepted replay encoding failed"
                );
            replay = RoomReplayExtent{
                proposal->replay->tick,
                proposal->replay->tick,
                std::move(*encoded)};
        }
        return {
            id,
            route->owner,
            route->ownerEpoch,
            value,
            replies,
            replay};
    }
    Pending applyAcceptedCutoff(RoomIdentity id)
    {
        return submit(
            [applied = prepareAcceptedCutoff(id
             )](auto& work, auto capture)
            {
                work.roomChanges.push_back(applied);
                capture(pong(applied.image.checksum));
            }
        );
    }
    void ready(RoomIdentity id)
    {
        auto a = workerCommand(
            id,
            service::room::RuntimeCommandKind::Ready,
            7
        );
        auto b = workerCommand(
            id,
            service::room::RuntimeCommandKind::Ready,
            8
        );
        a.ready = b.ready = true;
        workerStep(id, {a, b});
        workerStep(id);
    }
    void settlementIntent(RoomIdentity id)
    {
        const auto image = authority->snapshot()->roomImages.at(id);
        const auto& match = *image->managed;
        arena::storage::SaveResultRequest request;
        auto* record = request.mutable_match();
        record->set_match_id(match.allocation.matchId);
        record->set_room_id(id.room);
        record->set_result_version(1);
        record->set_state("completed");
        record->set_finish_reason("completed");
        record->set_final_tick(match.result->finalTick);
        record->set_final_checksum(match.result->finalChecksum);
        for (std::size_t i = 0; i != 2; ++i)
        {
            auto* member = record->add_participants();
            member->set_player_id(
                match.allocation.members[i].playerId.value()
            );
            member->set_session_id(
                match.allocation.members[i].sessionId.value()
            );
            member->set_membership_epoch(
                match.allocation.members[i].epoch
            );
            member->set_initial_mmr(match.allocation.initialMmr[i]);
            member->set_slot(i + 1);
        }
        call(
            [request](auto& work, auto capture)
            {
                const auto now = work.now.time_since_epoch().count();
                auto* delivery = work.meta.add_settlements();
                delivery->set_match_id(request.match().match_id());
                delivery->set_stable_idempotency_key(
                    "settlement/" +
                    std::to_string(request.match().match_id())
                );
                delivery->set_max_attempts(8);
                delivery->set_first_attempt_nanos(now);
                delivery->set_deadline_nanos(now + 1'000'000'000);
                delivery->set_next_attempt_nanos(now);
                delivery->set_retry_base_ms(10);
                delivery->set_retry_max_ms(100);
                delivery->set_request(request.SerializeAsString());
                capture(pong());
            }
        );
    }
    void enableArchives()
    {
        archives = std::make_shared<ReplayArchiveStore>(
            context.get_executor(),
            ReplayArchiveStore::Config{
                .directory = directory / "archives"}
        );
        config.archiveStore = archives;
        config.archiveViewLimits.maxSourceRecords = 2000000;
        config.archiveReplayLimits.maxTotalTicks = 2000000;
        config.archiveReplayLimits.maxTotalBytes = 256ULL * 1024 *
                                                   1024;
    }
    RoomIdentity archiveSource()
    {
        enableArchives();
        open();
        const auto id = match();
        ready(id);
        for (unsigned n = 0; n < 4; ++n)
            workerStep(id);
        return id;
    }
    ReplayArchiver::Config archiverConfig()
    {
        ReplayArchiver::Config value;
        value.minRecords = 1;
        value.pollInterval = 5ms;
        value.maxDeferral = 50ms;
        value.retryBase = 5ms;
        value.retryMax = 20ms;
        value.maxAttempts = 3;
        value.publishTimeout = 100ms;
        value.maxElapsed = 200ms;
        return value;
    }
    void startArchiver(ReplayArchiver::Config value)
    {
        archiver = std::make_unique<ReplayArchiver>(
            context.get_executor(),
            *authority,
            archives,
            std::move(value)
        );
    }
    void closeArchiver()
    {
        archiver->stop();
        if (!until([&] { return archiver->stats().stopped; }))
            throw std::runtime_error("archiver drain failed");
        if (archiver->stats().pending ||
            archiver->stats().pendingBytes)
            throw std::runtime_error(
                "archiver retained physical credit"
            );
        archiver.reset();
    }
    std::vector<ReplayArchive> offlineArchives()
    {
        close();
        AtomicJournal journal(context.get_executor(), config.journal);
        ReplayArchiveViewReader reader(*archives);
        auto view = std::make_shared<
            std::optional<ReplayArchiveViewReader::ViewResult>>();
        if (!reader.validate(
                *journal.snapshot(),
                [view](auto result)
                { view->emplace(std::move(result)); }
            ) ||
            !until([&] { return view->has_value(); }) || !**view)
            throw std::runtime_error("offline View validation failed"
            );
        auto result = std::make_shared<
            std::optional<ReplayArchiveViewReader::AssembleResult>>();
        if (!reader.assemble(
                journal.snapshot(),
                ***view,
                config.archiveReplayLimits,
                [result](auto value)
                { result->emplace(std::move(value)); }
            ) ||
            !until([&] { return result->has_value(); }) || !**result)
            throw std::runtime_error("offline archive replay failed");
        reader.stop();
        if (!until(
                [&] {
                    return reader.stats().closed &&
                           archives->stats().pending == 0;
                }
            ))
            throw std::runtime_error("offline reader drain failed");
        journal.stop();
        if (!until([&] { return journal.stats().closed; }))
            throw std::runtime_error("offline WAL drain failed");
        return std::move(***result);
    }
    void holdWal()
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    struct ArchivedRoom
    {
        RoomIdentity id;
        std::shared_ptr<const ReplayArchiveStore::Receipt> receipt;
        std::shared_ptr<const Authority::Snapshot> committed;
    };
    ArchivedRoom archiveHistory()
    {
        const auto id = archiveSource();
        auto selected = authority->selectArchives(
            RoomMigration::ArchiveBudget{}
        );
        if (!selected || selected->groups.size() != 1 ||
            selected->groups[0].records.empty())
            throw std::runtime_error("real ACK archive source missing"
            );
        const auto prior = selected->priorHeads.front();
        auto written = std::make_shared<
            std::optional<ReplayArchiveStore::WriteResult>>();
        if (!archives->write(
                std::move(selected->groups),
                [written](auto result)
                { written->emplace(std::move(result)); }
            ) ||
            !until([&] { return written->has_value(); }) ||
            !**written)
            throw std::runtime_error("real archive persistence failed"
            );
        const auto receipt = ***written;
        auto published = call(
            [id, prior, receipt](auto& work, auto capture)
            {
                work.roomChanges.push_back(
                    RoomArchivePublish{id, prior, receipt, 0}
                );
                capture(pong());
            }
        );
        if (!published.committed->directory->archive(id))
            throw std::runtime_error(
                "real archive WAL publication missing"
            );
        return {id, receipt, published.committed};
    }
    SessionBinding binding(std::uint64_t player)
    {
        for (const auto& entry :
             authority->snapshot()->core.registry.entries)
            if (entry.snapshot.playerId.value() == player)
                return entry.binding;
        throw std::runtime_error("missing fixture binding");
    }
};

TEST_F(
    LobbyAuthorityTest,
    SignedLoginRoomAndHighWatermarksSurviveSameBootReopen
)
{
    open();
    auto loginReply = login(7, 55);
    const auto saved = authority->snapshot();
    const auto encoded = encodeCoreCheckpoint(saved->core).value();
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, saved->revision);
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core).value(),
        encoded
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        saved->meta.SerializeAsString()
    );
    EXPECT_EQ(
        authority->snapshot()
            ->core.registry.entries.front()
            .snapshot.roomId,
        RoomId{55}
    );
    auto claims = tokens->verify(loginReply.session_token());
    ASSERT_TRUE(claims);
    EXPECT_EQ(
        claims->epoch,
        saved->core.registry.entries.front().snapshot.epoch
    );
}

TEST_F(
    LobbyAuthorityTest,
    GenericUnchangedPutsRetainCoreAnchorWithCaptureOffAndOn
)
{
    open();
    const auto baseline = authority->snapshot();
    const auto core = encodeCoreCheckpoint(baseline->core).value();
    const auto metadata = baseline->meta.SerializeAsString();
    close();
    const auto original = directory / "authority.wal";
    std::array<std::uintmax_t, 2> finalBytes{};
    std::atomic<unsigned> captured{0};
    for (std::size_t capture = 0; capture < 2; ++capture)
    {
        config.journal.directory = directory /
                                   std::to_string(capture);
        std::filesystem::create_directory(config.journal.directory);
        std::filesystem::copy_file(
            original,
            config.journal.directory / "authority.wal"
        );
        config.onAutoAck = {};
        if (capture)
            config.onAutoAck = [&](const auto&) { ++captured; };
        open();
        const auto before = authority->snapshot();
        ASSERT_EQ(before->revision, baseline->revision);
        ASSERT_EQ(encodeCoreCheckpoint(before->core).value(), core);
        ASSERT_EQ(before->meta.SerializeAsString(), metadata);
        holdWal();
        auto pending = submit([](auto&, auto captureReply)
                              { captureReply(pong()); });
        ASSERT_TRUE(until([] { return syncHeld.load(); }));
        EXPECT_FALSE(pending.result->has_value());
        EXPECT_EQ(authority->snapshot(), before);
        unblockSync();
        const auto committed = await(pending);
        ASSERT_TRUE(committed);
        EXPECT_EQ(
            committed->committed->revision,
            before->revision + 1
        );
        EXPECT_EQ(
            encodeCoreCheckpoint(committed->committed->core).value(),
            core
        );
        EXPECT_EQ(
            committed->committed->meta.SerializeAsString(),
            metadata
        );
        const auto path = config.journal.directory / "authority.wal";
        EXPECT_EQ(
            lastWalKeys(path),
            (std::set<std::string>{"authority/core"})
        );
        finalBytes[capture] = std::filesystem::file_size(path);
        const auto revision = committed->committed->revision;
        close();
        open();
        EXPECT_EQ(authority->snapshot()->revision, revision);
        EXPECT_EQ(
            encodeCoreCheckpoint(authority->snapshot()->core).value(),
            core
        );
        EXPECT_EQ(
            authority->snapshot()->meta.SerializeAsString(),
            metadata
        );
        close();
    }
    EXPECT_EQ(finalBytes[0], finalBytes[1]);
    EXPECT_EQ(captured, 0);
    config.onAutoAck = {};
}

TEST_F(LobbyAuthorityTest, GenericMetadataOnlyPutOmitsUnchangedCore)
{
    open();
    const auto initial = authority->snapshot();
    login(7);
    const auto before = authority->snapshot();
    ASSERT_NE(
        encodeCoreCheckpoint(before->core),
        encodeCoreCheckpoint(initial->core)
    );
    EXPECT_EQ(
        lastWalKeys(directory / "authority.wal"),
        (std::set<std::string>{"authority/core", "authority/meta"})
    );
    const auto core = encodeCoreCheckpoint(before->core).value();
    ASSERT_EQ(before->meta.transports_size(), 1);
    const auto oldDeadline = before->meta.transports(0)
                                 .lease_deadline_nanos();
    holdWal();
    auto pending = submit(
        [oldDeadline](auto& work, auto capture)
        {
            work.meta.mutable_transports(0)->set_lease_deadline_nanos(
                oldDeadline + 1'000'000
            );
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto after = committed->committed;
    EXPECT_EQ(after->revision, before->revision + 1);
    EXPECT_EQ(encodeCoreCheckpoint(after->core).value(), core);
    EXPECT_EQ(
        after->meta.transports(0).lease_deadline_nanos(),
        oldDeadline + 1'000'000
    );
    EXPECT_EQ(
        lastWalKeys(directory / "authority.wal"),
        (std::set<std::string>{"authority/meta"})
    );
    const auto metadata = after->meta.SerializeAsString();
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, after->revision);
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core).value(),
        core
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        metadata
    );
}

TEST_F(
    LobbyAuthorityTest,
    DomainOnlyCommitRetainsThePublishedRoomProjection
)
{
    open();
    const auto id = match();
    ready(id);
    const auto before = authority->snapshot();
    const auto* oldRoute = before->directory->find(id);
    ASSERT_TRUE(oldRoute);
    const auto image = before->roomImages.at(id);
    const auto oldEpoch = before->meta.reserved_epoch();
    holdWal();
    auto pending = submit(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    unblockSync();

    const auto result = await(pending);
    ASSERT_TRUE(result);
    const auto after = result->committed;
    EXPECT_EQ(after->revision, before->revision + 1);
    EXPECT_EQ(after->directory->revision(), after->revision);
    EXPECT_EQ(
        after->directory->controlRevision(),
        before->directory->controlRevision()
    );
    EXPECT_EQ(after->meta.reserved_epoch(), oldEpoch + 1);
    EXPECT_EQ(before->meta.reserved_epoch(), oldEpoch);
    const auto unchanged = after->roomChangesSince(before);
    ASSERT_TRUE(unchanged);
    EXPECT_TRUE(unchanged->empty());
    EXPECT_EQ(after->directory->find(id), oldRoute);
    EXPECT_EQ(&after->roomImages, &before->roomImages);
    EXPECT_EQ(after->roomImages.at(id), image);

    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(recovered->revision, after->revision);
    EXPECT_FALSE(recovered->roomChangesSince(after));
    EXPECT_EQ(recovered->meta.reserved_epoch(), oldEpoch + 1);
    const auto* recoveredRoute = recovered->directory->find(id);
    ASSERT_TRUE(recoveredRoute);
    EXPECT_EQ(recoveredRoute->image, oldRoute->image);
}

TEST_F(LobbyAuthorityTest, RoomOnlyNoopRetainsDomainAfterRealSync)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    const auto core = encodeCoreCheckpoint(before->core).value();
    const auto meta = before->meta.SerializeAsString();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    pending.cancel();
    unblockSync();
    auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto next = committed->committed;
    EXPECT_EQ(next->revision, before->revision + 1);
    EXPECT_EQ(next->directory->revision(), next->revision);
    EXPECT_EQ(&next->core, &before->core);
    EXPECT_EQ(&next->meta, &before->meta);
    EXPECT_EQ(encodeCoreCheckpoint(next->core).value(), core);
    EXPECT_EQ(next->meta.SerializeAsString(), meta);
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, next->revision);
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core).value(),
        core
    );
    EXPECT_EQ(authority->snapshot()->meta.SerializeAsString(), meta);
}

TEST_F(LobbyAuthorityTest, RoomOnlyPruneDoesNotRewriteUnchangedDomain)
{
    open();
    const auto id = manual();
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto view = authority->snapshot();
            const auto* route = view->directory->find(id);
            return route && !route->inbox.empty();
        }
    ));
    auto applied = applyAcceptedCutoff(id);
    ASSERT_TRUE(await(applied));
    const auto before = authority->snapshot();
    ASSERT_FALSE(before->directory->find(id)->receipts.empty());
    milliseconds = 11001;
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    auto pruned = await(pending);
    ASSERT_TRUE(pruned);
    EXPECT_TRUE(
        pruned->committed->directory->find(id)->receipts.empty()
    );
    EXPECT_EQ(pruned->committed->revision, before->revision + 1);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_FALSE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    EXPECT_TRUE(std::any_of(
        keys.begin(),
        keys.end(),
        [](const auto& key)
        { return key.starts_with("room-directory/"); }
    ));
}

TEST_F(
    LobbyAuthorityTest, SnapshotCopiesKeepConstDomainAliveAfterMove
)
{
    static_assert(std::is_const_v<std::remove_reference_t<decltype((
                      std::declval<const Authority::Snapshot&>().core
                  ))>>);
    static_assert(std::is_const_v<std::remove_reference_t<decltype((
                      std::declval<const Authority::Snapshot&>().meta
                  ))>>);
    open();
    manual();
    auto original = authority->snapshot();
    const auto core = encodeCoreCheckpoint(original->core).value();
    const auto meta = original->meta.SerializeAsString();
    auto copied = std::make_unique<Authority::Snapshot>(*original);
    auto moved = std::make_unique<Authority::Snapshot>(
        std::move(*copied)
    );
    EXPECT_EQ(&copied->core, &moved->core);
    EXPECT_EQ(&copied->meta, &moved->meta);
    original.reset();
    moved.reset();
    call(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    close();
    EXPECT_EQ(encodeCoreCheckpoint(copied->core).value(), core);
    EXPECT_EQ(copied->meta.SerializeAsString(), meta);
}

TEST_F(
    LobbyAuthorityTest,
    RoomBuilderCannotExceedEncodedPayloadDeclaration
)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong(123)};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    auto result = await(pending);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::Capacity);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(authority->stats().pending, 0U);
}

TEST_F(
    LobbyAuthorityTest,
    RoomBudgetCreditSurvivesQueueAndReturnsAfterCancelDelivery
)
{
    config.maxPending = 8;
    open();
    const auto id = manual();
    const auto credit = config.journal.maxRecordBytes;
    ASSERT_EQ(config.journal.maxPendingBytes / credit, 4U);
    std::vector<Pending> pending;
    for (unsigned i = 0; i != 4; ++i)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto call = authority->submitRooms(
            {1, credit},
            [id](const auto&, auto, auto) {
                return Authority::RoomDelta{
                    {RoomPruneReceipts{id}},
                    pong()};
            },
            Authority::Clock::now() + 3s,
            [result = item.result](Result value)
            { result->emplace(std::move(value)); }
        );
        ASSERT_TRUE(call);
        item.cancel = std::move(*call);
        pending.push_back(std::move(item));
    }
    EXPECT_EQ(authority->stats().pending, 4U);
    auto rejected = authority->submitRooms(
        {1, credit},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [](Result) { ADD_FAILURE() << "byte rejection called back"; }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::Capacity);
    pending.front().cancel();
    auto cancelled = await(pending.front());
    ASSERT_FALSE(cancelled);
    EXPECT_EQ(cancelled.error(), Authority::Error::Cancelled);
    Pending retry{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, credit},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = retry.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    EXPECT_TRUE(await(retry));
    for (std::size_t i = 1; i < pending.size(); ++i)
        EXPECT_TRUE(await(pending[i]));
    EXPECT_EQ(authority->stats().pending, 0U);
}

TEST_F(LobbyAuthorityTest, TypedBatchStopsAtGenericBarrierAndSameRoom)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const auto first = manual(55), second = manual(56);
    const auto before = authority->snapshot();
    std::vector<Pending> pending;
    std::vector<std::uint64_t> revisions;
    auto enqueue = [&](RoomIdentity id)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submitRooms(
            {1, 1024},
            [id](const auto&, auto, auto) {
                return Authority::RoomDelta{
                    {RoomPruneReceipts{id}},
                    pong()};
            },
            Authority::Clock::now() + 3s,
            [result = item.result](Result value)
            { result->emplace(std::move(value)); }
        );
        if (!admitted)
            throw std::runtime_error("typed batch fixture rejected");
        item.cancel = std::move(*admitted);
        pending.push_back(std::move(item));
    };
    enqueue(first);
    enqueue(first);
    auto generic = submit(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    enqueue(first);
    enqueue(second);
    for (auto& item : pending)
    {
        auto result = await(item);
        ASSERT_TRUE(result);
        revisions.push_back(result->committed->revision);
    }
    auto control = await(generic);
    ASSERT_TRUE(control);
    EXPECT_LT(revisions[0], revisions[1]);
    EXPECT_LT(revisions[1], control->committed->revision);
    EXPECT_LT(control->committed->revision, revisions[2]);
    EXPECT_EQ(revisions[2], revisions[3]);
    EXPECT_EQ(revisions[0], before->revision + 1);
}

TEST_F(
    LobbyAuthorityTest,
    UnacknowledgedPulsePreservesEmptyQueueMaintenance
)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    milliseconds = 50;
    authority->requestTick();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(await(pending));
    ASSERT_TRUE(until(
        [&]
        {
            const auto view = authority->snapshot();
            return view->core.queue.lastNow &&
                   *view->core.queue.lastNow ==
                       Authority::Clock::time_point{} + 50ms;
        }
    ));
    EXPECT_NE(&authority->snapshot()->core, &before->core);
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->admittedTick,
        1U
    );
}

TEST_F(LobbyAuthorityTest, RoomOnlyEntryCannotAdmitPublicIngress)
{
    open();
    const auto id = manual();
    const auto before = authority->snapshot();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto)
        {
            return Authority::RoomDelta{
                {RoomAccept{
                    id,
                    1,
                    {"bypass", RoomIngressKind::Input, 0, "x"}}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    auto rejected = await(pending);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
}

TEST_F(
    LobbyAuthorityTest,
    PhysicalSyncHoldsPublicationAndCancellationAfterAdmissionStillCommits
)
{
    config.maxPending = 1;
    open();
    login(7);
    const auto current = binding(7);
    auto reserved = call(
        [](auto& work, auto capture)
        {
            auto* pending = work.meta.add_pending_rooms();
            pending->set_room_id(55);
            pending->set_incarnation(1);
            pending->set_created_unix_ms(
                static_cast<std::uint64_t>(work.wallNow) * 1000
            );
            pending->set_deadline_nanos(10'000'000'000LL);
            work.meta.set_incarnation_high_water(1);
            capture(pong());
        }
    );
    const auto created = service::room::RoomRuntime::create(
        RoomId{55},
        1,
        workerPolicy()
    );
    ASSERT_TRUE(created);
    const auto value = workerImage(*created, 0);
    const RoomIdentity id{55, 1};
    const auto old = authority->snapshot();
    ASSERT_TRUE(old->roomImages.empty());
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    auto pending = submit(
        [current, id, value](auto& candidate, auto capture)
        {
            candidate.roomChanges.push_back(
                RoomCreate{id, "worker-a", value}
            );
            candidate.meta.clear_pending_rooms();
            if (!candidate.online->joinRoom(current, RoomId{55}))
                throw std::runtime_error("join failed");
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), old);
    EXPECT_TRUE(authority->stats().writeInFlight);
    auto forbidden = authority->submit(
        [](auto&, auto capture) { capture(pong()); },
        Authority::Clock::now() + 1s,
        [](Result)
        { ADD_FAILURE() << "rejected operation called back"; }
    );
    ASSERT_FALSE(forbidden);
    EXPECT_EQ(forbidden.error(), Authority::Error::Capacity);
    pending.cancel();
    authority->stop();
    EXPECT_FALSE(authority->stats().stopped);
    EXPECT_EQ(authority->snapshot(), old);
    unblockSync();
    auto result = await(pending);
    ASSERT_TRUE(result);
    EXPECT_EQ(result->committed->revision, old->revision + 1);
    EXPECT_TRUE(old->roomImages.empty());
    EXPECT_EQ(
        result->committed->roomImages.at(id)->actor,
        created->actor
    );
    EXPECT_NE(result->committed->directory, old->directory);
    EXPECT_EQ(
        result->committed->directory->revision(),
        result->committed->revision
    );
    EXPECT_TRUE(result->committed->core.rooms.actors.empty());
    EXPECT_EQ(
        result->committed->core.registry.entries.front()
            .snapshot.roomId,
        RoomId{55}
    );
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_TRUE(authority->stats().journal.closed);
}

TEST_F(
    LobbyAuthorityTest,
    PreAdmissionCancellationAndQueuedStopDoNotMutateCommittedState
)
{
    open();
    const auto old = authority->snapshot();
    auto cancelled = submit(
        [](auto& candidate, auto capture)
        {
            candidate.meta.set_reserved_epoch(
                candidate.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    cancelled.cancel();
    auto result = await(cancelled);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::Cancelled);
    EXPECT_EQ(authority->snapshot(), old);
    auto waiting = submit(
        [](auto&, auto capture) { capture(pong()); },
        true
    );
    authority->stop();
    auto stopped = await(waiting);
    ASSERT_FALSE(stopped);
    EXPECT_EQ(stopped.error(), Authority::Error::Cancelled);
    EXPECT_EQ(authority->snapshot(), old);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(authority->stats().pending, 0u);
}

TEST_F(
    LobbyAuthorityTest,
    JournalCapacityFailureKeepsTheOldSnapshotAndCandidateEffects
)
{
    config.journal.maxRecordBytes = 8192;
    config.journal.maxBytes = 32768;
    open();
    login(7);
    const auto old = authority->snapshot();
    auto pending = submit(
        [](auto& candidate, auto capture)
        {
            const auto entry = candidate.online->checkpoint()
                                   .entries.front();
            arena::protocol::Envelope reply;
            reply.set_msg_id(arena::protocol::MSG_ERROR);
            reply.mutable_error()->set_message(std::string(16384, 'x')
            );
            auto* receipt = candidate.meta.add_receipts();
            receipt->set_key("oversized-record");
            receipt->set_method(
                arena::protocol::MSG_SESSION_STATE_REQUEST
            );
            receipt->set_request_fingerprint(std::string(32, 'f'));
            receipt->set_player_id(entry.snapshot.playerId.value());
            receipt->set_session_id(entry.snapshot.sessionId.value());
            receipt->set_epoch(entry.snapshot.epoch);
            receipt->set_expires_nanos(1000000000);
            receipt->set_reply(reply.SerializeAsString());
            capture(pong());
        }
    );
    auto result = await(pending);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::Capacity);
    EXPECT_EQ(authority->snapshot(), old);
    EXPECT_TRUE(authority->stats().ready);
    EXPECT_EQ(authority->stats().pending, 0u);
}

TEST_F(
    LobbyAuthorityTest,
    UncertainSyncQuarantinesWithoutPublishingAndReopenReconcilesActualBytes
)
{
    open();
    login(7);
    const auto old = authority->snapshot();
    const auto current = binding(7);
    failNextSync = true;
    auto pending = submit(
        [current](auto& candidate, auto capture)
        {
            if (!candidate.online->joinRoom(current, RoomId{55}))
                throw std::runtime_error("join failed");
            capture(pong());
        }
    );
    auto result = await(pending);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::OutcomeUnknown);
    EXPECT_EQ(authority->snapshot(), old);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_TRUE(authority->stats().failed);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, old->revision + 1);
    EXPECT_EQ(
        authority->snapshot()
            ->core.registry.entries.front()
            .snapshot.roomId,
        RoomId{55}
    );
}

TEST_F(
    LobbyAuthorityTest,
    TwoPlayersMatchReadyAndOneHundredWorkerCutoffsRecoverTheSameChecksums
)
{
    open();
    const auto id = match();
    ready(id);
    ASSERT_EQ(
        authority->snapshot()->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Playing
    );
    auto reference = service::room::RoomActor::restore(
        authority->snapshot()->roomImages.at(id)->actor,
        config.rooms.actor
    );
    ASSERT_TRUE(reference);
    std::mt19937 random(0xA11CEu);
    for (std::uint64_t sequence = 1; sequence <= 100; ++sequence)
    {
        const auto before = (*reference)->snapshot();
        std::vector<service::room::Member> members;
        for (const auto& player : before.players)
            members.push_back(player.member);
        const auto dx = static_cast<std::int32_t>(random() % 3) - 1;
        const auto dy = static_cast<std::int32_t>(random() % 3) - 1;
        const auto expected = (*reference)
                                  ->step(
                                      members,
                                      {{before.players.front().member,
                                        sequence,
                                        dx,
                                        dy}}
                                  )
                                  .snapshot;
        auto command = workerCommand(
            id,
            service::room::RuntimeCommandKind::Input,
            7
        );
        command.sequence = sequence;
        command.dx = dx;
        command.dy = dy;
        const auto committed = workerStep(id, {command});
        EXPECT_EQ(
            committed.committed->roomImages.at(id)->actor,
            expected
        );
        EXPECT_EQ(committed.reply->request_id(), expected.checksum);
        EXPECT_TRUE(committed.committed->core.rooms.actors.empty());
        EXPECT_TRUE(committed.committed->core.distributedRooms);
        EXPECT_EQ(
            committed.committed->directory->revision(),
            committed.committed->revision
        );
        if (sequence % 10 == 0)
        {
            close();
            open();
            EXPECT_EQ(
                authority->snapshot()->roomImages.at(id)->actor,
                expected
            );
        }
    }
    const auto
        final = authority->snapshot()->roomImages.at(id)->actor;
    close();
    AtomicJournal journal(context.get_executor(), config.journal);
    const auto archives = assembleReplayArchives(
        *journal.snapshot(),
        {},
        config.journal.maxKeys
    );
    ASSERT_TRUE(archives);
    ASSERT_EQ(archives->size(), 1u);
    EXPECT_EQ(archives->front().finalSnapshot, final);
    EXPECT_GE(archives->front().log.ticks.size(), 100u);
    journal.stop();
    ASSERT_TRUE(until([&] { return journal.stats().closed; }));
}

TEST_F(
    LobbyAuthorityTest,
    ZeroAttemptBlockedSettlementKeepsItsOriginalBudgetAcrossReopen
)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match();
    ready(id);
    const auto image = authority->snapshot()->roomImages.at(id);
    ASSERT_EQ(
        image->managed->phase,
        service::room::RuntimePhase::Settling
    );
    const auto& match = *image->managed;
    settlementIntent(id);
    const auto original = authority->snapshot()->meta.settlements(0);
    milliseconds += 1000;
    service::room::RuntimeCommand failed;
    failed.kind = service::room::RuntimeCommandKind::SettlementAck;
    failed.matchId = match.allocation.matchId;
    failed.committed = false;
    workerStep(id, {failed}, false, true);
    close();
    open();
    const auto restored = authority->snapshot()->meta.settlements(0);
    EXPECT_EQ(
        restored.phase(),
        arena::lobby_meta::SettlementDelivery::BLOCKED
    );
    EXPECT_EQ(restored.attempts(), 0u);
    EXPECT_EQ(restored.deadline_nanos(), original.deadline_nanos());
    const auto before = authority->snapshot();
    auto reset = submit(
        [](auto& work, auto capture)
        {
            work.meta.mutable_settlements(0)->set_deadline_nanos(
                work.meta.settlements(0).deadline_nanos() + 1
            );
            capture(pong());
        }
    );
    ASSERT_FALSE(await(reset));
    EXPECT_EQ(authority->snapshot(), before);
    auto dropped = submit(
        [](auto& work, auto capture)
        {
            work.meta.clear_settlements();
            capture(pong());
        }
    );
    EXPECT_FALSE(await(dropped));
    EXPECT_EQ(authority->snapshot(), before);
}

TEST_F(
    LobbyAuthorityTest,
    DurableSettlementAckMayPrecedeWorkerFinishAndSurvivesReopen
)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match();
    ready(id);
    settlementIntent(id);
    service::room::RuntimeCommand ack;
    ack.kind = service::room::RuntimeCommandKind::SettlementAck;
    ack.matchId = authority->snapshot()
                      ->roomImages.at(id)
                      ->managed->allocation.matchId;
    ack.committed = true;
    const auto bytes = service::room::wire::encodeCommand(ack);
    ASSERT_TRUE(bytes);
    const auto before = authority->snapshot();
    auto forged = submit(
        [](auto& work, auto capture)
        {
            auto* intent = work.meta.mutable_settlements(0);
            intent->set_attempts(1);
            intent->set_phase(
                arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
            );
            capture(pong());
        }
    );
    EXPECT_FALSE(await(forged));
    EXPECT_EQ(authority->snapshot(), before);
    call(
        [id, payload = *bytes](auto& work, auto capture)
        {
            auto* intent = work.meta.mutable_settlements(0);
            intent->set_attempts(1);
            intent->set_phase(
                arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
            );
            intent->set_retention_deadline_nanos(
                work.now.time_since_epoch().count() + 30'000'000'000LL
            );
            work.roomChanges.push_back(RoomAccept{
                id,
                1,
                {"ack", RoomIngressKind::Settlement, 0, payload}});
            capture(pong());
        }
    );
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()->meta.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    call([](auto&, auto capture) { capture(pong()); }, true);
    const auto snapshot = authority->snapshot();
    const auto* route = snapshot->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 2u);
    auto cutoff = service::room::wire::decodeCutoff(
        route->inbox.back().operation.payload
    );
    ASSERT_TRUE(cutoff);
    cutoff->commands.push_back(ack);
    const auto proposal = service::room::RoomRuntime::step(
        *snapshot->roomImages.at(id),
        *cutoff
    );
    ASSERT_TRUE(proposal);
    ASSERT_TRUE(proposal->releaseMembership);
    ASSERT_FALSE(proposal->replay);
    const auto value = workerImage(
        proposal->image,
        route->inbox.back().sequence
    );
    const std::vector<RoomAppliedReply> replies{
        {route->inbox[0].sequence, {}},
        {route->inbox[1].sequence, {}}};
    call(
        [id,
         value,
         replies,
         match = ack.matchId](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomApply{id, "worker-a", 1, value, replies, {}}
            );
            if (!work.online->finishMatch(RoomId{id.room}, match))
                throw std::runtime_error("finish failed");
            capture(pong());
        }
    );
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Finished
    );
    EXPECT_TRUE(authority->snapshot()->core.registry.rooms.empty());
    const auto finished = authority->snapshot();
    const auto finishedRoute = *finished->directory->find(id);
    Pending forbidden{std::make_shared<std::optional<Result>>(), {}};
    auto typed = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [finishedRoute](const auto&, auto, auto)
        {
            return Authority::RoomDelta{
                {RoomApply{
                    finishedRoute.identity,
                    finishedRoute.owner,
                    finishedRoute.ownerEpoch,
                    finishedRoute.image,
                    {},
                    {}}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = forbidden.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(typed);
    auto rejected = await(forbidden);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), finished);
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Finished
    );
}

TEST_F(
    LobbyAuthorityTest,
    FinalApplyAndRetireMoveKnownCountersExactlyOnce
)
{
    open();
    login(7, 55);
    const auto id = manual();
    auto input = workerCommand(
        id,
        service::room::RuntimeCommandKind::Input,
        7
    );
    input.sequence = 1;
    input.dx = 1;
    workerStep(id, {input}, true);
    const auto snapshot = authority->snapshot();
    EXPECT_TRUE(snapshot->roomImages.empty());
    EXPECT_EQ(snapshot->core.rooms.unattributedCounters.ticks, 1u);
    EXPECT_EQ(snapshot->core.rooms.unattributedCounters.applied, 1u);
    const auto route = *snapshot->directory->find(id);
    ASSERT_EQ(route.lifecycle, RoomRouteLifecycle::Retired);
    call(
        [id, route](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomRetire{
                id,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(id, route.image)});
            capture(pong());
        }
    );
    EXPECT_EQ(
        authority->snapshot()->core.rooms.unattributedCounters.ticks,
        1u
    );
    EXPECT_EQ(
        authority->snapshot()
            ->core.rooms.unattributedCounters.applied,
        1u
    );
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()
            ->core.rooms.unattributedCounters.applied,
        1u
    );
    EXPECT_TRUE(authority->snapshot()->roomImages.empty());
}

TEST_F(
    LobbyAuthorityTest,
    PendingRoomReservationCannotRenewOrPublishWithoutItsDurableIdentity
)
{
    open();
    login(7);
    call(
        [](auto& work, auto capture)
        {
            auto* p = work.meta.add_pending_rooms();
            p->set_room_id(55);
            p->set_incarnation(1);
            p->set_created_unix_ms(1700000000000);
            p->set_deadline_nanos(10'000'000'000LL);
            work.meta.set_incarnation_high_water(1);
            capture(pong());
        }
    );
    const auto before = authority->snapshot();
    auto renewed = submit(
        [](auto& work, auto capture)
        {
            work.meta.mutable_pending_rooms(0)->set_deadline_nanos(
                11'000'000'000LL
            );
            capture(pong());
        }
    );
    EXPECT_FALSE(await(renewed));
    EXPECT_EQ(authority->snapshot(), before);
    const RoomIdentity id{55, 1};
    const auto created = service::room::RoomRuntime::create(
        RoomId{55},
        1,
        workerPolicy()
    );
    ASSERT_TRUE(created);
    const auto value = workerImage(*created, 0);
    call(
        [id, value](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomCreate{id, "worker-a", value}
            );
            capture(pong());
        }
    );
    call([](auto&, auto capture) { capture(pong()); }, true);
    EXPECT_TRUE(
        authority->snapshot()->directory->find(id)->inbox.empty()
    );
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->logicalCutoff,
        0u
    );
    EXPECT_EQ(authority->snapshot()->meta.pending_rooms_size(), 1);
    const auto current = binding(7);
    call(
        [current](auto& work, auto capture)
        {
            if (!work.online->joinRoom(current, RoomId{55}))
                throw std::runtime_error("final join failed");
            work.meta.clear_pending_rooms();
            capture(pong());
        }
    );
    call([](auto&, auto capture) { capture(pong()); }, true);
    ASSERT_EQ(
        authority->snapshot()->directory->find(id)->inbox.size(),
        1u
    );
    EXPECT_EQ(
        authority->snapshot()
            ->directory->find(id)
            ->inbox.front()
            .operation.kind,
        RoomIngressKind::Tick
    );
    EXPECT_TRUE(authority->snapshot()->meta.pending_rooms().empty());
    EXPECT_TRUE(authority->snapshot()->core.rooms.actors.empty());
}

TEST_F(
    LobbyAuthorityTest,
    InvalidContinuationJobCannotConsumeAnUnadmittedRoomTarget
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    auto first = submit(
        [](auto&, auto capture) { capture(pong()); },
        true
    );
    auto invalid = submit(
        [](auto&, auto capture)
        {
            capture(pong());
            capture(pong());
        },
        true
    );
    authority->requestTick();
    ASSERT_TRUE(await(first));
    auto rejected = await(invalid);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    ASSERT_TRUE(until(
        [&]
        {
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](auto id)
                {
                    return authority->snapshot()
                               ->directory->find(id)
                               ->admittedTick == 1;
                }
            );
        }
    ));
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id
        );
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
    }
}

TEST_F(
    LobbyAuthorityTest,
    FrozenManualTargetResumesAfterAbortAndDoesNotLeakToANewIncarnation
)
{
    open();
    const auto id = manual();
    call(
        [id](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomPrepare{id, 1, 1, "worker-b", 5'000'000'000LL}
            );
            work.roomChanges.push_back(RoomFreeze{id, 1, false});
            capture(pong());
        }
    );
    authority->requestTick();
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->admittedTick,
        0u
    );
    EXPECT_TRUE(
        authority->snapshot()->directory->find(id)->inbox.empty()
    );
    call(
        [id](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomAbort{id, 1});
            capture(pong());
        }
    );
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()
                       ->directory->find(id)
                       ->admittedTick == 1;
        }
    ));
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->ownerEpoch,
        3u
    );
    auto applied = applyAcceptedCutoff(id);
    ASSERT_TRUE(await(applied));
    const auto old = *authority->snapshot()->directory->find(id);
    call(
        [id, old](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomRetire{
                id,
                old.owner,
                old.ownerEpoch,
                old.image.cursor,
                roomImageFingerprint(id, old.image)});
            capture(pong());
        }
    );
    ASSERT_EQ(
        authority->snapshot()->directory->find(id)->lifecycle,
        RoomRouteLifecycle::Retired
    );
    const auto replacement = manual(id.room);
    ASSERT_NE(replacement.incarnation, id.incarnation);
    EXPECT_EQ(
        authority->snapshot()
            ->directory->find(replacement)
            ->admittedTick,
        0u
    );
    EXPECT_TRUE(authority->snapshot()
                    ->directory->find(replacement)
                    ->inbox.empty());
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()
                       ->directory->find(replacement)
                       ->admittedTick == 1;
        }
    ));
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->admittedTick,
        1u
    );
}

TEST_F(
    LobbyAuthorityTest,
    StopDrainsTheAdmittedRoundWriteWithoutStartingItsContinuation
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    const auto before = authority->snapshot();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    authority->stop();
    EXPECT_FALSE(authority->stats().stopped);
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    std::uint64_t admitted = 0;
    for (const auto id : ids)
        admitted += authority->snapshot()
                        ->directory->find(id)
                        ->admittedTick;
    EXPECT_EQ(admitted, 2u);
    EXPECT_EQ(authority->snapshot()->revision, before->revision + 1);
    EXPECT_TRUE(authority->stats().journal.closed);
    EXPECT_EQ(authority->stats().pending, 0u);
}

TEST_F(
    LobbyAuthorityTest,
    RealSteadyDueDebtSurvivesHeldWalAndUsesTheOriginalCanonicalAckLag
)
{
    open();
    const auto id = manual();
    close();
    config.autoTicks = true;
    milliseconds = 777;
    open();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    const auto heldAt = Authority::Clock::now();
    const auto releaseAfter = heldAt + 175ms;
    ASSERT_TRUE(until(
        [&]
        {
            return Authority::Clock::now() >= releaseAfter &&
                   authority->stats().autoDue >= 3;
        }
    ));
    const auto held = authority->stats();
    EXPECT_EQ(held.autoAdmitted, 0u);
    EXPECT_EQ(held.autoApplied, 0u);
    EXPECT_EQ(held.pendingAutoDebt, held.autoDue);
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->admittedTick,
        0u
    );
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->logicalCutoff,
        0u
    );
    RecordProperty(
        "original_due_hold_start_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                heldAt.time_since_epoch()
            )
                .count()
        )
    );
    RecordProperty(
        "release_not_before_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                releaseAfter.time_since_epoch()
            )
                .count()
        )
    );
    RecordProperty(
        "captured_due_before_release",
        std::to_string(held.autoDue)
    );
    unblockSync();
    ASSERT_TRUE(
        until([&] { return authority->stats().autoAdmitted >= 1; })
    );
    for (std::uint64_t ordinal = 1; ordinal <= held.autoDue;
         ++ordinal)
    {
        ASSERT_TRUE(until(
            [&]
            {
                return authority->snapshot()
                           ->directory->find(id)
                           ->admittedTick >= ordinal;
            }
        ));
        const auto* route = authority->snapshot()->directory->find(id
        );
        ASSERT_EQ(route->admittedTick, ordinal);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, ordinal);
        const auto beforeApply = authority->stats().autoApplied;
        auto applied = applyAcceptedCutoff(id);
        ASSERT_TRUE(await(applied));
        EXPECT_EQ(authority->stats().autoApplied, beforeApply + 1);
        EXPECT_EQ(
            authority->snapshot()->roomImages.at(id)->logicalCutoff,
            ordinal
        );
    }
    const auto completed = authority->stats();
    EXPECT_GE(completed.autoApplied, held.autoDue);
    EXPECT_EQ(
        completed.pendingAutoDebt,
        completed.autoDue - completed.autoApplied
    );
    EXPECT_GE(completed.maxAutoAckLagNanos, 175'000'000u);
    RecordProperty(
        "last_canonical_ack_observed_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                Authority::Clock::now().time_since_epoch()
            )
                .count()
        )
    );
    RecordProperty(
        "max_original_due_to_canonical_ack_ns",
        std::to_string(completed.maxAutoAckLagNanos)
    );
    EXPECT_GE(
        completed.lastAutoAckNanos,
        completed.lastAutoAckDueNanos
    );
    EXPECT_LE(
        completed.lastAutoAckNanos - completed.lastAutoAckDueNanos,
        completed.maxAutoAckLagNanos
    );
    RecordProperty(
        "last_original_due_ns",
        std::to_string(completed.lastAutoAckDueNanos)
    );
    RecordProperty(
        "last_actual_canonical_ack_ns",
        std::to_string(completed.lastAutoAckNanos)
    );
    const auto last = authority->snapshot()
                          ->roomImages.at(id)
                          ->logicalCutoff;
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(authority->stats().autoDue, 0u);
    EXPECT_EQ(authority->stats().autoApplied, 0u);
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->logicalCutoff,
        last
    );
}

TEST_F(
    LobbyAuthorityTest,
    OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl
)
{
    config.rooms.maxRooms = 257;
    open();
    std::vector<RoomIdentity> ids;
    for (std::uint64_t first = 1; first <= 257; first += 128)
    {
        const auto last = std::min<std::uint64_t>(257, first + 127);
        std::vector<arena::lobby_meta::PendingRoom> reservations;
        call(
            [first, last, &reservations](auto& work, auto capture)
            {
                for (auto room = first; room <= last; ++room)
                {
                    auto* pending = work.meta.add_pending_rooms();
                    pending->set_room_id(room);
                    pending->set_incarnation(
                        work.meta.incarnation_high_water() + 1
                    );
                    work.meta.set_incarnation_high_water(
                        pending->incarnation()
                    );
                    pending->set_created_unix_ms(
                        static_cast<std::uint64_t>(work.wallNow) *
                        1000
                    );
                    pending->set_deadline_nanos(10'000'000'000LL);
                    reservations.push_back(*pending);
                }
                capture(pong());
            }
        );
        std::vector<RoomCreate> creates;
        for (const auto& reservation : reservations)
        {
            const RoomIdentity id{
                reservation.room_id(),
                reservation.incarnation()};
            auto image = service::room::RoomRuntime::create(
                RoomId{id.room},
                id.incarnation,
                workerPolicy()
            );
            ASSERT_TRUE(image);
            creates.push_back(
                RoomCreate{id, "worker-a", workerImage(*image, 0)}
            );
            ids.push_back(id);
        }
        call(
            [creates](auto& work, auto capture)
            {
                for (const auto& create : creates)
                    work.roomChanges.push_back(create);
                work.meta.clear_pending_rooms();
                capture(pong());
            }
        );
    }
    const auto admitted = [&](const auto& snapshot)
    {
        return std::count_if(
            ids.begin(),
            ids.end(),
            [&](auto id) {
                return snapshot->directory->find(id)->admittedTick ==
                       1;
            }
        );
    };
    const auto before = authority->snapshot();
    milliseconds = 777;
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    auto control = submit([](auto&, auto capture)
                          { capture(pong(123)); });
    unblockSync();
    auto controlled = await(control);
    ASSERT_TRUE(controlled);
    EXPECT_GT(admitted(controlled->committed), 0);
    EXPECT_LT(admitted(controlled->committed), 257);
    ASSERT_TRUE(
        until([&] { return admitted(authority->snapshot()) == 257; })
    );
    const auto complete = authority->snapshot();
    EXPECT_GE(complete->revision - before->revision, 4u);
    for (const auto id : ids)
    {
        const auto* route = complete->directory->find(id);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
        auto cutoff = service::room::wire::decodeCutoff(
            route->inbox.front().operation.payload
        );
        ASSERT_TRUE(cutoff);
        EXPECT_EQ(cutoff->nowNanos, 777'000'000);
        EXPECT_EQ(complete->roomImages.at(id)->logicalCutoff, 0u);
    }
    // A still-pending durable cutoff already satisfies another pulse.
    authority->requestTick();
    call([](auto&, auto capture) { capture(pong()); });
    close();
    open();
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id
        );
        EXPECT_EQ(route->admittedTick, 1u);
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(route->inbox.front().operation.tick, 1u);
    }
}

TEST_F(
    LobbyAuthorityTest,
    PureValueCutoffsAreBoundedFairAndDoNotDuplicatePendingTicks
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const std::array ids{manual(55), manual(56), manual(57)};
    const auto tick = [&]
    {
        const auto revision = authority->snapshot()->revision;
        milliseconds += 50;
        authority->requestTick();
        ASSERT_TRUE(until(
            [&] { return authority->snapshot()->revision > revision; }
        ));
    };
    tick();
    // One logical round continues through multiple bounded WAL
    // writes.
    ASSERT_TRUE(until(
        [&]
        {
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](auto id)
                {
                    return authority->snapshot()
                               ->directory->find(id)
                               ->admittedTick == 1;
                }
            );
        }
    ));
    tick();
    for (const auto id : ids)
    {
        const auto* route = authority->snapshot()->directory->find(id
        );
        ASSERT_EQ(route->inbox.size(), 1u);
        EXPECT_EQ(
            route->inbox[0].operation.kind,
            RoomIngressKind::Tick
        );
        EXPECT_EQ(route->inbox[0].operation.tick, 1u);
        EXPECT_EQ(
            authority->snapshot()->roomImages.at(id)->logicalCutoff,
            0u
        );
        EXPECT_EQ(
            authority->snapshot()->roomImages.at(id)->actor.tick,
            0u
        );
    }
    tick();
    for (const auto id : ids)
        EXPECT_EQ(
            authority->snapshot()->directory->find(id)->inbox.size(),
            1u
        );
}

TEST_F(LobbyAuthorityTest, DisjointApplyAndCutoffShareOneDurableWrite)
{
    open();
    const auto applying = manual(55);
    login(9, applying.room);
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()
                       ->directory->find(applying)
                       ->admittedTick == 1;
        }
    ));
    const auto apply = prepareAcceptedCutoff(applying);
    const auto due = manual(56);

    // This tick changes the due room in its prefix. Its cutoff must
    // wait for a turn that sees the committed route.
    Pending tick{std::make_shared<std::optional<Result>>(), {}};
    const auto lifetime = std::make_shared<int>(0);
    holdWal();
    auto admittedTick = authority->submit(
        [due](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomPruneReceipts{due});
            capture(pong());
        },
        Authority::Clock::now() + 3s,
        [this,
         result = tick.result,
         arm = std::weak_ptr<int>(lifetime)](Result value)
        {
            if (value && !arm.expired())
                holdWal();
            result->emplace(std::move(value));
        },
        true
    );
    ASSERT_TRUE(admittedTick);
    tick.cancel = std::move(*admittedTick);
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));

    Pending applied{std::make_shared<std::optional<Result>>(), {}};
    auto admittedApply = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [apply](const auto&, auto, auto) {
            return Authority::RoomDelta{{apply}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = applied.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admittedApply);
    applied.cancel = std::move(*admittedApply);
    unblockSync();

    const auto first = await(tick);
    ASSERT_TRUE(first);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), first->committed);
    EXPECT_EQ(
        first->committed->directory->find(due)->admittedTick,
        0u
    );
    EXPECT_EQ(
        first->committed->directory->find(applying)
            ->image.logicalTick,
        0u
    );
    EXPECT_FALSE(applied.result->has_value());
    unblockSync();

    const auto result = await(applied);
    ASSERT_TRUE(result) << static_cast<int>(result.error());
    const auto combined = result->committed;
    EXPECT_EQ(combined->revision, first->committed->revision + 1);
    EXPECT_EQ(&combined->core, &first->committed->core);
    EXPECT_EQ(&combined->meta, &first->committed->meta);
    const auto appliedRoute = *combined->directory->find(applying);
    const auto dueRoute = *combined->directory->find(due);
    EXPECT_EQ(appliedRoute.image, apply.image);
    EXPECT_EQ(appliedRoute.admittedTick, 1u);
    EXPECT_TRUE(appliedRoute.inbox.empty());
    EXPECT_EQ(dueRoute.admittedTick, 1u);
    ASSERT_EQ(dueRoute.inbox.size(), 1u);
    EXPECT_EQ(
        dueRoute.inbox.front().operation.kind,
        RoomIngressKind::Tick
    );
    EXPECT_EQ(dueRoute.image.logicalTick, 0u);

    close();
    open();
    EXPECT_EQ(
        *authority->snapshot()->directory->find(applying),
        appliedRoute
    );
    EXPECT_EQ(*authority->snapshot()->directory->find(due), dueRoute);
}

class SameRoomTickBatchTest : public LobbyAuthorityTest
{
protected:
    std::shared_ptr<AutoAckCapture>
        capture = std::make_shared<AutoAckCapture>();

    RoomIdentity start(bool managed)
    {
        config.onAutoAck = [observer = capture](const auto& value)
        { observer->observe(value); };
        open();
        const auto id = managed ? match() : manual();
        close();
        config.autoTicks = true;
        milliseconds = 777;
        open();
        capture->owner = authority.get();
        if (!until(
                [&]
                {
                    const auto stats = authority->stats();
                    return stats.autoAdmitted == 1 &&
                           !stats.writeInFlight &&
                           authority->snapshot()
                                   ->directory->find(id)
                                   ->admittedTick == 1;
                }
            ))
            throw std::runtime_error("first real cutoff missing");
        return id;
    }

    Pending blockedRound(
        std::vector<RoomDirectoryCommand> changes,
        const std::shared_ptr<int>& nextWal
    )
    {
        Pending pending{
            std::make_shared<std::optional<Result>>(),
            {}};
        holdWal();
        auto accepted = authority->submit(
            [changes = std::move(changes)](auto& work, auto complete)
            {
                work.roomChanges.insert(
                    work.roomChanges.end(),
                    changes.begin(),
                    changes.end()
                );
                complete(pong());
            },
            Authority::Clock::now() + 3s,
            [this,
             result = pending.result,
             next = std::weak_ptr<int>(nextWal)](Result value)
            {
                if (value && !next.expired())
                    holdWal();
                result->emplace(std::move(value));
            },
            true
        );
        if (!accepted)
            throw std::runtime_error("round barrier rejected");
        pending.cancel = std::move(*accepted);
        authority->requestTick();
        if (!until([] { return syncHeld.load(); }) ||
            !until([&] { return authority->stats().autoDue >= 2; }))
            throw std::runtime_error("original successor due missing"
            );
        return pending;
    }

    Pending
    queuedApply(const RoomApply& apply, bool stopAfterAck = false)
    {
        Pending pending{
            std::make_shared<std::optional<Result>>(),
            {}};
        auto accepted = authority->submitRooms(
            {1, config.journal.maxRecordBytes},
            [apply](const auto&, auto, auto) {
                return Authority::RoomDelta{{apply}, pong()};
            },
            Authority::Clock::now() + 3s,
            [this, result = pending.result, stopAfterAck](Result value
            )
            {
                if (stopAfterAck)
                    authority->stop();
                result->emplace(std::move(value));
            }
        );
        if (!accepted)
            throw std::runtime_error("typed Apply rejected");
        pending.cancel = std::move(*accepted);
        return pending;
    }
    enum class OlderIngress
    {
        Disjoint,
        SameRoom,
        StaleClaimingDisjoint
    };

    void checkSuccessorWithOlderIngress(
        OlderIngress older,
        bool pendingReady
    )
    {
        const bool sameRoom = older != OlderIngress::Disjoint;
        open();
        const auto id = match();
        if (!pendingReady)
        {
            ready(id);
            const auto image = authority->snapshot()->roomImages.at(
                id
            );
            ASSERT_TRUE(image->managed);
            ASSERT_EQ(
                image->managed->phase,
                service::room::RuntimePhase::Playing
            );
        }
        const auto previousTick = authority->snapshot()
                                      ->directory->find(id)
                                      ->admittedTick;
        const auto other = manual(55);
        login(9, other.room);
        call(
            [other](auto& work, auto complete)
            {
                auto* rooms = work.meta.mutable_pending_rooms();
                for (int i = 0; i < rooms->size(); ++i)
                    if (rooms->Get(i).room_id() == other.room)
                    {
                        rooms->DeleteSubrange(i, 1);
                        break;
                    }
                complete(pong());
            }
        );
        close();
        config.autoTicks = true;
        milliseconds = 777;
        open();
        ASSERT_TRUE(until(
            [&]
            {
                const auto snapshot = authority->snapshot();
                return snapshot->directory->find(id)->admittedTick ==
                           previousTick + 1 &&
                       snapshot->directory->find(other)
                               ->admittedTick == 1 &&
                       !authority->stats().writeInFlight;
            }
        ));

        const auto firstApply = prepareAcceptedCutoff(id);
        const auto appliedTick = firstApply.image.logicalTick;
        std::vector<RoomDirectoryCommand> barrier;
        if (pendingReady)
        {
            auto readyCommand = workerCommand(
                id,
                service::room::RuntimeCommandKind::Ready,
                7
            );
            readyCommand.ready = true;
            const auto encoded =
                service::room::wire::encodeCommand(readyCommand);
            ASSERT_TRUE(encoded);
            const auto epoch = authority->snapshot()
                                   ->directory->find(id)
                                   ->ownerEpoch;
            barrier.push_back(RoomAccept{
                id,
                epoch,
                {"late-ready/7", RoomIngressKind::Ready, 0, *encoded}});
        }
        else
            barrier.push_back(RoomPruneReceipts{id});
        auto before = blockedRound(std::move(barrier), {});

        const auto due = authority->stats().autoDue;
        const auto source = authority->snapshot();
        const auto player = sameRoom ? 8u : 9u;
        Authority::RoomIngress ingress;
        ingress.kind = sameRoom && pendingReady
                           ? Authority::RoomIngress::Kind::Ready
                           : Authority::RoomIngress::Kind::Input;
        ingress.actorIncarnation = older == OlderIngress::SameRoom
                                       ? id.incarnation
                                       : other.incarnation;
        ingress.player = player;
        ingress.transportLease = 30s;
        ingress.ready = true;
        ingress.sequence = 1;
        ingress.dx = 1;
        for (const auto& row : source->meta.transports())
            if (row.player_id() == player)
            {
                ingress.gatewayInstance = row.gateway_instance();
                ingress.externalConnection = row.connection_id();
                ingress.sessionEpoch = row.epoch();
            }
        for (const auto& row : source->core.registry.entries)
            if (row.snapshot.playerId.value() == player)
                ingress.membershipEpoch = row.snapshot.roomEpoch;

        using IngressResult = std::
            expected<Authority::IngressCommit, Authority::Error>;
        auto
            accepted = std::make_shared<std::optional<IngressResult>>(
            );
        ASSERT_TRUE(authority->submitIngress(
            std::move(ingress),
            Authority::Clock::now() + 3s,
            [accepted](auto result)
            { accepted->emplace(std::move(result)); }
        ));
        auto apply = queuedApply(firstApply);
        ASSERT_TRUE(
            until([&] { return authority->stats().autoDue > due; })
        );
        ASSERT_FALSE(accepted->has_value());
        unblockSync();

        const auto beforeCommit = await(before);
        ASSERT_TRUE(beforeCommit);
        const auto committed = await(apply);
        ASSERT_TRUE(committed);
        const auto* route = committed->committed->directory->find(id);
        ASSERT_TRUE(route);
        EXPECT_EQ(route->image, firstApply.image);
        EXPECT_EQ(
            route->admittedTick,
            sameRoom ? appliedTick : appliedTick + 1
        );
        const auto expectedInboxSize =
            static_cast<std::size_t>(pendingReady) +
            static_cast<std::size_t>(!sameRoom);
        ASSERT_EQ(
            route->inbox.size(),
            expectedInboxSize
        );
        if (pendingReady)
            EXPECT_EQ(
                route->inbox.front().operation.kind,
                RoomIngressKind::Ready
            );
        if (!sameRoom)
        {
            EXPECT_EQ(
                route->inbox.back().operation.kind,
                RoomIngressKind::Tick
            );
            EXPECT_EQ(
                route->inbox.back().operation.tick,
                appliedTick + 1
            );
        }

        ASSERT_TRUE(until([&] { return accepted->has_value(); }));
        ASSERT_TRUE(**accepted);
        const auto& ingressCommit = accepted->value().value();
        ASSERT_TRUE(ingressCommit.receipt);
        const auto received = *ingressCommit.receipt;
        EXPECT_EQ(received.room, (sameRoom ? id : other));
        EXPECT_GT(
            ingressCommit.commit.committed->revision,
            committed->committed->revision
        );
        if (sameRoom)
        {
            const auto* next = ingressCommit.commit.committed
                                   ->directory->find(id);
            const auto tick = std::find_if(
                next->inbox.begin(),
                next->inbox.end(),
                [](const auto& input) {
                    return input.operation.kind ==
                           RoomIngressKind::Tick;
                }
            );
            ASSERT_NE(tick, next->inbox.end());
            EXPECT_EQ(tick->operation.tick, appliedTick + 1);
            EXPECT_LT(received.sequence, tick->sequence);
        }
    }
};

TEST_F(
    SameRoomTickBatchTest,
    OlderDisjointIngressAllowsReadySuccessorToShareWal
)
{
    checkSuccessorWithOlderIngress(OlderIngress::Disjoint, true);
}
TEST_F(
    SameRoomTickBatchTest, OlderSameRoomIngressKeepsItsCanonicalOrder
)
{
    checkSuccessorWithOlderIngress(OlderIngress::SameRoom, true);
}

TEST_F(
    SameRoomTickBatchTest,
    OlderDisjointIngressAllowsPlayingSuccessorToShareWal
)
{
    checkSuccessorWithOlderIngress(OlderIngress::Disjoint, false);
}

TEST_F(
    SameRoomTickBatchTest,
    StaleClaimCannotMovePlayingSuccessorAheadOfActualRoomIngress
)
{
    checkSuccessorWithOlderIngress(
        OlderIngress::StaleClaimingDisjoint,
        false
    );
}

TEST_F(
    SameRoomTickBatchTest,
    LateReadyTailAndDueSuccessorShareWalButAcknowledgeIndependently
)
{
    const auto id = start(true);
    const auto firstApply = prepareAcceptedCutoff(id);
    auto a = workerCommand(
        id,
        service::room::RuntimeCommandKind::Ready,
        7
    );
    auto b = workerCommand(
        id,
        service::room::RuntimeCommandKind::Ready,
        8
    );
    a.ready = b.ready = true;
    const auto firstReady = service::room::wire::encodeCommand(a);
    const auto secondReady = service::room::wire::encodeCommand(b);
    ASSERT_TRUE(firstReady);
    ASSERT_TRUE(secondReady);
    const auto epoch = authority->snapshot()
                           ->directory->find(id)
                           ->ownerEpoch;
    const auto nextWal = std::make_shared<int>(0);
    auto barrier = blockedRound(
        {RoomAccept{
             id,
             epoch,
             {"late-ready/7",
              RoomIngressKind::Ready,
              0,
              *firstReady}},
         RoomAccept{
             id,
             epoch,
             {"late-ready/8",
              RoomIngressKind::Ready,
              0,
              *secondReady}}},
        nextWal
    );
    // The cutoff clock is the once-frozen domain clock, independently
    // of the original real-steady schedule and its accumulated debt.
    milliseconds = 888;
    wall += 17;
    auto pending = queuedApply(firstApply);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), prior->committed);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(capture->count, 0u);
    EXPECT_EQ(authority->stats().autoApplied, 0u);
    EXPECT_EQ(authority->stats().autoAdmitted, 1u);
    unblockSync();
    const auto combined = await(pending);
    ASSERT_TRUE(combined);
    ASSERT_EQ(
        combined->committed->revision,
        prior->committed->revision + 1
    );
    const auto* route = combined->committed->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->image, firstApply.image);
    EXPECT_EQ(route->admittedTick, 2u);
    ASSERT_EQ(route->inbox.size(), 3u);
    EXPECT_EQ(route->inbox[0].operation.id, "late-ready/7");
    EXPECT_EQ(route->inbox[1].operation.id, "late-ready/8");
    EXPECT_EQ(route->inbox[2].operation.id, "tick/2");
    EXPECT_EQ(route->inbox[2].sequence, route->nextSequence - 1);
    const auto cutoff = service::room::wire::decodeCutoff(
        route->inbox[2].operation.payload
    );
    ASSERT_TRUE(cutoff);
    EXPECT_EQ(cutoff->nowNanos, 888'000'000);
    EXPECT_EQ(
        cutoff->wallMillis,
        static_cast<std::uint64_t>(wall.load()) * 1000
    );
    EXPECT_TRUE(route->receipts.at("tick/1").applied);
    EXPECT_FALSE(route->receipts.at("tick/2").applied);
    ASSERT_EQ(capture->count, 1u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[0].ordinal, 1u);
    EXPECT_EQ(
        capture->observations[0].due,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(capture->revisions[0], combined->committed->revision);
    EXPECT_EQ(capture->logical[0], 1u);
    EXPECT_EQ(authority->stats().autoAdmitted, 2u);
    EXPECT_EQ(authority->stats().autoApplied, 1u);

    // Execute the actual successor cutoff, including both late Ready
    // commands; only this second successful WAL may acknowledge it.
    ASSERT_TRUE(until([&]
                      { return !authority->stats().writeInFlight; }));
    const auto beforeSecond = authority->snapshot();
    const auto secondApply = prepareAcceptedCutoff(id);
    holdWal();
    Pending second{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submit(
        [secondApply](auto& work, auto complete)
        {
            work.roomChanges.push_back(secondApply);
            complete(pong());
        },
        Authority::Clock::now() + 3s,
        [this, result = second.result](Result value)
        {
            authority->stop();
            result->emplace(std::move(value));
        }
    );
    ASSERT_TRUE(admitted);
    second.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(capture->count, 1u);
    EXPECT_EQ(authority->snapshot(), beforeSecond);
    EXPECT_FALSE(second.result->has_value());
    unblockSync();
    const auto final = await(second);
    ASSERT_TRUE(final);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    ASSERT_EQ(capture->count, 2u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[1].ordinal, 2u);
    EXPECT_EQ(
        capture->observations[1].firstDue,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(
        capture->observations[1].due,
        capture->observations[0].due + 50ms
    );
    EXPECT_GE(
        capture->observations[1].acknowledged,
        capture->observations[0].acknowledged
    );
    EXPECT_EQ(capture->revisions[1], final->committed->revision);
    EXPECT_EQ(capture->logical[1], 2u);
    const auto expected = *final->committed->directory->find(id);
    EXPECT_EQ(expected.image, secondApply.image);
    EXPECT_TRUE(expected.inbox.empty());
    EXPECT_EQ(expected.admittedTick, 2u);
    EXPECT_TRUE(expected.receipts.at("late-ready/7").applied);
    EXPECT_TRUE(expected.receipts.at("late-ready/8").applied);
    EXPECT_TRUE(expected.receipts.at("tick/2").applied);
    EXPECT_EQ(authority->stats().autoApplied, 2u);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 0u);
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(*authority->snapshot()->directory->find(id), expected);
    EXPECT_EQ(capture->count, 2u);
}

TEST_F(
    SameRoomTickBatchTest,
    EmptyQueueMaintenanceSharesApplyAndDueSuccessorWithoutRetiming
)
{
    const auto id = start(true);
    const auto firstApply = prepareAcceptedCutoff(id);
    const auto nextWal = std::make_shared<int>(0);
    auto barrier = blockedRound({RoomPruneReceipts{id}}, nextWal);
    milliseconds = 888;
    const auto maintainedAt = Authority::Clock::time_point{} + 888ms;
    auto pending = queuedApply(firstApply);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    ASSERT_EQ(prior->committed->core.queue.metrics.queued, 0u);
    EXPECT_EQ(prior->committed->core.queue.entries.size(), 2u);
    ASSERT_TRUE(prior->committed->core.queue.lastNow);
    EXPECT_LT(*prior->committed->core.queue.lastNow, maintainedAt);
    EXPECT_EQ(authority->snapshot(), prior->committed);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(capture->count, 0u);

    // The real FSM supplies the expected clock, search and metrics.
    bool allocatedId = false, eligibilityUsed = false;
    auto oracleConfig = config.queue;
    oracleConfig.ticketIdSource =
        [&allocatedId]() -> std::optional<std::uint64_t>
    {
        allocatedId = true;
        return {};
    };
    auto oracle = service::match::MatchQueue::restore(
        prior->committed->core.queue,
        std::move(oracleConfig),
        [&eligibilityUsed](auto, auto)
        {
            eligibilityUsed = true;
            return service::match::Availability::Paused;
        }
    );
    ASSERT_TRUE(oracle);
    EXPECT_TRUE((*oracle)->advance(maintainedAt).empty());
    EXPECT_FALSE(allocatedId);
    EXPECT_FALSE(eligibilityUsed);
    const auto expectedQueue = (*oracle)->checkpoint();
    EXPECT_EQ(expectedQueue.lastNow, maintainedAt);

    unblockSync();
    const auto combined = await(pending);
    ASSERT_TRUE(combined);
    EXPECT_EQ(
        combined->committed->revision,
        prior->committed->revision + 1
    );
    EXPECT_EQ(combined->committed->core.queue, expectedQueue);
    EXPECT_LT(*prior->committed->core.queue.lastNow, maintainedAt);
    const auto* route = combined->committed->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->image, firstApply.image);
    EXPECT_EQ(route->admittedTick, 2u);
    ASSERT_EQ(route->inbox.size(), 1u);
    EXPECT_EQ(route->inbox.front().operation.id, "tick/2");
    const auto cutoff = service::room::wire::decodeCutoff(
        route->inbox.front().operation.payload
    );
    ASSERT_TRUE(cutoff);
    EXPECT_EQ(cutoff->nowNanos, 888'000'000);
    EXPECT_EQ(
        cutoff->wallMillis,
        static_cast<std::uint64_t>(wall.load()) * 1000
    );
    EXPECT_TRUE(route->receipts.at("tick/1").applied);
    EXPECT_FALSE(route->receipts.at("tick/2").applied);
    ASSERT_EQ(capture->count, 1u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[0].ordinal, 1u);
    EXPECT_EQ(
        capture->observations[0].due,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(capture->revisions[0], combined->committed->revision);
    EXPECT_EQ(authority->stats().autoAdmitted, 2u);
    EXPECT_EQ(authority->stats().autoApplied, 1u);

    ASSERT_TRUE(until([&]
                      { return !authority->stats().writeInFlight; }));
    const auto beforeSecond = authority->snapshot();
    const auto secondApply = prepareAcceptedCutoff(id);
    holdWal();
    Pending second{std::make_shared<std::optional<Result>>(), {}};
    auto accepted = authority->submit(
        [secondApply](auto& work, auto complete)
        {
            work.roomChanges.push_back(secondApply);
            complete(pong());
        },
        Authority::Clock::now() + 3s,
        [this, result = second.result](Result value)
        {
            authority->stop();
            result->emplace(std::move(value));
        }
    );
    ASSERT_TRUE(accepted);
    second.cancel = std::move(*accepted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), beforeSecond);
    EXPECT_FALSE(second.result->has_value());
    EXPECT_EQ(capture->count, 1u);
    unblockSync();
    const auto final = await(second);
    ASSERT_TRUE(final);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    ASSERT_EQ(capture->count, 2u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[1].ordinal, 2u);
    EXPECT_EQ(
        capture->observations[1].firstDue,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(
        capture->observations[1].due,
        capture->observations[0].due + 50ms
    );
    EXPECT_EQ(capture->revisions[1], final->committed->revision);
    EXPECT_EQ(authority->stats().autoApplied, 2u);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 0u);
    const auto expectedRoute = *final->committed->directory->find(id);
    EXPECT_TRUE(expectedRoute.inbox.empty());
    EXPECT_TRUE(expectedRoute.receipts.at("tick/2").applied);
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(
        *authority->snapshot()->directory->find(id),
        expectedRoute
    );
    EXPECT_EQ(authority->snapshot()->core.queue, expectedQueue);
    EXPECT_EQ(capture->count, 2u);
}

TEST_F(
    SameRoomTickBatchTest,
    ExpiredCancelledTicketMaintenanceJoinsReadySuccessorDurably
)
{
    config.queue.retention = 100ms;
    const auto id = start(true);
    const auto unrelated = login(9);
    std::optional<service::match::TicketSnapshot> cancelled;
    call(
        [unrelated, &cancelled](auto& work, auto complete)
        {
            const auto joined = work.queue->join(
                PlayerId{9},
                arena::domain::SessionId{unrelated.session_id()},
                29,
                1500,
                work.now
            );
            if (!joined)
                throw std::runtime_error("unrelated join rejected");
            const auto result = work.queue->cancel(
                joined->playerId,
                joined->sessionId,
                joined->ticketId,
                work.now
            );
            if (!result)
                throw std::runtime_error("unrelated cancel rejected");
            cancelled = *result;
            complete(pong());
        }
    );
    ASSERT_TRUE(cancelled);
    EXPECT_EQ(
        cancelled->state,
        service::match::TicketState::Cancelled
    );
    const auto seeded = authority->snapshot();
    ASSERT_EQ(seeded->core.queue.metrics.queued, 0u);
    ASSERT_EQ(seeded->core.queue.entries.size(), 1u);
    ASSERT_EQ(
        seeded->core.queue.entries.front().ticketId,
        cancelled->ticketId
    );
    ASSERT_TRUE(seeded->core.queue.entries.front().reclaimFrom);
    EXPECT_EQ(
        *seeded->core.queue.entries.front().reclaimFrom +
            config.queue.retention,
        Authority::Clock::time_point{} + 877ms
    );
    const auto firstApply = prepareAcceptedCutoff(id);
    auto ready = workerCommand(
        id,
        service::room::RuntimeCommandKind::Ready,
        7
    );
    ready.ready = true;
    const auto encoded = service::room::wire::encodeCommand(ready);
    ASSERT_TRUE(encoded);
    const auto epoch = seeded->directory->find(id)->ownerEpoch;
    const auto nextWal = std::make_shared<int>(0);
    auto barrier = blockedRound(
        {RoomAccept{
            id,
            epoch,
            {"late-ready/7", RoomIngressKind::Ready, 0, *encoded}}},
        nextWal
    );

    // The accepted Ready precedes the retention deadline. Only the
    // later typed Apply must perform genuine queue maintenance.
    milliseconds = 888;
    const auto maintainedAt = Authority::Clock::time_point{} + 888ms;
    auto pending = queuedApply(firstApply);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    ASSERT_EQ(prior->committed->core.queue.entries.size(), 1u);
    EXPECT_EQ(prior->committed->core.queue.metrics.queued, 0u);
    ASSERT_TRUE(prior->committed->core.queue.lastNow);
    EXPECT_LT(*prior->committed->core.queue.lastNow, maintainedAt);
    EXPECT_LE(
        *prior->committed->core.queue.entries.front().reclaimFrom +
            config.queue.retention,
        maintainedAt
    );
    ASSERT_EQ(
        prior->committed->directory->find(id)->inbox.size(),
        2u
    );
    EXPECT_EQ(
        prior->committed->directory->find(id)
            ->inbox.back()
            .operation.id,
        "late-ready/7"
    );
    EXPECT_EQ(authority->snapshot(), prior->committed);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(capture->count, 0u);
    EXPECT_EQ(authority->stats().autoApplied, 0u);
    EXPECT_EQ(authority->stats().autoAdmitted, 1u);

    // Compare with the real queue FSM, rather than reproducing its
    // ticket deletion, clock, search or accounting implementation.
    bool allocatedId = false, eligibilityUsed = false;
    auto oracleConfig = config.queue;
    oracleConfig.ticketIdSource =
        [&allocatedId]() -> std::optional<std::uint64_t>
    {
        allocatedId = true;
        return {};
    };
    auto oracle = service::match::MatchQueue::restore(
        prior->committed->core.queue,
        std::move(oracleConfig),
        [&eligibilityUsed](auto, auto)
        {
            eligibilityUsed = true;
            return service::match::Availability::Paused;
        }
    );
    ASSERT_TRUE(oracle);
    EXPECT_TRUE((*oracle)->advance(maintainedAt).empty());
    EXPECT_FALSE(allocatedId);
    EXPECT_FALSE(eligibilityUsed);
    const auto expectedQueue = (*oracle)->checkpoint();
    EXPECT_TRUE(expectedQueue.entries.empty());
    EXPECT_EQ(expectedQueue.lastNow, maintainedAt);
    EXPECT_EQ(expectedQueue.metrics.retained, 0u);
    EXPECT_EQ(expectedQueue.metrics.cancelled, 1u);

    unblockSync();
    const auto combined = await(pending);
    ASSERT_TRUE(combined);
    EXPECT_EQ(
        combined->committed->revision,
        prior->committed->revision + 1
    );
    EXPECT_EQ(combined->committed->core.queue, expectedQueue);
    EXPECT_EQ(prior->committed->core.queue.entries.size(), 1u);
    const auto* route = combined->committed->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->image, firstApply.image);
    EXPECT_EQ(route->admittedTick, 2u);
    ASSERT_EQ(route->inbox.size(), 2u);
    EXPECT_EQ(route->inbox[0].operation.id, "late-ready/7");
    EXPECT_EQ(route->inbox[1].operation.id, "tick/2");
    EXPECT_LT(route->inbox[0].sequence, route->inbox[1].sequence);
    const auto cutoff = service::room::wire::decodeCutoff(
        route->inbox[1].operation.payload
    );
    ASSERT_TRUE(cutoff);
    EXPECT_EQ(cutoff->nowNanos, 888'000'000);
    EXPECT_EQ(
        cutoff->wallMillis,
        static_cast<std::uint64_t>(wall.load()) * 1000
    );
    EXPECT_TRUE(route->receipts.at("tick/1").applied);
    EXPECT_FALSE(route->receipts.at("tick/2").applied);
    ASSERT_EQ(capture->count, 1u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[0].ordinal, 1u);
    EXPECT_EQ(
        capture->observations[0].due,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(capture->revisions[0], combined->committed->revision);
    EXPECT_EQ(capture->logical[0], 1u);

    ASSERT_TRUE(until([&]
                      { return !authority->stats().writeInFlight; }));
    const auto beforeSecond = authority->snapshot();
    const auto secondApply = prepareAcceptedCutoff(id);
    holdWal();
    Pending second{std::make_shared<std::optional<Result>>(), {}};
    auto accepted = authority->submit(
        [secondApply](auto& work, auto complete)
        {
            work.roomChanges.push_back(secondApply);
            complete(pong());
        },
        Authority::Clock::now() + 3s,
        [this, result = second.result](Result value)
        {
            authority->stop();
            result->emplace(std::move(value));
        }
    );
    ASSERT_TRUE(accepted);
    second.cancel = std::move(*accepted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), beforeSecond);
    EXPECT_FALSE(second.result->has_value());
    EXPECT_EQ(capture->count, 1u);
    unblockSync();
    const auto final = await(second);
    ASSERT_TRUE(final);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    ASSERT_EQ(capture->count, 2u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[1].ordinal, 2u);
    EXPECT_EQ(
        capture->observations[1].firstDue,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(
        capture->observations[1].due,
        capture->observations[0].due + 50ms
    );
    EXPECT_EQ(capture->revisions[1], final->committed->revision);
    const auto expectedRoute = *final->committed->directory->find(id);
    EXPECT_TRUE(expectedRoute.receipts.at("late-ready/7").applied);
    EXPECT_TRUE(expectedRoute.receipts.at("tick/2").applied);
    EXPECT_EQ(expectedRoute.admittedTick, 2u);
    EXPECT_TRUE(expectedRoute.inbox.empty());
    EXPECT_EQ(authority->stats().autoApplied, 2u);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 0u);
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(
        *authority->snapshot()->directory->find(id),
        expectedRoute
    );
    EXPECT_EQ(authority->snapshot()->core.queue, expectedQueue);
    EXPECT_EQ(capture->count, 2u);
}

TEST_F(
    SameRoomTickBatchTest,
    FullCommandFrameDiscardsOptionalMaintenanceWithoutDelayingApply
)
{
    config.directoryLimits.maxCommands = 1;
    const auto id = start(true);
    const auto apply = prepareAcceptedCutoff(id);
    const auto nextWal = std::make_shared<int>(0);
    auto barrier = blockedRound({RoomPruneReceipts{id}}, nextWal);
    milliseconds = 888;
    auto pending = queuedApply(apply, true);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    ASSERT_EQ(prior->committed->core.queue.metrics.queued, 0u);
    ASSERT_TRUE(prior->committed->core.queue.lastNow);
    EXPECT_LT(
        *prior->committed->core.queue.lastNow,
        Authority::Clock::time_point{} + 888ms
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), prior->committed);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(capture->count, 0u);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(
        committed->committed->revision,
        prior->committed->revision + 1
    );
    EXPECT_EQ(&committed->committed->core, &prior->committed->core);
    EXPECT_EQ(
        committed->committed->core.queue,
        prior->committed->core.queue
    );
    const auto expected = *committed->committed->directory->find(id);
    EXPECT_EQ(expected.image, apply.image);
    EXPECT_EQ(expected.admittedTick, 1u);
    EXPECT_TRUE(expected.inbox.empty());
    EXPECT_EQ(authority->stats().autoAdmitted, 1u);
    EXPECT_EQ(authority->stats().autoApplied, 1u);
    ASSERT_EQ(capture->count, 1u);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->observations[0].ordinal, 1u);
    EXPECT_EQ(
        capture->observations[0].due,
        capture->observations[0].firstDue
    );
    EXPECT_EQ(capture->revisions[0], committed->committed->revision);
    close();
    config.autoTicks = false;
    open();
    EXPECT_EQ(*authority->snapshot()->directory->find(id), expected);
    EXPECT_EQ(
        authority->snapshot()->core.queue,
        prior->committed->core.queue
    );
    EXPECT_EQ(capture->count, 1u);
}

TEST_F(
    SameRoomTickBatchTest,
    FullCommandFrameCommitsApplyWithoutAdmittingAnotherTick
)
{
    config.directoryLimits.maxCommands = 1;
    const auto id = start(true);
    const auto apply = prepareAcceptedCutoff(id);
    const auto before = authority->snapshot();
    ASSERT_TRUE(before->roomImages.at(id)->managed);
    ASSERT_EQ(before->directory->find(id)->admittedTick, 1u);
    ASSERT_EQ(
        apply.image.logicalTick,
        before->directory->find(id)->image.logicalTick + 1
    );
    const auto nextWal = std::make_shared<int>(0);
    auto barrier = blockedRound({RoomPruneReceipts{id}}, nextWal);
    auto pending = queuedApply(apply, true);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(capture->count, 0u);
    unblockSync();
    const auto ack = await(pending);
    ASSERT_TRUE(ack);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(
        ack->committed->revision,
        prior->committed->revision + 1
    );
    const auto* route = ack->committed->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->image, apply.image);
    EXPECT_EQ(route->admittedTick, 1u);
    EXPECT_TRUE(route->inbox.empty());
    EXPECT_EQ(authority->stats().autoAdmitted, 1u);
    EXPECT_EQ(authority->stats().autoApplied, 1u);
    ASSERT_EQ(capture->count, 1u);
    EXPECT_EQ(capture->observations[0].ordinal, 1u);
    EXPECT_EQ(
        capture->observations[0].due,
        capture->observations[0].firstDue
    );
}

TEST_F(
    SameRoomTickBatchTest,
    CancelledPreparedApplyDoesNotConsumeTheDueSuccessor
)
{
    const auto id = start(true);
    const auto apply = prepareAcceptedCutoff(id);
    const auto before = authority->snapshot();
    ASSERT_TRUE(before->roomImages.at(id)->managed);
    ASSERT_EQ(before->directory->find(id)->admittedTick, 1u);
    ASSERT_EQ(
        apply.image.logicalTick,
        before->directory->find(id)->image.logicalTick + 1
    );
    const std::shared_ptr<int> nextWal;
    auto barrier = blockedRound({RoomPruneReceipts{id}}, nextWal);
    Pending cancelled{std::make_shared<std::optional<Result>>(), {}};
    auto accepted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [apply, &cancelled](const auto&, auto, auto)
        {
            cancelled.cancel();
            return Authority::RoomDelta{{apply}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = cancelled.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(accepted);
    cancelled.cancel = std::move(*accepted);
    unblockSync();
    const auto prior = await(barrier);
    ASSERT_TRUE(prior);
    const auto aborted = await(cancelled);
    ASSERT_FALSE(aborted);
    EXPECT_EQ(aborted.error(), Authority::Error::Cancelled);
    EXPECT_EQ(
        *authority->snapshot()->directory->find(id),
        *prior->committed->directory->find(id)
    );
    EXPECT_EQ(capture->count, 0u);
    EXPECT_EQ(authority->stats().autoAdmitted, 1u);
    EXPECT_EQ(authority->stats().autoApplied, 0u);
}

TEST_F(
    LobbyAuthorityTest,
    CutoffSamplesCurrentAuthorizationAfterMembershipChanges
)
{
    open();
    login(7, 55);
    const auto id = manual();
    auto command = workerCommand(
        id,
        service::room::RuntimeCommandKind::Snapshot,
        7
    );
    const auto encoded = service::room::wire::encodeCommand(command);
    ASSERT_TRUE(encoded);
    const auto current = binding(7);
    call(
        [id, current, bytes = *encoded](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomAccept{
                id,
                1,
                {"query", RoomIngressKind::Input, 0, bytes}});
            if (!work.online->leaveRoom(current))
                throw std::runtime_error("leave failed");
            capture(pong());
        },
        true
    );
    const auto snapshot = authority->snapshot();
    const auto* route = snapshot->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 2u);
    EXPECT_EQ(
        route->inbox.back().operation.kind,
        RoomIngressKind::Tick
    );
    auto cutoff = service::room::wire::decodeCutoff(
        route->inbox.back().operation.payload
    );
    ASSERT_TRUE(cutoff);
    EXPECT_TRUE(cutoff->roster.empty());
    ASSERT_EQ(cutoff->currentAuthorizations.size(), 1u);
    EXPECT_EQ(
        cutoff->currentAuthorizations[0].member.playerId,
        PlayerId{7}
    );
    EXPECT_EQ(
        cutoff->currentAuthorizations[0].connectionHandle,
        current.connectionId
    );
    cutoff->commands.push_back(command);
    const auto proposal = service::room::RoomRuntime::step(
        *snapshot->roomImages.at(id),
        *cutoff
    );
    ASSERT_TRUE(proposal);
    ASSERT_EQ(proposal->results.size(), 1u);
    EXPECT_EQ(
        proposal->results[0].error,
        service::room::RuntimeError::BusinessFailure
    );
    EXPECT_EQ(snapshot->roomImages.at(id)->logicalCutoff, 0u);
}

TEST_F(
    LobbyAuthorityTest,
    LegacyV1IsAdoptedAsExactValuesWithoutLobbyKernelExecution
)
{
    open();
    login(7, 55);
    const auto saved = authority->snapshot();
    const auto current = binding(7);
    auto online = OnlineRegistry::restore(
        saved->core.registry,
        config.registry,
        [this] { return wall.load(); },
        [](SessionBinding) { return [] {}; }
    );
    ASSERT_TRUE(online);
    auto oldConfig = config.rooms;
    oldConfig.externalTicks = oldConfig.externalSettlement = true;
    oldConfig.incarnationSource = [] { return 1u; };
    oldConfig.now = [this]
    {
        return Authority::Clock::time_point{} +
               std::chrono::milliseconds(milliseconds.load());
    };
    oldConfig.wallNow = [this]
    {
        return std::chrono::system_clock::time_point{
            std::chrono::seconds(wall.load())};
    };
    RoomService legacy(*online, oldConfig);
    legacy.start({});
    ASSERT_TRUE(legacy.snapshot(
        current,
        saved->core.registry.entries.front().snapshot.sessionId,
        RoomId{55},
        [](auto) {}
    ));
    ASSERT_TRUE(legacy.advance());
    const auto checkpoint = legacy.checkpoint();
    const auto history = legacy.replayLog(RoomId{55});
    ASSERT_TRUE(checkpoint);
    ASSERT_TRUE(history);
    const auto imported = splitLegacyRooms(*checkpoint);
    ASSERT_TRUE(imported);
    ASSERT_EQ(imported->images.size(), 1u);
    // Only this fixture executes the old kernel. The online owner
    // sees the v1 bytes below.
    legacy.stop();
    online->reset();
    auto core = saved->core;
    core.rooms = *checkpoint;
    core.distributedRooms = false;
    auto coreBytes = encodeCoreCheckpoint(core);
    ASSERT_TRUE(coreBytes);
    arena::lobby_state::CoreCheckpoint v1;
    ASSERT_TRUE(v1.ParseFromString(*coreBytes));
    v1.set_version(1);
    v1.clear_distributed_rooms();
    auto meta = saved->meta;
    meta.set_incarnation_high_water(1);
    auto replay = encodeReplayLog(*history);
    ASSERT_TRUE(replay);
    close();
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        std::optional<AtomicJournal::Result> result;
        ASSERT_TRUE(journal.commit(
            journal.snapshot()->revision,
            {{"authority/core", v1.SerializeAsString()},
             {"authority/meta", meta.SerializeAsString()},
             {"replay/55/1/1", *replay}},
            [&](auto value) { result = value; }
        ));
        ASSERT_TRUE(until([&] { return result.has_value(); }));
        ASSERT_TRUE(*result);
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
    }
    open();
    ASSERT_EQ(authority->snapshot()->core.rooms.actors.size(), 1u);
    EXPECT_TRUE(authority->snapshot()->roomImages.empty());
    const auto staged = imported->images.front();
    ASSERT_TRUE(service::room::RoomRuntime::validate(staged));
    const RoomIdentity id{55, 1};
    const auto value = workerImage(staged, 0);
    call(
        [id, value](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomCreate{id, "worker-a", value}
            );
            work.legacyRooms.actors.clear();
            work.legacyRooms.matches.clear();
            work.legacyRooms.roomCounters.clear();
            capture(pong());
        }
    );
    EXPECT_TRUE(authority->snapshot()->core.distributedRooms);
    EXPECT_TRUE(authority->snapshot()->core.rooms.actors.empty());
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->actor,
        staged.actor
    );
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->counters,
        staged.counters
    );
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->actor,
        staged.actor
    );
    auto input = workerCommand(
        id,
        service::room::RuntimeCommandKind::Input,
        7
    );
    input.sequence = 1;
    input.dx = 1;
    workerStep(id, {input});
    const auto
        final = authority->snapshot()->roomImages.at(id)->actor;
    close();
    AtomicJournal journal(context.get_executor(), config.journal);
    const auto archives = assembleReplayArchives(
        *journal.snapshot(),
        {},
        config.journal.maxKeys
    );
    ASSERT_TRUE(archives);
    ASSERT_EQ(archives->size(), 1u);
    EXPECT_EQ(archives->front().finalSnapshot, final);
    EXPECT_EQ(archives->front().log.ticks.size(), 2u);
    journal.stop();
    ASSERT_TRUE(until([&] { return journal.stats().closed; }));
}

TEST_F(
    LobbyAuthorityTest,
    LeaseAndReceiptExpiryAreExclusiveAndGraceIsNotResetByReopen
)
{
    open();
    const auto reply = login(7, 55);
    const auto current = binding(7);
    call(
        [reply](auto& candidate, auto capture)
        {
            candidate.meta.mutable_transports(0)
                ->set_lease_deadline_nanos(200000000);
            auto* receipt = candidate.meta.add_receipts();
            receipt->set_key("expiring-operation");
            receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST);
            receipt->set_request_fingerprint(std::string(32, 'f'));
            receipt->set_player_id(reply.player_id());
            receipt->set_session_id(reply.session_id());
            receipt->set_epoch(reply.session_epoch());
            receipt->set_expires_nanos(100000000);
            receipt->set_reply(pong().SerializeAsString());
            capture(pong());
        }
    );
    const auto tick = [&](std::int64_t time)
    {
        const auto revision = authority->snapshot()->revision;
        milliseconds = time;
        authority->requestTick();
        EXPECT_TRUE(until(
            [&] { return authority->snapshot()->revision > revision; }
        ));
    };
    tick(100);
    EXPECT_EQ(authority->snapshot()->meta.receipts_size(), 0);
    EXPECT_EQ(
        authority->snapshot()
            ->core.registry.entries.front()
            .snapshot.presence,
        Presence::Online
    );
    tick(200);
    ASSERT_EQ(
        authority->snapshot()->core.registry.entries.size(),
        1u
    );
    EXPECT_EQ(authority->snapshot()->meta.transports_size(), 0);
    const auto deadline = authority->snapshot()
                              ->core.registry.entries.front()
                              .snapshot.graceDeadline;
    EXPECT_EQ(deadline, Authority::Clock::time_point{} + 300ms);
    EXPECT_EQ(
        authority->snapshot()
            ->core.registry.entries.front()
            .binding.epoch,
        current.epoch
    );
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()
            ->core.registry.entries.front()
            .snapshot.graceDeadline,
        deadline
    );
    tick(300);
    EXPECT_TRUE(authority->snapshot()->core.registry.entries.empty());
    EXPECT_TRUE(authority->snapshot()->core.registry.rooms.empty());
}

TEST_F(
    LobbyAuthorityTest, BootMismatchFailsClosedAndPreservesTheJournal
)
{
    open();
    login(7, 55);
    close();
    const auto before = bytes(directory / "authority.wal");
    config.bootId = "different-linux-boot";
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until(
        [&]
        {
            return authority->stats().initialized &&
                   authority->stats().stopped;
        }
    ));
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());
    EXPECT_EQ(bytes(directory / "authority.wal"), before);
}

TEST_F(
    LobbyAuthorityTest,
    CorruptCommittedFrameCannotBecomeAFreshAuthority
)
{
    open();
    login(7);
    close();
    auto corrupted = bytes(directory / "authority.wal");
    ASSERT_FALSE(corrupted.empty());
    corrupted.back() ^= 0x5a;
    {
        std::ofstream file(
            directory / "authority.wal",
            std::ios::binary | std::ios::trunc
        );
        file.write(
            corrupted.data(),
            static_cast<std::streamsize>(corrupted.size())
        );
    }
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until(
        [&]
        {
            return authority->stats().initialized &&
                   authority->stats().stopped;
        }
    ));
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());
    EXPECT_EQ(bytes(directory / "authority.wal"), corrupted);
}

TEST_F(
    LobbyAuthorityTest,
    InvalidCandidatesAndDuplicateTransportsCannotPublish
)
{
    open();
    login(7);
    login(8);
    const auto old = authority->snapshot();
    auto noReply = submit(
        [](auto& candidate, auto)
        {
            candidate.meta.set_reserved_epoch(
                candidate.meta.reserved_epoch() + 1
            );
        }
    );
    auto missing = await(noReply);
    ASSERT_FALSE(missing);
    EXPECT_EQ(missing.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), old);
    auto duplicate = submit(
        [](auto& candidate, auto capture)
        {
            const auto copy = candidate.meta.transports(0);
            *candidate.meta.add_transports() = copy;
            capture(pong());
        }
    );
    auto invalid = await(duplicate);
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), old);
    auto reset = submit(
        [](auto& candidate, auto capture)
        {
            candidate.meta.set_reserved_epoch(
                candidate.meta.reserved_epoch() - 1
            );
            capture(pong());
        }
    );
    EXPECT_FALSE(await(reset));
    EXPECT_EQ(authority->snapshot(), old);
    auto orphan = submit(
        [](auto& candidate, auto capture)
        {
            const auto a = candidate.online->snapshot(PlayerId{7});
            const auto b = candidate.online->snapshot(PlayerId{8});
            if (!a || !b ||
                !candidate.online->allocateMatch(
                    77,
                    {{{a->playerId, a->sessionId, 1500},
                      {b->playerId, b->sessionId, 1500}}}
                ))
                throw std::runtime_error("allocation fixture failed");
            capture(pong());
        }
    );
    EXPECT_FALSE(await(orphan));
    EXPECT_EQ(authority->snapshot(), old);
}

TEST_F(
    LobbyAuthorityTest,
    CallbackDeliveryRetainsItsSlotAndExceptionsDoNotLeakAdmission
)
{
    config.maxPending = 1;
    open();
    auto complete = std::make_shared<bool>(false);
    auto admitted = authority->submit(
        [](auto&, auto capture) { capture(pong()); },
        Authority::Clock::now() + 1s,
        [this, complete](Result result)
        {
            EXPECT_TRUE(result);
            auto nested = authority->submit(
                [](auto&, auto capture) { capture(pong()); },
                Authority::Clock::now() + 1s,
                [](Result)
                { ADD_FAILURE() << "rejected callback ran"; }
            );
            EXPECT_FALSE(nested);
            EXPECT_EQ(nested.error(), Authority::Error::Capacity);
            *complete = true;
            throw std::runtime_error(
                "injected caller callback exception"
            );
        }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(until(
        [&] { return *complete && authority->stats().pending == 0; }
    ));
    EXPECT_EQ(authority->stats().callbackFailures, 1u);
    EXPECT_TRUE(call([](auto&, auto capture) { capture(pong()); }
    ).reply);
}

TEST_F(
    LobbyAuthorityTest, StopBeforeBootstrapNeverStartsAPhysicalWriter
)
{
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    authority->stop();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_FALSE(authority->snapshot());
    EXPECT_EQ(authority->stats().pending, 0u);
    EXPECT_FALSE(std::filesystem::exists(directory / "authority.wal")
    );
}
} // namespace

TEST_F(
    LobbyAuthorityTest,
    FrozenValidationRejectsForeignQueuePolicyWithoutPublishing
)
{
    open();
    const auto before = authority->snapshot();
    const auto original = bytes(directory / "authority.wal");
    auto invalid = submit(
        [this](auto& candidate, auto capture)
        {
            auto foreign = config.queue;
            foreign.expansionInterval += 1ms;
            foreign.ticketIdSource =
                []() -> std::optional<std::uint64_t> { return {}; };
            candidate
                .queue = std::make_unique<service::match::MatchQueue>(
                std::move(foreign),
                [](auto, auto)
                { return service::match::Availability::Gone; }
            );
            capture(pong());
        }
    );
    auto result = await(invalid);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(bytes(directory / "authority.wal"), original);
    EXPECT_TRUE(authority->stats().ready);
}

TEST_F(
    LobbyAuthorityTest,
    RealArchiveHeadReopensOnlyAfterStoreBackedStartupValidation
)
{
    auto history = archiveHistory();
    const auto before = history.committed;
    close();
    open();
    const auto recovered = authority->snapshot();
    ASSERT_TRUE(recovered);
    EXPECT_EQ(recovered->revision, before->revision);
    EXPECT_EQ(
        recovered->roomImages.at(history.id)->actor,
        before->roomImages.at(history.id)->actor
    );
    EXPECT_EQ(
        encodeCoreCheckpoint(recovered->core),
        encodeCoreCheckpoint(before->core)
    );
    EXPECT_EQ(
        recovered->meta.SerializeAsString(),
        before->meta.SerializeAsString()
    );
    EXPECT_EQ(
        *recovered->directory->archive(history.id),
        *before->directory->archive(history.id)
    );
    EXPECT_GE(archives->stats().read, 2);
    EXPECT_TRUE(authority->stats().ready);
    EXPECT_FALSE(authority->stats().failed);
}
TEST_F(
    LobbyAuthorityTest,
    ArchivedStartupWithoutSharedStoreFailsBeforePublishingAnySnapshot
)
{
    archiveHistory();
    close();
    config.archiveStore.reset();
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([&] { return authority->stats().initialized; })
    );
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
}
TEST_F(
    LobbyAuthorityTest,
    MissingArchivedFileFailsStartupDespiteValidWalAndHead
)
{
    auto history = archiveHistory();
    close();
    ASSERT_TRUE(std::filesystem::remove(
        directory / "archives" /
        (history.receipt->pack().digest + ".pack")
    ));
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([&] { return authority->stats().initialized; })
    );
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
}
TEST_F(
    LobbyAuthorityTest,
    CorruptArchivedFileFailsStartupDespiteValidWalAndHead
)
{
    auto history = archiveHistory();
    close();
    std::fstream file(
        directory / "archives" /
            (history.receipt->pack().digest + ".pack"),
        std::ios::in | std::ios::out | std::ios::binary
    );
    ASSERT_TRUE(file);
    char first = 0;
    file.read(&first, 1);
    first ^= 1;
    file.seekp(0);
    file.write(&first, 1);
    file.close();
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([&] { return authority->stats().initialized; })
    );
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
}
TEST_F(
    LobbyAuthorityTest,
    StopDuringArchivedStartupRetainsTheRealReadLoanAndUnpublishedState
)
{
    auto history = archiveHistory();
    close();
    ArchiveReadBarrier barrier(
        directory / "archives" /
        (history.receipt->pack().digest + ".pack")
    );
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([] { return archiveReadEntered.load(); }));
    EXPECT_FALSE(authority->stats().initialized);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());
    EXPECT_GT(archives->stats().pendingBytes, 0);
    authority->stop();
    context.restart();
    context.poll();
    EXPECT_FALSE(authority->stats().stopped);
    EXPECT_FALSE(authority->snapshot());
    EXPECT_GT(archives->stats().pendingBytes, 0);
    barrier.release();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_FALSE(authority->stats().failed);
    EXPECT_FALSE(authority->snapshot());
    EXPECT_EQ(archives->stats().pending, 0);
    EXPECT_EQ(archives->stats().pendingBytes, 0);
    EXPECT_TRUE(archives->stats().accepting);
    EXPECT_TRUE(authority->stats().journal.closed);
}
TEST_F(
    LobbyAuthorityTest,
    ArchiveSelectionRequiresReadyAckPublishedAuthorityAndHonorsStop
)
{
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    const auto recovering = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_FALSE(recovering);
    EXPECT_EQ(recovering.error(), RoomDirectoryError::NotDurable);
    ASSERT_TRUE(until([&] { return authority->stats().initialized; })
    );
    ASSERT_TRUE(authority->stats().ready);
    close();
    auto history = archiveHistory();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    authority->stop();
    const auto stopped = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_FALSE(stopped);
    EXPECT_EQ(stopped.error(), RoomDirectoryError::NotDurable);
}

TEST_F(
    LobbyAuthorityTest,
    AutomaticArchiverPublishesRealStoreWalAndPreservesExportBytes
)
{
    const auto id = archiveSource();
    auto before = offlineArchives();
    ASSERT_EQ(before.size(), 1);
    open();
    startArchiver(archiverConfig());
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(id) !=
                       nullptr &&
                   archiver->stats().publishedGroups > 0 &&
                   archiver->stats().pending == 0;
        }
    ));
    EXPECT_GT(archiver->stats().publishedGroups, 0);
    EXPECT_EQ(archives->stats().written, 1);
    closeArchiver();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    auto after = offlineArchives();
    ASSERT_EQ(after.size(), 1);
    const auto beforeFile = directory / "before.arena",
               afterFile = directory / "after.arena";
    ASSERT_TRUE(
        service::room::writeReplayFile(beforeFile, before[0].log)
    );
    ASSERT_TRUE(
        service::room::writeReplayFile(afterFile, after[0].log)
    );
    EXPECT_EQ(bytes(beforeFile), bytes(afterFile));
    EXPECT_EQ(before[0].finalSnapshot, after[0].finalSnapshot);
    open();
    EXPECT_TRUE(authority->stats().ready);
}
TEST_F(
    LobbyAuthorityTest,
    ArchiverStopDuringPackSyncKeepsCanonicalKeysAndPhysicalCredit
)
{
    const auto id = archiveSource();
    const auto before = authority->snapshot();
    ArchiveSyncBarrier barrier(directory / "archives");
    startArchiver(archiverConfig());
    ASSERT_TRUE(until([] { return archiveSyncEntered.load(); }));
    ASSERT_NE(archiveSyncInode.load(), 0);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(before->directory->archive(id));
    EXPECT_GT(archiver->stats().pendingBytes, 0);
    EXPECT_GT(archives->stats().pendingBytes, 0);
    archiver->stop();
    context.restart();
    context.poll();
    EXPECT_FALSE(archiver->stats().stopped);
    EXPECT_EQ(authority->snapshot(), before);
    barrier.release();
    ASSERT_TRUE(until([&] { return archiver->stats().stopped; }));
    EXPECT_EQ(archiver->stats().pending, 0);
    EXPECT_EQ(archiver->stats().pendingBytes, 0);
    EXPECT_EQ(authority->snapshot(), before);
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());
    EXPECT_GT(archives->stats().fileBytes, 0);
}
TEST_F(
    LobbyAuthorityTest,
    ArchiverStopAfterCanonicalAdmissionWaitsForRealWalAck
)
{
    const auto id = archiveSource();
    const auto before = authority->snapshot();
    holdWal();
    startArchiver(archiverConfig());
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(before->directory->archive(id));
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_GT(archiver->stats().pendingBytes, 0);
    archiver->stop();
    context.restart();
    context.poll();
    EXPECT_FALSE(archiver->stats().stopped);
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());
    unblockSync();
    ASSERT_TRUE(until([&] { return archiver->stats().stopped; }));
    EXPECT_TRUE(authority->snapshot()->directory->archive(id));
    EXPECT_EQ(archiver->stats().pending, 0);
    EXPECT_EQ(archiver->stats().pendingBytes, 0);
}
TEST_F(
    LobbyAuthorityTest,
    SaturatedGenericAdmissionLeavesRealApplyAndArchiveProgressCredit
)
{
    config.maxPending = 3;
    const auto id = archiveSource();
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto* route = authority->snapshot()
                                    ->directory->find(id);
            return std::any_of(
                route->inbox.begin(),
                route->inbox.end(),
                [](const auto& input) {
                    return input.operation.kind ==
                           RoomIngressKind::Tick;
                }
            );
        }
    ));
    const auto apply = prepareAcceptedCutoff(id);
    const auto before = authority->snapshot();
    holdWal();
    std::vector<Pending> generic;
    auto enqueueGeneric = [&]
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submit(
            [](auto& work, auto capture)
            {
                work.meta.set_reserved_epoch(
                    work.meta.reserved_epoch() + 1
                );
                capture(pong());
            },
            Authority::Clock::now() + 3s,
            [result = item.result](Result value)
            { result->emplace(std::move(value)); }
        );
        if (admitted)
        {
            item.cancel = std::move(*admitted);
            generic.push_back(std::move(item));
        }
        return admitted;
    };
    ASSERT_TRUE(enqueueGeneric());
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    // Fill to the actual generic API boundary on both
    // implementations. The baseline has three generic jobs here, the
    // reservation has one.
    for (std::size_t n = 0; n < config.maxPending; ++n)
    {
        auto admitted = enqueueGeneric();
        if (!admitted)
        {
            EXPECT_EQ(admitted.error(), Authority::Error::Capacity);
            break;
        }
    }
    RecordProperty(
        "generic_admitted_at_capacity",
        static_cast<int>(generic.size())
    );
    EXPECT_GE(authority->stats().rejected, 1U);
    Pending applied{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [apply](const auto&, auto, auto) {
            return Authority::RoomDelta{{apply}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = applied.result](Result value)
        { result->emplace(std::move(value)); }
    );
    // Keep running the baseline after its meaningful admission
    // rejection, so a RED result releases the real WAL and drains
    // every physical job.
    EXPECT_TRUE(admitted);
    RecordProperty("real_apply_admitted", bool(admitted));
    startArchiver(archiverConfig());
    const auto beforePublisher = generic.size() +
                                 (admitted ? 1U : 0U);
    EXPECT_TRUE(until(
        [&]
        {
            return archives->stats().written == 1 &&
                   (authority->stats().pending > beforePublisher ||
                    archiver->stats().rejected > 0);
        }
    ));
    const bool publisherAdmitted = authority->stats().pending >
                                   beforePublisher;
    EXPECT_TRUE(publisherAdmitted);
    RecordProperty(
        "real_archive_publisher_admitted",
        publisherAdmitted
    );
    EXPECT_LE(authority->stats().pending, config.maxPending);
    auto extraTyped = authority->submitRooms(
        {1, 64},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [](Result)
        { ADD_FAILURE() << "full control admission called back"; }
    );
    EXPECT_FALSE(extraTyped);
    if (!extraTyped)
        EXPECT_EQ(extraTyped.error(), Authority::Error::Capacity);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(applied.result->has_value());
    EXPECT_FALSE(before->directory->archive(id));
    // This cancellation occurs after real WAL admission: it cannot
    // release the slot or turn a durable ACK into a cancellation.
    generic.front().cancel();
    EXPECT_EQ(authority->stats().pending, config.maxPending);
    unblockSync();
    std::uint64_t lastGenericRevision = 0;
    for (auto& item : generic)
    {
        auto result = await(item);
        EXPECT_TRUE(result);
        if (result)
            lastGenericRevision = result->committed->revision;
    }
    if (admitted)
    {
        auto result = await(applied);
        ASSERT_TRUE(result);
        EXPECT_GT(result->committed->revision, lastGenericRevision);
        const auto* route = result->committed->directory->find(id);
        EXPECT_EQ(route->image.cursor, apply.image.cursor);
        EXPECT_EQ(route->image.checksum, apply.image.checksum);
    }
    EXPECT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(id) &&
                   archiver->stats().pending == 0 &&
                   authority->stats().pending == 0;
        }
    ));
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}

TEST_F(
    LobbyAuthorityTest,
    TypedCancellationRetainsAdmissionUntilItsCompletionReturns
)
{
    config.maxPending = 3;
    open();
    const auto id = manual();
    holdWal();
    auto blocker = submit(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    auto genericRejected = [&]
    {
        auto rejected = authority->submit(
            [](auto&, auto capture) { capture(pong()); },
            Authority::Clock::now() + 3s,
            [](Result)
            { ADD_FAILURE() << "generic rejection called back"; }
        );
        EXPECT_FALSE(rejected);
        if (!rejected)
            EXPECT_EQ(rejected.error(), Authority::Error::Capacity);
    };
    genericRejected();
    std::vector<Pending> typed;
    for (unsigned n = 0; n < 2; ++n)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submitRooms(
            {1, config.journal.maxRecordBytes},
            [id](const auto&, auto, auto) {
                return Authority::RoomDelta{
                    {RoomPruneReceipts{id}},
                    pong()};
            },
            Authority::Clock::now() + 3s,
            [this, result = item.result, n](Result value)
            {
                if (n == 0)
                {
                    EXPECT_FALSE(value);
                    if (!value)
                        EXPECT_EQ(
                            value.error(),
                            Authority::Error::Cancelled
                        );
                    // Both typed jobs still count here. The generic
                    // slot has drained, so one generic can enter but
                    // not two.
                    auto probe = authority->submit(
                        [](auto&, auto capture) { capture(pong()); },
                        Authority::Clock::now() + 3s,
                        [](Result value) { EXPECT_TRUE(value); }
                    );
                    EXPECT_TRUE(probe);
                    auto full = authority->submitRooms(
                        {1, 64},
                        [](const auto&, auto, auto) {
                            return Authority::RoomDelta{{}, pong()};
                        },
                        Authority::Clock::now() + 3s,
                        [](Result) {
                            ADD_FAILURE()
                                << "credit returned before callback";
                        }
                    );
                    EXPECT_FALSE(full);
                    if (!full)
                        EXPECT_EQ(
                            full.error(),
                            Authority::Error::Capacity
                        );
                }
                result->emplace(std::move(value));
            }
        );
        ASSERT_TRUE(admitted);
        item.cancel = std::move(*admitted);
        typed.push_back(std::move(item));
    }
    typed.front().cancel();
    EXPECT_EQ(authority->stats().pending, 3U);
    genericRejected();
    unblockSync();
    EXPECT_TRUE(await(blocker));
    auto cancelled = await(typed.front());
    EXPECT_FALSE(cancelled);
    if (!cancelled)
        EXPECT_EQ(cancelled.error(), Authority::Error::Cancelled);
    EXPECT_TRUE(await(typed.back()));
    ASSERT_TRUE(until([&] { return authority->stats().pending == 0; })
    );
    // All typed counters returned, so the generic allowance is one
    // again.
    auto reused = submit([](auto&, auto capture) { capture(pong()); }
    );
    genericRejected();
    EXPECT_TRUE(await(reused));
    EXPECT_EQ(authority->stats().pending, 0U);
}

TEST_F(
    LobbyAuthorityTest,
    ArchiverCapacityRetriesAreFiniteAndReleaseUnpublishedReceipt
)
{
    config.maxPending = 1;
    const auto id = archiveSource();
    const auto before = authority->snapshot();
    holdWal();
    auto blocker = submit(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    const auto policy = archiverConfig();
    startArchiver(policy);
    ASSERT_TRUE(until([&] { return archiver->stats().failed; }));
    EXPECT_GT(archiver->stats().rejected, 0);
    EXPECT_LE(archiver->stats().retries, policy.maxAttempts);
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_EQ(authority->snapshot(), before);
    closeArchiver();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    EXPECT_FALSE(selected->groups.empty());
    EXPECT_FALSE(authority->snapshot()->directory->archive(id));
    unblockSync();
    ASSERT_TRUE(await(blocker));
}
TEST_F(
    LobbyAuthorityTest,
    ArchiverTransientCapacityReusesOneDurablePackAndEventuallyPublishes
)
{
    config.maxPending = 1;
    const auto id = archiveSource();
    holdWal();
    auto blocker = submit(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    auto policy = archiverConfig();
    policy.maxAttempts = 8;
    policy.maxElapsed = 1s;
    startArchiver(policy);
    ASSERT_TRUE(until([&] { return archiver->stats().retries > 0; }));
    unblockSync();
    ASSERT_TRUE(await(blocker));
    ASSERT_TRUE(until(
        [&] {
            return authority->snapshot()->directory->archive(id) !=
                   nullptr;
        }
    ));
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}
TEST_F(
    LobbyAuthorityTest,
    ArchiverUnknownWalOutcomeKeepsTheDurablePackForReconciliation
)
{
    const auto id = archiveSource();
    const auto before = authority->snapshot();
    failNextSync = true;
    startArchiver(archiverConfig());
    ASSERT_TRUE(until([&] { return archiver->stats().failed; }));
    closeArchiver();
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(before->directory->archive(id));
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_GT(archives->stats().fileBytes, 0);
    close();
    open();
    EXPECT_TRUE(authority->stats().ready);
    // Recovery may observe either WAL outcome; every accepted result
    // retains a complete file chain and the real inner input/checksum
    // history.
    auto result = offlineArchives();
    ASSERT_EQ(result.size(), 1);
    EXPECT_EQ(
        result[0].finalSnapshot,
        before->roomImages.at(id)->actor
    );
}

TEST_F(
    LobbyAuthorityTest,
    PureArchivePublicationDoesNotSuppressSameBatchRoomCutoff
)
{
    const auto id = archiveSource();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    const auto prior = selected->priorHeads[0];
    auto written = std::make_shared<
        std::optional<ReplayArchiveStore::WriteResult>>();
    ASSERT_TRUE(archives->write(
        std::move(selected->groups),
        [written](auto value) { written->emplace(std::move(value)); }
    ));
    ASSERT_TRUE(until([&] { return written->has_value(); }));
    ASSERT_TRUE(**written);
    const auto receipt = ***written;
    const auto before = authority->snapshot();
    const auto admitted = before->directory->find(id)->admittedTick;
    auto result = call(
        [id, prior, receipt](auto& work, auto capture)
        {
            work.roomChanges.push_back(
                RoomArchivePublish{id, prior, receipt, 0}
            );
            capture(pong());
        },
        true
    );
    const auto* route = result.committed->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_TRUE(result.committed->directory->archive(id));
    EXPECT_EQ(route->admittedTick, admitted + 1);
    EXPECT_EQ(
        result.committed->roomImages.at(id),
        before->roomImages.at(id)
    );
    EXPECT_TRUE(std::any_of(
        route->inbox.begin(),
        route->inbox.end(),
        [&](const auto& entry)
        {
            return entry.operation.kind == RoomIngressKind::Tick &&
                   entry.operation.tick == admitted + 1;
        }
    ));
}
TEST_F(
    LobbyAuthorityTest,
    ArchivedStartupHonorsIndependentSourceAndOutputRecoveryBudgets
)
{
    const Authority::Config defaults;
    EXPECT_EQ(defaults.archiveReplayLimits.maxTotalTicks, 2000000);
    EXPECT_EQ(
        defaults.archiveReplayLimits.maxTotalBytes,
        256ULL * 1024 * 1024
    );
    EXPECT_EQ(
        defaults.archiveReplayLimits.perFile.maxFileBytes,
        64ULL * 1024 * 1024
    );
    archiveHistory();
    close();
    const auto sources = config.archiveViewLimits.maxSourceRecords;
    const auto ticks = config.archiveReplayLimits.maxTotalTicks;
    config.archiveViewLimits.maxSourceRecords = 1;
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());
    close();
    config.archiveViewLimits.maxSourceRecords = sources;
    config.archiveReplayLimits.maxTotalTicks = 1;
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_TRUE(authority->stats().failed);
    EXPECT_FALSE(authority->stats().ready);
    EXPECT_FALSE(authority->snapshot());
    close();
    config.archiveReplayLimits.maxTotalTicks = ticks;
    open();
    EXPECT_TRUE(authority->stats().ready);
}
TEST_F(
    LobbyAuthorityTest,
    SparseArchiveSlicesCannotResetSmallPrefixDeferralForever
)
{
    const auto hot = archiveSource();
    const auto empty = manual(55);
    ASSERT_EQ(
        authority->snapshot()->roomImages.at(empty)->actor.tick,
        0
    );
    RoomMigration::ArchiveBudget slice;
    slice.maxVisitedRooms = 1;
    auto eligible = authority->selectArchives(slice, empty);
    auto gap = authority->selectArchives(slice, hot);
    ASSERT_TRUE(eligible);
    ASSERT_TRUE(gap);
    ASSERT_EQ(eligible->visitedRooms, 1);
    ASSERT_EQ(gap->visitedRooms, 1);
    ASSERT_EQ(eligible->groups.size(), 1);
    ASSERT_TRUE(gap->groups.empty());
    ASSERT_EQ(eligible->groups[0].room, hot.room);
    const auto expectedThrough = eligible->groups[0].lastTick;
    const auto expectedRecords = eligible->groups[0].records.size();
    std::uint64_t expectedBytes = 0;
    for (const auto& record : eligible->groups[0].records)
        expectedBytes += record.key.size() + record.value.size();
    auto controlled = std::make_shared<std::atomic<std::int64_t>>(
        Authority::Clock::now().time_since_epoch().count()
    );
    auto policy = archiverConfig();
    policy.batch = slice;
    policy.minRecords = 1024;
    policy.maxDeferral = 20ms;
    policy.publishTimeout = 1s;
    policy.maxElapsed = 2s;
    policy.maxAttempts = 8;
    policy.now = [controlled]
    {
        return Authority::Clock::time_point{
            Authority::Clock::duration{controlled->load()}};
    };
    ASSERT_LT(expectedRecords, policy.minRecords);
    startArchiver(policy);
    // These are real completed selector visits, not a wall-clock
    // guess that the eligible room has been encountered at least
    // once.
    ASSERT_TRUE(until(
        [&]
        {
            return archiver->stats().scans >= 2 &&
                   archiver->stats().visitedRooms >= 2;
        }
    ));
    EXPECT_EQ(archives->stats().written, 0);
    EXPECT_FALSE(authority->snapshot()->directory->archive(hot));
    controlled->store(
        (Authority::Clock::now() + 100ms).time_since_epoch().count()
    );
    for (unsigned visit = 0; visit < 3; ++visit)
    {
        const auto scans = archiver->stats().scans;
        archiver->wake();
        ASSERT_TRUE(until(
            [&]
            {
                return archiver->stats().scans > scans ||
                       authority->snapshot()->directory->archive(hot
                       ) != nullptr;
            }
        ));
        if (authority->snapshot()->directory->archive(hot))
            break;
    }
    ASSERT_TRUE(until(
        [&] {
            return authority->snapshot()->directory->archive(hot) !=
                   nullptr;
        }
    ));
    const auto published = authority->snapshot();
    const auto* head = published->directory->archive(hot);
    ASSERT_TRUE(head);
    EXPECT_EQ(head->archivedThrough, expectedThrough);
    EXPECT_EQ(head->recordCount, expectedRecords);
    EXPECT_EQ(head->sourceBytes, expectedBytes);
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}
TEST_F(
    LobbyAuthorityTest,
    DurableCompletionLetsTheLobbyOwnerRunBeforeTheNextBuild
)
{
    auto parent = boost::asio::make_strand(context);
    authority = std::make_unique<Authority>(parent, config);
    ASSERT_TRUE(until([&] { return authority->ready(); }));

    struct Order
    {
        bool lobbyRan{false};
        std::uint64_t firstRevision{0};
        std::optional<Result> second;
    };
    const auto order = std::make_shared<Order>();
    auto first = authority->submit(
        [](Authority::WorkingState& work, auto complete)
        {
            work.meta.set_ticket_next(10);
            work.meta.set_ticket_last(20);
            complete(pong(1));
        },
        Authority::Clock::now() + 3s,
        [this, parent, order](Result result)
        {
            EXPECT_TRUE(result);
            if (!result)
                return;
            order->firstRevision = result->committed->revision;
            boost::asio::post(
                parent,
                [order] { order->lobbyRan = true; }
            );
            auto queued = authority->submit(
                [order](Authority::WorkingState& work, auto complete)
                {
                    work.meta.set_ticket_next(11);
                    complete(pong(order->lobbyRan ? 2 : 0));
                },
                Authority::Clock::now() + 3s,
                [order](Result next)
                { order->second.emplace(std::move(next)); }
            );
            EXPECT_TRUE(queued);
        }
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(until([&] { return order->second.has_value(); }));
    ASSERT_TRUE(*order->second);
    const auto& next = **order->second;
    ASSERT_TRUE(next.reply);
    EXPECT_EQ(next.reply->request_id(), 2u);
    EXPECT_EQ(next.committed->revision, order->firstRevision + 1);
}

TEST_F(
    LobbyAuthorityTest,
    QueuedWakeCannotConsumeTheSameDurableReceiptBeforeItsPreparedNotification
)
{
    // Separate actual owner queues make the ordering explicit: no
    // executor advances incidentally while another completion is
    // being delivered.
    storeCompletionIo = std::make_unique<boost::asio::io_context>();
    archiverIo = std::make_unique<boost::asio::io_context>();
    archives = std::make_shared<ReplayArchiveStore>(
        storeCompletionIo->get_executor(),
        ReplayArchiveStore::Config{
            .directory = directory / "archives"}
    );
    config.archiveStore = archives;
    open();
    const auto id = match();
    ready(id);
    for (unsigned n = 0; n < 4; ++n)
        workerStep(id);
    const auto before = authority->snapshot();
    auto selected = authority->selectArchives(
        RoomMigration::ArchiveBudget{}
    );
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    const auto drive = [](auto& io, auto predicate)
    {
        const auto end = Authority::Clock::now() + 4s;
        while (!predicate() && Authority::Clock::now() < end)
        {
            io.restart();
            io.poll_one();
            std::this_thread::yield();
        }
        return predicate();
    };
    archiver = std::make_unique<ReplayArchiver>(
        archiverIo->get_executor(),
        *authority,
        archives,
        archiverConfig()
    );
    // Store completion queue is deliberately untouched. Even a
    // completed disk sync retains its real accepted write/delivery
    // loan here.
    ASSERT_TRUE(drive(
        *archiverIo,
        [&]
        {
            return archiver->stats().pending == 1 &&
                   archives->stats().pending == 1;
        }
    ));
    EXPECT_EQ(archiver->stats().writtenPacks, 0);
    EXPECT_EQ(authority->snapshot(), before);
    // This invoker is enqueued before the disk callback can cancel
    // the already-registered owner notification; archiverIo stays
    // paused.
    archiver->wake();
    ASSERT_TRUE(drive(
        *storeCompletionIo,
        [&] { return archives->stats().pending == 0; }
    ));
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_EQ(archiver->stats().writtenPacks, 0);
    // The wake consumes ready first. Its prepared notification is
    // still delivered, while Authority's queued publication cannot
    // yet ACK.
    ASSERT_TRUE(drive(
        *archiverIo,
        [&] { return archiver->stats().writtenPacks == 1; }
    ));
    archiverIo->restart();
    archiverIo->poll();
    EXPECT_EQ(archiver->stats().writtenPacks, 1);
    EXPECT_EQ(archiver->stats().pending, 1);
    EXPECT_GT(archiver->stats().pendingBytes, 0);
    EXPECT_EQ(authority->stats().pending, 1);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(archiver->stats().failed);
    // Only now advance the real Authority WAL owner and both delivery
    // queues, retaining all three executors through physical
    // shutdown.
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(id) !=
                       nullptr &&
                   archiver->stats().pending == 0;
        }
    ));
    EXPECT_EQ(archiver->stats().writtenPacks, 1);
    EXPECT_EQ(archiver->stats().publishedGroups, 1);
    EXPECT_EQ(archives->stats().written, 1);
    EXPECT_FALSE(archiver->stats().failed);
    closeArchiver();
}

TEST(AckLatencyHistogramTest, EveryFiniteBoundaryIsRightClosed)
{
    static_assert(sizeof(AckLatencyHistogram) == 992);
    static_assert(sizeof(Authority::AutoAckObservation) == 48);
    for (std::size_t index = 0;
         index < AckLatencyHistogram::bucketCount;
         ++index)
    {
        const auto upper = *AckLatencyHistogram::upperBoundNanos(index
        );
        EXPECT_EQ(AckLatencyHistogram::bucketIndex(upper), index);
        if (index + 1 < AckLatencyHistogram::bucketCount)
            EXPECT_EQ(
                AckLatencyHistogram::bucketIndex(upper + 1),
                index + 1
            );
        else
            EXPECT_FALSE(AckLatencyHistogram::bucketIndex(upper + 1));
    }
    EXPECT_EQ(AckLatencyHistogram::bucketIndex(0), 0);
    EXPECT_FALSE(AckLatencyHistogram::upperBoundNanos(116));
    AckLatencyHistogram histogram;
    for (auto lag :
         {0ULL, 100'000ULL, 100'001ULL, 10'000'000ULL, 10'000'001ULL})
        histogram.recordLagNanos(lag);
    EXPECT_EQ(histogram.buckets[0], 2);
    EXPECT_EQ(histogram.buckets[1], 1);
    EXPECT_EQ(histogram.buckets[99], 1);
    EXPECT_EQ(histogram.buckets[100], 1);
    EXPECT_EQ(histogram.over10ms, 1);
    EXPECT_EQ(histogram.sampleCount, 5);
    EXPECT_EQ(histogram.totalAckCount, 5);
    EXPECT_EQ(histogram.totalLagNanos, 20'200'002);
}

TEST(
    AckLatencyHistogramTest,
    OverflowRemainsCountedAndInvalidatesPercentile
)
{
    AckLatencyHistogram histogram;
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos);
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos + 1);
    EXPECT_EQ(histogram.buckets.back(), 1);
    EXPECT_EQ(histogram.sampleCount, 2);
    EXPECT_EQ(histogram.totalAckCount, 2);
    EXPECT_EQ(histogram.over10ms, 2);
    EXPECT_EQ(histogram.overflow, 1);
    EXPECT_EQ(
        std::accumulate(
            histogram.buckets.begin(),
            histogram.buckets.end(),
            std::uint64_t{0}
        ) + histogram.overflow,
        histogram.sampleCount
    );
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, MissingAndInvalidNeverBecomeFastSamples)
{
    AckLatencyHistogram histogram;
    histogram.recordLagNanos(0);
    histogram.recordMissingDue();
    histogram.recordInvalidLag();
    EXPECT_EQ(histogram.totalAckCount, 3);
    EXPECT_EQ(histogram.sampleCount, 1);
    EXPECT_EQ(histogram.missingDue, 1);
    EXPECT_EQ(histogram.invalidLag, 1);
    EXPECT_EQ(histogram.buckets.front(), 1);
    EXPECT_EQ(
        histogram.totalAckCount,
        histogram.sampleCount + histogram.missingDue +
            histogram.invalidLag
    );
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, SaturatingCountersNeverWrap)
{
    AckLatencyHistogram histogram;
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    histogram.buckets.front() = max;
    histogram.totalAckCount = max;
    histogram.sampleCount = max;
    histogram.over10ms = max;
    histogram.overflow = max;
    histogram.totalLagNanos = max;
    histogram.missingDue = max;
    histogram.invalidLag = max;
    histogram.recordLagNanos(1);
    histogram.recordLagNanos(AckLatencyHistogram::finiteMaxNanos + 1);
    histogram.recordMissingDue();
    histogram.recordInvalidLag();
    EXPECT_EQ(histogram.saturationMask, 255);
    EXPECT_EQ(histogram.totalAckCount, max);
    EXPECT_EQ(histogram.sampleCount, max);
    EXPECT_EQ(histogram.totalLagNanos, max);
    EXPECT_EQ(histogram.buckets.front(), max);
    EXPECT_FALSE(histogram.p99UpperBoundNanos());
}

TEST(AckLatencyHistogramTest, ExactP99RankReturnsOnlyAnUpperBound)
{
    AckLatencyHistogram single;
    EXPECT_FALSE(single.p99UpperBoundNanos());
    single.recordLagNanos(0);
    EXPECT_EQ(single.p99UpperBoundNanos(), 100'000);
    for (const std::uint64_t count : {99, 100, 101})
    {
        AckLatencyHistogram histogram;
        for (std::uint64_t index = 1; index < count; ++index)
            histogram.recordLagNanos(10'000'000);
        histogram.recordLagNanos(10'000'001);
        EXPECT_EQ(
            histogram.p99UpperBoundNanos(),
            count == 99 ? 20'000'000 : 10'000'000
        );
    }
    AckLatencyHistogram inconsistent;
    inconsistent.recordLagNanos(1);
    ++inconsistent.buckets.front();
    EXPECT_FALSE(inconsistent.p99UpperBoundNanos());
}

TEST_F(
    LobbyAuthorityTest,
    AutoAckObserverCountsEveryRoomOnlyAfterTheSharedWalAck
)
{
    auto capture = std::make_shared<AutoAckCapture>();
    config.onAutoAck = [capture](const auto& observation)
    { capture->observe(observation); };
    open();
    capture->owner = authority.get();
    const std::array ids{manual(55), manual(56)};
    close();
    config.autoTicks = true;
    milliseconds = 777;
    open();
    capture->owner = authority.get();
    ASSERT_TRUE(until(
        [&]
        {
            const auto saved = authority->snapshot();
            const auto stats = authority->stats();
            return stats.autoAdmitted == 2 && !stats.writeInFlight &&
                   saved->directory->find(ids[0])->admittedTick ==
                       1 &&
                   saved->directory->find(ids[1])->admittedTick == 1;
        }
    ));
    const auto before = authority->snapshot();
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    const std::array applies{
        prepareAcceptedCutoff(ids[0]),
        prepareAcceptedCutoff(ids[1])};
    auto pending = submit(
        [applies](auto& work, auto complete)
        {
            for (const auto& apply : applies)
                work.roomChanges.push_back(apply);
            complete(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(capture->count, 0);
    EXPECT_EQ(capture->histogram.totalAckCount, 0);
    EXPECT_EQ(authority->stats().autoApplied, 0);
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    const auto ack = await(pending);
    ASSERT_TRUE(ack);
    ASSERT_EQ(ack->committed->revision, before->revision + 1);
    ASSERT_EQ(capture->count, 2);
    EXPECT_FALSE(capture->invalid);
    EXPECT_EQ(capture->histogram.totalAckCount, 2);
    EXPECT_EQ(capture->histogram.sampleCount, 2);
    EXPECT_EQ(capture->histogram.missingDue, 0);
    EXPECT_EQ(capture->histogram.invalidLag, 0);
    EXPECT_EQ(capture->histogram.saturationMask, 0);
    EXPECT_EQ(
        capture->observations[0].acknowledged,
        capture->observations[1].acknowledged
    );
    for (std::size_t index = 0; index < ids.size(); ++index)
    {
        const auto& observation = capture->observations[index];
        EXPECT_EQ(observation.room, ids[index]);
        EXPECT_EQ(observation.ordinal, 1);
        EXPECT_EQ(observation.due, observation.firstDue);
        EXPECT_GE(observation.acknowledged, observation.due);
        EXPECT_EQ(
            capture->revisions[index],
            ack->committed->revision
        );
        EXPECT_EQ(capture->logical[index], 1);
        EXPECT_LE(capture->counters[index], 2);
        EXPECT_EQ(
            ack->committed->roomImages.at(ids[index])->logicalCutoff,
            1
        );
    }
    EXPECT_EQ(authority->stats().autoApplied, 2);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 0);
    call([](auto&, auto complete) { complete(pong()); });
    EXPECT_EQ(capture->count, 2);
    authority->stop();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(
        authority->stats().autoApplied,
        capture->histogram.totalAckCount
    );
    EXPECT_TRUE(authority->stats().journal.closed);
}

TEST_F(
    LobbyAuthorityTest,
    ThrowingAutoAckObserverDoesNotUndoTheBusinessAck
)
{
    auto capture = std::make_shared<AutoAckCapture>();
    config.onAutoAck = [capture](const auto& observation)
    {
        capture->observe(observation);
        throw std::runtime_error("observer failure");
    };
    open();
    capture->owner = authority.get();
    const auto id = manual();
    close();
    config.autoTicks = true;
    open();
    capture->owner = authority.get();
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()
                       ->directory->find(id)
                       ->admittedTick == 1;
        }
    ));
    auto applied = applyAcceptedCutoff(id);
    const auto ack = await(applied);
    ASSERT_TRUE(ack);
    EXPECT_EQ(ack->committed->roomImages.at(id)->logicalCutoff, 1);
    EXPECT_EQ(authority->stats().autoApplied, 1);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 1);
    EXPECT_EQ(authority->stats().callbackFailures, 0);
    EXPECT_FALSE(authority->stats().failed);
    EXPECT_EQ(capture->count, 1);
    EXPECT_EQ(capture->histogram.totalAckCount, 1);
    call([](auto&, auto complete) { complete(pong()); });
    EXPECT_EQ(capture->count, 1);
    authority->stop();
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 1);
}

TEST_F(
    LobbyAuthorityTest,
    ManualCutoffNeverFabricatesAnAutomaticAckSample
)
{
    auto capture = std::make_shared<AutoAckCapture>();
    config.onAutoAck = [capture](const auto& observation)
    { capture->observe(observation); };
    open();
    capture->owner = authority.get();
    const auto id = manual();
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            return authority->snapshot()
                       ->directory->find(id)
                       ->admittedTick == 1;
        }
    ));
    auto applied = applyAcceptedCutoff(id);
    const auto ack = await(applied);
    ASSERT_TRUE(ack);
    EXPECT_EQ(ack->committed->roomImages.at(id)->logicalCutoff, 1);
    EXPECT_EQ(authority->stats().autoDue, 0);
    EXPECT_EQ(authority->stats().autoAdmitted, 0);
    EXPECT_EQ(authority->stats().autoApplied, 0);
    EXPECT_EQ(authority->stats().autoAckObservationFailures, 0);
    EXPECT_EQ(capture->count, 0);
    EXPECT_EQ(capture->histogram.totalAckCount, 0);
    EXPECT_FALSE(capture->histogram.p99UpperBoundNanos());
}

TEST_F(
    LobbyAuthorityTest, PublicationWakeCatchesUpAndWaitsForRealWalAck
)
{
    open();
    const auto id = manual();
    auto count = std::make_shared<std::size_t>(0);
    auto last = std::make_shared<std::uint64_t>(0);
    auto invalid = std::make_shared<bool>(false);
    const auto observer = [this, count, last, invalid]
    {
        const auto snapshot = authority->snapshot();
        if (!snapshot || !authority->stats().ready)
            *invalid = true;
        else
            *last = snapshot->revision;
        ++*count;
    };
    auto subscribed = authority->subscribePublications(observer);
    ASSERT_TRUE(subscribed);
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(*last, authority->snapshot()->revision);
    const auto before = authority->snapshot();
    holdWal();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    EXPECT_EQ(*count, 2);
    EXPECT_EQ(*last, committed->committed->revision);
    (*subscribed)();
    close();
    *count = 0;
    authority = std::make_unique<Authority>(
        context.get_executor(),
        config
    );
    ASSERT_FALSE(authority->stats().ready);
    auto recovering = authority->subscribePublications(observer);
    ASSERT_TRUE(recovering);
    EXPECT_EQ(*count, 0);
    ASSERT_TRUE(until([&] { return authority->stats().ready; }));
    EXPECT_EQ(*count, 1);
    EXPECT_EQ(*last, committed->committed->revision);
    EXPECT_FALSE(*invalid);
    (*recovering)();
}

TEST_F(
    LobbyAuthorityTest,
    RoomPublicationWakeFollowsOnlyDurableDirectoryChanges
)
{
    open();
    std::size_t everyCommit = 0;
    std::vector<std::uint64_t> roomRevisions;
    auto all = authority->subscribePublications([&] { ++everyCommit; }
    );
    auto room = authority->subscribeRoomPublications(
        [&]
        { roomRevisions.push_back(authority->snapshot()->revision); }
    );
    ASSERT_TRUE(all);
    ASSERT_TRUE(room);
    ASSERT_EQ(everyCommit, 1u);
    ASSERT_EQ(roomRevisions.size(), 1u);
    auto occupied = authority->subscribeRoomPublications([] {});
    ASSERT_FALSE(occupied);
    EXPECT_EQ(occupied.error(), Authority::Error::Capacity);

    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(everyCommit, 2u);
    EXPECT_EQ(roomRevisions.size(), 1u);

    const auto id = match();
    ASSERT_EQ(roomRevisions.back(), authority->snapshot()->revision);
    const auto before = roomRevisions.size();
    const auto committed = workerStep(id);
    ASSERT_EQ(roomRevisions.size(), before + 2);
    EXPECT_EQ(roomRevisions.back(), committed.committed->revision);

    (*room)();
    workerStep(id);
    EXPECT_EQ(roomRevisions.size(), before + 2);
    EXPECT_GT(everyCommit, roomRevisions.size());
    (*all)();
}

TEST_F(
    LobbyAuthorityTest,
    PublicationCancelReleasesCaptureAndKeepsNewEntry
)
{
    open();
    auto retained = std::make_shared<int>(7);
    std::weak_ptr<int> lifetime = retained;
    auto old = authority->subscribePublications([retained] {});
    ASSERT_TRUE(old);
    retained.reset();
    EXPECT_FALSE(lifetime.expired());
    auto occupied = authority->subscribePublications([] {});
    ASSERT_FALSE(occupied);
    EXPECT_EQ(occupied.error(), Authority::Error::Capacity);
    (*old)();
    EXPECT_TRUE(lifetime.expired());
    auto calls = std::make_shared<std::size_t>(0);
    auto next = authority->subscribePublications([calls] { ++*calls; }
    );
    ASSERT_TRUE(next);
    EXPECT_EQ(*calls, 1);
    (*old)();
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(*calls, 2);
    (*next)();
    auto invalid = authority->subscribePublications({});
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Authority::Error::InvalidState);
    authority->stop();
    auto stopped = authority->subscribePublications([] {});
    ASSERT_FALSE(stopped);
    EXPECT_EQ(stopped.error(), Authority::Error::Unavailable);
}

TEST_F(
    LobbyAuthorityTest,
    PublicationExceptionCannotUndoAckOrNotifyFailedSync
)
{
    open();
    auto calls = std::make_shared<std::size_t>(0);
    const auto failures = authority->stats().callbackFailures;
    auto subscribed = authority->subscribePublications(
        [calls]
        {
            ++*calls;
            throw std::runtime_error(
                "optional publication observer failed"
            );
        }
    );
    ASSERT_TRUE(subscribed);
    EXPECT_EQ(authority->stats().callbackFailures, failures + 1);
    const auto committed = call([](auto&, auto capture)
                                { capture(pong()); });
    EXPECT_EQ(authority->snapshot(), committed.committed);
    EXPECT_TRUE(authority->stats().ready);
    EXPECT_EQ(*calls, 2);
    EXPECT_EQ(authority->stats().callbackFailures, failures + 2);
    failNextSync = true;
    auto failed = submit([](auto&, auto capture) { capture(pong()); }
    );
    EXPECT_FALSE(await(failed));
    EXPECT_EQ(authority->snapshot(), committed.committed);
    EXPECT_EQ(*calls, 2);
    EXPECT_TRUE(authority->stats().failed);
    (*subscribed)();
}

TEST_F(
    LobbyAuthorityTest,
    CancelledAcquiredPublicationMayFinishAfterReplacement
)
{
    open();
    struct Gate
    {
        std::mutex mutex;
        std::condition_variable changed;
        std::atomic<unsigned> calls{0};
        bool entered{false}, released{false};
    };
    auto gate = std::make_shared<Gate>();
    auto old = authority->subscribePublications(
        [gate]
        {
            if (gate->calls.fetch_add(1) == 0)
                return;
            std::unique_lock lock(gate->mutex);
            gate->entered = true;
            gate->changed.notify_all();
            gate->changed.wait(lock, [&] { return gate->released; });
        }
    );
    ASSERT_TRUE(old);
    auto pending = submit([](auto&, auto capture) { capture(pong()); }
    );
    std::thread owner(
        [&]
        {
            const auto end = Authority::Clock::now() + 4s;
            while (!pending.result->has_value() &&
                   Authority::Clock::now() < end)
            {
                context.restart();
                context.run_for(2ms);
            }
        }
    );
    bool entered = false;
    {
        std::unique_lock lock(gate->mutex);
        entered = gate->changed.wait_for(
            lock,
            4s,
            [&] { return gate->entered; }
        );
    }
    // The publisher has acquired the old callback. Cancellation must
    // not wait for its body, nor remove the replacement's distinct
    // entry.
    (*old)();
    auto calls = std::make_shared<std::atomic<unsigned>>(0);
    auto next = authority->subscribePublications([calls] { ++*calls; }
    );
    (*old)();
    {
        std::lock_guard lock(gate->mutex);
        gate->released = true;
    }
    gate->changed.notify_all();
    owner.join();
    ASSERT_TRUE(entered);
    ASSERT_TRUE(next);
    EXPECT_EQ(calls->load(), 1);
    EXPECT_TRUE(await(pending));
    call([](auto&, auto capture) { capture(pong()); });
    EXPECT_EQ(calls->load(), 2);
    EXPECT_EQ(gate->calls.load(), 2);
    (*next)();
}

namespace
{
class MetadataRoomIndexTest : public LobbyAuthorityTest
{
protected:
    /** @brief Expands one real managed allocation into canonical WAL
     * values. */
    RoomIdentity seedThousand()
    {
        constexpr std::uint64_t count = 1000;
        config.rooms.maxRooms = config.registry.maxRooms = count;
        config.registry.maxPlayers = count * 2;
        config.directoryLimits.maxRooms = count;
        open();
        const auto first = match();
        const auto saved = authority->snapshot();
        auto core = saved->core;
        auto meta = saved->meta;
        const auto original = core.registry.rooms.front();
        const auto entries = core.registry.entries;
        const auto originalMeta = meta;
        close();
        AtomicJournal journal(context.get_executor(), config.journal);
        arena::lobby_state::DirectoryRoom originalRoom;
        const auto key = [](RoomIdentity id)
        {
            return "room-directory/room/" + std::to_string(id.room) +
                   "/" + std::to_string(id.incarnation);
        };
        if (!originalRoom.ParseFromString(
                journal.snapshot()->values.at(key(first))
            ))
            throw std::runtime_error(
                "real managed seed record missing"
            );
        std::vector<AtomicJournal::Mutation> mutations;
        RoomIdentity last = first;
        for (std::uint64_t index = 1; index < count; ++index)
        {
            auto allocation = original;
            allocation.managed->matchId += index;
            allocation.roomId = RoomId{
                (std::uint64_t{1} << 63) |
                allocation.managed->matchId};
            allocation.managed->roomId = allocation.roomId;
            for (std::size_t member = 0; member < 2; ++member)
            {
                const auto offset = 2 * index;
                auto entry = entries[member];
                entry.snapshot.playerId = PlayerId{
                    entry.snapshot.playerId.value() + offset};
                entry.snapshot.sessionId = arena::domain::SessionId{
                    entry.snapshot.sessionId.value() + offset};
                entry.snapshot.epoch += offset;
                entry.snapshot.connectionId += offset;
                entry.snapshot.roomId = allocation.roomId;
                entry.binding.playerId = entry.snapshot.playerId;
                entry.binding.epoch = entry.snapshot.epoch;
                entry.binding.connectionId = entry.snapshot
                                                 .connectionId;
                core.registry.entries.push_back(entry);
                allocation.players[member] = entry.snapshot.playerId;
                auto& cohort = allocation.managed->members[member];
                cohort.playerId = entry.snapshot.playerId;
                cohort.sessionId = entry.snapshot.sessionId;
                auto* transport = meta.add_transports();
                *transport = originalMeta.transports(
                    static_cast<int>(member)
                );
                transport->set_player_id(
                    entry.snapshot.playerId.value()
                );
                transport->set_epoch(entry.snapshot.epoch);
                transport->set_handle(entry.snapshot.connectionId);
                transport->set_connection_id(
                    transport->connection_id() + offset
                );
            }
            core.registry.rooms.push_back(allocation);
            const auto& a = allocation.managed->members[0];
            const auto& b = allocation.managed->members[1];
            const service::room::RuntimeAllocation cohort{
                allocation.managed->matchId,
                {{{a.playerId, a.sessionId, a.roomEpoch},
                  {b.playerId, b.sessionId, b.roomEpoch}}},
                {a.initialMmr, b.initialMmr}};
            last = {
                allocation.roomId.value(),
                first.incarnation + index};
            const auto image = service::room::RoomRuntime::create(
                allocation.roomId,
                last.incarnation,
                workerPolicy(),
                cohort,
                static_cast<std::uint64_t>(wall.load()) * 1000
            );
            if (!image)
                throw std::runtime_error(
                    "managed expansion image invalid"
                );
            const auto value = workerImage(*image, 0);
            auto record = originalRoom;
            record.set_room_id(last.room);
            record.set_incarnation(last.incarnation);
            auto* encoded = record.mutable_image();
            encoded->set_tick(value.tick);
            encoded->set_checksum(value.checksum);
            encoded->set_cursor(value.cursor);
            encoded->set_checkpoint(value.checkpoint);
            encoded->set_logical_tick(value.logicalTick);
            mutations.push_back(
                {key(last), record.SerializeAsString()}
            );
        }
        const auto offset = 2 * (count - 1);
        core.registry.epochWatermark += offset;
        core.registry.sessionWatermark += offset;
        meta.set_reserved_epoch(meta.reserved_epoch() + offset);
        meta.set_transport_high_water(
            meta.transport_high_water() + offset
        );
        meta.set_incarnation_high_water(last.incarnation);
        core.rooms.incarnationHighWater = last.incarnation;
        if (!OnlineRegistry::validateCheckpoint(
                core.registry,
                config.registry
            ))
            throw std::runtime_error(
                "expanded registry violates recovery contract"
            );
        const auto encoded = encodeCoreCheckpoint(core);
        if (!encoded)
            throw std::runtime_error("expanded core encoding failed");
        mutations.push_back({"authority/core", *encoded});
        mutations.push_back(
            {"authority/meta", meta.SerializeAsString()}
        );
        std::optional<AtomicJournal::Result> result;
        if (!journal.commit(
                journal.snapshot()->revision,
                std::move(mutations),
                [&](auto value) { result.emplace(value); }
            ) ||
            !until([&] { return result.has_value(); }) || !*result)
            throw std::runtime_error("expanded seed WAL ACK missing");
        journal.stop();
        if (!until([&] { return journal.stats().closed; }))
            throw std::runtime_error("expanded seed WAL did not close"
            );
        open();
        return last;
    }
};
} // namespace

TEST_F(
    MetadataRoomIndexTest,
    ThousandManagedAllocationsWaitForSyncAndRecover
)
{
    const auto last = seedThousand();
    const auto before = authority->snapshot();
    ASSERT_EQ(before->roomImages.size(), 1000U);
    ASSERT_EQ(before->core.registry.rooms.size(), 1000U);
    ASSERT_EQ(before->meta.transports_size(), 2000);
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    auto pending = submit([](auto&, auto capture) { capture(pong()); }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    EXPECT_EQ(committed->committed->revision, before->revision + 1);
    const auto core = encodeCoreCheckpoint(committed->committed->core
    );
    const auto metadata = committed->committed->meta
                              .SerializeAsString();
    const auto image = committed->committed->directory->find(last)
                           ->image;
    close();
    open();
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core),
        core
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        metadata
    );
    ASSERT_EQ(authority->snapshot()->roomImages.size(), 1000U);
    EXPECT_EQ(
        authority->snapshot()->directory->find(last)->image,
        image
    );
}

TEST_F(
    MetadataRoomIndexTest, LastAllocationAndTransportErrorsPreserveWal
)
{
    const auto last = seedThousand();
    const auto before = authority->snapshot();
    const auto original = bytes(directory / "authority.wal");
    const auto matchId = before->core.registry.rooms.back()
                             .managed->matchId;
    auto missing = submit(
        [last, matchId](auto& work, auto capture)
        {
            if (!work.online->finishMatch(RoomId{last.room}, matchId))
                throw std::runtime_error(
                    "last real allocation was not removed"
                );
            capture(pong());
        }
    );
    const auto absent = await(missing);
    ASSERT_FALSE(absent);
    EXPECT_EQ(absent.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(bytes(directory / "authority.wal"), original);
    auto wrong = submit(
        [](auto& work, auto capture)
        {
            auto* transport = work.meta.mutable_transports(
                work.meta.transports_size() - 1
            );
            // Keep the field itself valid while breaking its registry
            // association.
            transport->set_epoch(transport->epoch() - 1);
            capture(pong());
        }
    );
    const auto invalid = await(wrong);
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(bytes(directory / "authority.wal"), original);
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, before->revision);
    EXPECT_EQ(authority->snapshot()->roomImages.size(), 1000U);
    EXPECT_EQ(bytes(directory / "authority.wal"), original);
}

class TypedRoomIngressTest : public LobbyAuthorityTest
{
protected:
    using IngressResult = std::
        expected<Authority::IngressCommit, Authority::Error>;
    struct PendingIngress
    {
        std::shared_ptr<std::optional<IngressResult>> result;
        Authority::Cancellation cancel;
    };
    RoomIdentity match()
    {
        const auto id = LobbyAuthorityTest::match();
        call(
            [](auto& work, auto capture)
            {
                for (auto& transport :
                     *work.meta.mutable_transports())
                    transport.set_lease_deadline_nanos(
                        std::chrono::duration_cast<
                            std::chrono::nanoseconds>(
                            work.now.time_since_epoch() + 1s
                        )
                            .count()
                    );
                capture(pong());
            }
        );
        return id;
    }
    Authority::RoomIngress
    ingress(RoomIdentity id, std::uint64_t player = 7)
    {
        Authority::RoomIngress value;
        value.kind = Authority::RoomIngress::Kind::Ready;
        value.actorIncarnation = id.incarnation;
        value.ready = true;
        value.transportLease = 30s;
        const auto snapshot = authority->snapshot();
        for (const auto& transport : snapshot->meta.transports())
            if (transport.player_id() == player)
            {
                value.gatewayInstance = transport.gateway_instance();
                value.externalConnection = transport.connection_id();
                value.player = player;
                value.sessionEpoch = transport.epoch();
            }
        for (const auto& entry : snapshot->core.registry.entries)
            if (entry.snapshot.playerId.value() == player)
                value.membershipEpoch = entry.snapshot.roomEpoch;
        return value;
    }
    PendingIngress enqueue(
        Authority::RoomIngress value,
        std::shared_ptr<const std::atomic<int>> external = {}
    )
    {
        PendingIngress pending{
            std::make_shared<std::optional<IngressResult>>(),
            {}};
        auto accepted = authority->submitIngress(
            std::move(value),
            Authority::Clock::now() + 3s,
            [result = pending.result](IngressResult value)
            { result->emplace(std::move(value)); },
            std::move(external)
        );
        if (!accepted)
            throw std::runtime_error(
                "typed ingress fixture admission failed"
            );
        pending.cancel = std::move(*accepted);
        return pending;
    }
    IngressResult awaitIngress(PendingIngress& pending)
    {
        if (!until([&] { return pending.result->has_value(); }))
            throw std::runtime_error(
                "typed ingress completion missing"
            );
        return std::move(**pending.result);
    }
    std::int64_t lease(
        const Authority::Snapshot& snapshot, std::uint64_t player = 7
    )
    {
        for (const auto& transport : snapshot.meta.transports())
            if (transport.player_id() == player)
                return transport.lease_deadline_nanos();
        throw std::runtime_error("typed ingress transport missing");
    }
};

TEST_F(TypedRoomIngressTest, AggregateTimingsRemainDisabledByDefault)
{
    ASSERT_FALSE(config.observeTimings);
    open();
    const auto id = match();
    auto pending = enqueue(ingress(id));
    authority->requestTick();
    ASSERT_TRUE(awaitIngress(pending));
    const auto timing = authority->stats().timing;
    EXPECT_FALSE(timing.enabled);
    for (const auto& job : timing.jobs)
    {
        EXPECT_EQ(job.queuedToSelected.count, 0u);
        EXPECT_EQ(job.cancelledOrExpired, 0u);
    }
    for (const auto& batch : timing.batches)
    {
        EXPECT_EQ(batch.build.count, 0u);
        EXPECT_EQ(batch.journalRoundTrip.count, 0u);
        EXPECT_EQ(batch.publication.count, 0u);
        EXPECT_EQ(batch.callbacks.count, 0u);
        EXPECT_EQ(batch.withApplies, 0u);
        EXPECT_EQ(batch.withCutoffs, 0u);
        EXPECT_EQ(batch.withMaintenance, 0u);
    }
}

TEST_F(
    TypedRoomIngressTest,
    AggregateTimingsSeparateReadyIntakeFromItsDurableApply
)
{
    config.observeTimings = true;
    open();
    const auto id = match();
    const auto readyIndex = static_cast<std::size_t>(
        Authority::TimingJob::Ready
    );
    const auto ingressIndex = static_cast<std::size_t>(
        Authority::TimingBatch::RoomIngress
    );
    const auto builderIndex = static_cast<std::size_t>(
        Authority::TimingBatch::RoomBuilder
    );
    const auto before = authority->stats();
    ASSERT_TRUE(before.timing.enabled);
    const auto original = authority->snapshot();
    holdWal();
    auto pending = enqueue(ingress(id));
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    const auto held = authority->stats().timing;
    EXPECT_EQ(
        held.jobs[readyIndex].queuedToSelected.count,
        before.timing.jobs[readyIndex].queuedToSelected.count + 1
    );
    EXPECT_EQ(
        held.batches[ingressIndex].build.count,
        before.timing.batches[ingressIndex].build.count
    );
    EXPECT_EQ(
        held.batches[ingressIndex].journalRoundTrip.count,
        before.timing.batches[ingressIndex].journalRoundTrip.count
    );
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), original);
    unblockSync();
    const auto received = awaitIngress(pending);
    ASSERT_TRUE(received);
    ASSERT_TRUE(received->receipt);
    ASSERT_TRUE(until(
        [&]
        {
            return authority->stats()
                       .timing.batches[ingressIndex]
                       .callbacks.count ==
                   before.timing.batches[ingressIndex]
                           .callbacks.count +
                       1;
        }
    ));
    const auto intake = authority->stats().timing;
    const auto& priorIngress = before.timing.batches[ingressIndex];
    const auto& ingressTiming = intake.batches[ingressIndex];
    EXPECT_EQ(
        ingressTiming.build.count,
        priorIngress.build.count + 1
    );
    EXPECT_EQ(
        ingressTiming.journalRoundTrip.count,
        priorIngress.journalRoundTrip.count + 1
    );
    EXPECT_EQ(
        ingressTiming.publication.count,
        priorIngress.publication.count + 1
    );
    EXPECT_EQ(
        ingressTiming.callbacks.count,
        priorIngress.callbacks.count + 1
    );
    EXPECT_EQ(
        ingressTiming.withMaintenance,
        priorIngress.withMaintenance + 1
    );
    EXPECT_EQ(
        ingressTiming.withCutoffs,
        priorIngress.withCutoffs + 1
    );
    EXPECT_EQ(ingressTiming.withApplies, priorIngress.withApplies);
    const auto key = std::to_string(received->receipt->sequence);
    EXPECT_FALSE(received->commit.committed->directory->find(id)
                     ->receipts.at(key)
                     .applied);

    // A durable ingress callback ends before the Service's
    // independent receipt wait. The actual Worker proposal is a
    // different batch.
    const auto apply = prepareAcceptedCutoff(id);
    Pending applied{std::make_shared<std::optional<Result>>(), {}};
    holdWal();
    auto accepted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [apply](const auto&, auto, auto) {
            return Authority::RoomDelta{{apply}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = applied.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(accepted);
    applied.cancel = std::move(*accepted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(
        authority->stats()
            .timing.batches[builderIndex]
            .callbacks.count,
        intake.batches[builderIndex].callbacks.count
    );
    EXPECT_FALSE(applied.result->has_value());
    unblockSync();
    const auto committed = await(applied);
    ASSERT_TRUE(committed);
    ASSERT_TRUE(until(
        [&]
        {
            return authority->stats()
                       .timing.batches[builderIndex]
                       .callbacks.count ==
                   intake.batches[builderIndex].callbacks.count + 1;
        }
    ));
    const auto final = authority->stats().timing;
    const auto& priorBuilder = intake.batches[builderIndex];
    const auto& builder = final.batches[builderIndex];
    EXPECT_EQ(builder.build.count, priorBuilder.build.count + 1);
    EXPECT_EQ(
        builder.journalRoundTrip.count,
        priorBuilder.journalRoundTrip.count + 1
    );
    EXPECT_EQ(
        builder.publication.count,
        priorBuilder.publication.count + 1
    );
    EXPECT_EQ(
        builder.callbacks.count,
        priorBuilder.callbacks.count + 1
    );
    EXPECT_EQ(builder.withApplies, priorBuilder.withApplies + 1);
    EXPECT_EQ(
        final.jobs[readyIndex].queuedToSelected.count,
        intake.jobs[readyIndex].queuedToSelected.count
    );
    EXPECT_EQ(
        final.batches[ingressIndex].callbacks.count,
        ingressTiming.callbacks.count
    );
    EXPECT_TRUE(committed->committed->directory->find(id)
                    ->receipts.at(key)
                    .applied);
}

TEST_F(
    TypedRoomIngressTest,
    ReceiptAndLeaseWaitForPhysicalWalDespiteCancelAndStop
)
{
    open();
    const auto id = match();
    const auto before = authority->snapshot();
    const auto originalLease = lease(*before);
    const auto originalNext = before->directory->find(id)
                                  ->nextSequence;
    holdWal();
    auto pending = enqueue(ingress(id));
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(lease(*authority->snapshot()), originalLease);
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->nextSequence,
        originalNext
    );
    pending.cancel();
    authority->stop();
    EXPECT_FALSE(authority->stats().stopped);
    unblockSync();
    auto committed = awaitIngress(pending);
    ASSERT_TRUE(committed);
    ASSERT_TRUE(committed->commit.reply);
    ASSERT_TRUE(committed->receipt);
    EXPECT_EQ(committed->receipt->room, id);
    const auto durable = committed->commit.committed;
    EXPECT_GT(lease(*durable), originalLease);
    const auto* route = durable->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_TRUE(route->receipts.contains(
        std::to_string(committed->receipt->sequence)
    ));
    EXPECT_EQ(lease(*before), originalLease);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_TRUE(authority->stats().journal.closed);
    EXPECT_EQ(authority->stats().pending, 0u);
    const auto revision = durable->revision;
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, revision);
    EXPECT_EQ(lease(*authority->snapshot()), lease(*durable));
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->nextSequence,
        route->nextSequence
    );
}

TEST_F(
    TypedRoomIngressTest,
    OnePulseMaintainsFirstBatchThenSharesOnlyImmutableCore
)
{
    config.directoryLimits.maxCommands = 4;
    open();
    const auto id = match();
    auto before = authority->snapshot();
    const auto oldCore = encodeCoreCheckpoint(before->core).value();
    const auto oldMeta = before->meta.SerializeAsString();
    milliseconds += 1;
    auto warmA = enqueue(ingress(id, 7));
    auto warmB = enqueue(ingress(id, 8));
    auto input = ingress(id);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    auto first = enqueue(input);
    auto second = enqueue(input);
    authority->requestTick();
    auto maintained = awaitIngress(warmA);
    auto sameMaintenance = awaitIngress(warmB);
    auto a = awaitIngress(first), b = awaitIngress(second);
    ASSERT_TRUE(maintained);
    ASSERT_TRUE(sameMaintenance);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(b->receipt);
    EXPECT_EQ(
        maintained->commit.committed,
        sameMaintenance->commit.committed
    );
    EXPECT_NE(&maintained->commit.committed->core, &before->core);
    ASSERT_TRUE(maintained->commit.committed->core.queue.lastNow);
    EXPECT_EQ(
        *maintained->commit.committed->core.queue.lastNow,
        config.now()
    );
    EXPECT_EQ(
        &a->commit.committed->core,
        &maintained->commit.committed->core
    );
    EXPECT_EQ(a->commit.committed, b->commit.committed);
    EXPECT_NE(
        &a->commit.committed->meta,
        &maintained->commit.committed->meta
    );
    EXPECT_EQ(b->receipt->sequence, a->receipt->sequence + 1);
    EXPECT_EQ(encodeCoreCheckpoint(before->core).value(), oldCore);
    EXPECT_EQ(before->meta.SerializeAsString(), oldMeta);
    const auto latest = b->commit.committed;
    const auto latestCore = encodeCoreCheckpoint(latest->core)
                                .value();
    const auto latestMeta = latest->meta.SerializeAsString();
    for (const auto sequence :
         {a->receipt->sequence, b->receipt->sequence})
    {
        const auto& inbox = latest->directory->find(id)->inbox;
        const auto found = std::find_if(
            inbox.begin(),
            inbox.end(),
            [&](const auto& entry)
            { return entry.sequence == sequence; }
        );
        ASSERT_NE(found, inbox.end());
        const auto command = service::room::wire::decodeCommand(
            found->operation.payload
        );
        ASSERT_TRUE(command);
        EXPECT_EQ(command->sequence, 1u);
    }
    std::weak_ptr<const Authority::Snapshot>
        obsolete = maintained->commit.committed;
    maintained = std::unexpected(Authority::Error::Cancelled);
    sameMaintenance = std::unexpected(Authority::Error::Cancelled);
    warmA.result->reset();
    warmB.result->reset();
    before.reset();
    EXPECT_TRUE(obsolete.expired());
    login(9);
    const auto changed = authority->snapshot();
    EXPECT_NE(&changed->core, &latest->core);
    EXPECT_EQ(changed->core.registry.entries.size(), 3u);
    EXPECT_EQ(latest->core.registry.entries.size(), 2u);
    EXPECT_EQ(encodeCoreCheckpoint(latest->core).value(), latestCore);
    EXPECT_EQ(latest->meta.SerializeAsString(), latestMeta);
    EXPECT_TRUE(latest->directory->find(id)->receipts.contains(
        std::to_string(b->receipt->sequence)
    ));
}

TEST_F(
    TypedRoomIngressTest,
    SameRoomBatchRetainsDistinctOrderedReceiptsForDuplicateInput
)
{
    config.directoryLimits.maxInbox = 4;
    open();
    const auto id = match();
    ready(id);
    auto value = ingress(id);
    value.kind = Authority::RoomIngress::Kind::Input;
    value.sequence = 1;
    value.dx = 1;
    auto first = enqueue(value);
    auto duplicate = enqueue(value);
    value.sequence = 2;
    auto second = enqueue(value);
    value.sequence = 3;
    auto noCutoffSpace = enqueue(value);
    authority->requestTick();
    auto a = awaitIngress(first),
         duplicateResult = awaitIngress(duplicate),
         b = awaitIngress(second);
    ASSERT_TRUE(a);
    ASSERT_TRUE(duplicateResult);
    ASSERT_TRUE(b);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(duplicateResult->receipt);
    ASSERT_TRUE(b->receipt);
    EXPECT_EQ(
        duplicateResult->receipt->sequence,
        a->receipt->sequence + 1
    );
    EXPECT_EQ(b->receipt->sequence, a->receipt->sequence + 2);
    auto capacity = awaitIngress(noCutoffSpace);
    ASSERT_TRUE(capacity);
    ASSERT_FALSE(capacity->commit.reply);
    EXPECT_EQ(
        capacity->commit.reply.error(),
        arena::protocol::ERR_UNAVAILABLE
    );
    EXPECT_FALSE(capacity->receipt);
    const auto snapshot = authority->snapshot();
    const auto* route = snapshot->directory->find(id);
    ASSERT_TRUE(route);
    for (const auto sequence :
         {a->receipt->sequence,
          duplicateResult->receipt->sequence,
          b->receipt->sequence})
    {
        const auto found = std::find_if(
            route->inbox.begin(),
            route->inbox.end(),
            [&](const auto& entry)
            { return entry.sequence == sequence; }
        );
        ASSERT_NE(found, route->inbox.end());
        const auto command = service::room::wire::decodeCommand(
            found->operation.payload
        );
        ASSERT_TRUE(command);
        EXPECT_EQ(
            command->sequence,
            sequence == b->receipt->sequence ? 2u : 1u
        );
    }
    EXPECT_LE(route->inbox.size(), config.directoryLimits.maxInbox);
}

TEST_F(
    TypedRoomIngressTest,
    InvalidPayloadRenewsLeaseButWrongEpochDoesNot
)
{
    open();
    const auto id = match();
    const auto before = authority->snapshot();
    auto invalid = ingress(id);
    invalid.kind = Authority::RoomIngress::Kind::Input;
    invalid.sequence = 1;
    invalid.dx = 2;
    auto first = enqueue(invalid);
    authority->requestTick();
    auto result = awaitIngress(first);
    ASSERT_TRUE(result);
    ASSERT_FALSE(result->commit.reply);
    EXPECT_EQ(
        result->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(result->receipt);
    EXPECT_GT(lease(*result->commit.committed), lease(*before));
    const auto renewed = lease(*result->commit.committed);
    auto wrongEpoch = ingress(id);
    ++wrongEpoch.sessionEpoch;
    wrongEpoch.transportLease = 30s;
    auto second = enqueue(wrongEpoch);
    authority->requestTick();
    auto denied = awaitIngress(second);
    ASSERT_TRUE(denied);
    ASSERT_FALSE(denied->commit.reply);
    EXPECT_EQ(
        denied->commit.reply.error(),
        arena::protocol::ERR_UNAUTHENTICATED
    );
    EXPECT_FALSE(denied->receipt);
    EXPECT_EQ(lease(*denied->commit.committed), renewed);
}

TEST_F(
    TypedRoomIngressTest,
    QueuedCancellationAndExternalTimeoutDoNotRenewLease
)
{
    open();
    const auto id = match();
    const auto before = authority->snapshot();
    auto cancelled = enqueue(ingress(id));
    cancelled.cancel();
    auto token = std::make_shared<std::atomic<int>>(1);
    auto timedOut = enqueue(ingress(id), token);
    PendingIngress expired{
        std::make_shared<std::optional<IngressResult>>(),
        {}};
    const auto accepted = authority->submitIngress(
        ingress(id),
        Authority::Clock::now() - 1ns,
        [result = expired.result](IngressResult value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(accepted);
    authority->requestTick();
    const auto a = awaitIngress(cancelled),
               b = awaitIngress(timedOut);
    ASSERT_FALSE(a);
    EXPECT_EQ(a.error(), Authority::Error::Cancelled);
    ASSERT_TRUE(b);
    ASSERT_FALSE(b->commit.reply);
    EXPECT_EQ(b->commit.reply.error(), arena::protocol::ERR_TIMEOUT);
    EXPECT_FALSE(b->receipt);
    EXPECT_EQ(lease(*b->commit.committed), lease(*before));
    const auto deadline = awaitIngress(expired);
    ASSERT_FALSE(deadline);
    EXPECT_EQ(deadline.error(), Authority::Error::Cancelled);
}

TEST_F(
    TypedRoomIngressTest,
    ExpiredTransportCanRenewBeforeFullMaintenancePrunesIt
)
{
    open();
    const auto id = match();
    call(
        [](auto& work, auto capture)
        {
            for (auto& transport : *work.meta.mutable_transports())
                transport.set_lease_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch()
                    )
                        .count() +
                    1'000'000
                );
            capture(pong());
        }
    );
    milliseconds += 2;
    const auto before = authority->snapshot();
    auto pending = enqueue(ingress(id));
    authority->requestTick();
    auto result = awaitIngress(pending);
    ASSERT_TRUE(result);
    ASSERT_TRUE(result->commit.reply);
    ASSERT_TRUE(result->receipt);
    EXPECT_GT(lease(*result->commit.committed), lease(*before));
    EXPECT_NE(&result->commit.committed->core, &before->core);
    EXPECT_EQ(
        result->commit.committed->core.registry.entries.front()
            .snapshot.presence,
        Presence::Online
    );
}

TEST_F(
    TypedRoomIngressTest,
    AdmissionRemainsBoundedAndStoppedQueueDoesNotPublish
)
{
    config.maxRoomPending = 2;
    open();
    const auto id = match();
    const auto before = authority->snapshot();
    const auto originalStats = authority->stats();
    unsigned invalidCallbacks = 0;
    for (const auto duration :
         {-1ms, 99ms, 30001ms, std::chrono::milliseconds::max()})
    {
        auto invalid = ingress(id);
        invalid.transportLease = duration;
        const auto refused = authority->submitIngress(
            std::move(invalid),
            Authority::Clock::now() + 3s,
            [&](IngressResult) { ++invalidCallbacks; }
        );
        ASSERT_FALSE(refused);
        EXPECT_EQ(refused.error(), Authority::Error::InvalidState);
    }
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(authority->stats().pending, originalStats.pending);
    EXPECT_EQ(authority->stats().rejected, originalStats.rejected);
    EXPECT_EQ(invalidCallbacks, 0u);
    auto first = enqueue(ingress(id));
    auto second = enqueue(ingress(id, 8));
    unsigned rejectedCallbacks = 0;
    auto rejected = authority->submitIngress(
        ingress(id),
        Authority::Clock::now() + 3s,
        [&](IngressResult) { ++rejectedCallbacks; }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::Capacity);
    EXPECT_LE(authority->stats().pending, 2u);
    authority->stop();
    auto a = awaitIngress(first), b = awaitIngress(second);
    ASSERT_FALSE(a);
    ASSERT_FALSE(b);
    EXPECT_EQ(a.error(), Authority::Error::Cancelled);
    EXPECT_EQ(b.error(), Authority::Error::Cancelled);
    ASSERT_TRUE(until([&] { return authority->stats().stopped; }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(rejectedCallbacks, 0u);
    EXPECT_EQ(authority->stats().pending, 0u);
    EXPECT_TRUE(authority->stats().journal.closed);
}

TEST_F(
    TypedRoomIngressTest,
    FailedFastBatchDiscardsItsSuccessfulPrefixBeforeFullReplay
)
{
    config.directoryLimits.maxCommands = 4;
    open();
    const auto id = match();
    milliseconds += 1;
    auto warmA = enqueue(ingress(id, 7));
    auto warmB = enqueue(ingress(id, 8));
    auto valid = ingress(id, 7);
    valid.kind = Authority::RoomIngress::Kind::Input;
    valid.sequence = 1;
    valid.dx = 1;
    valid.transportLease = 25s;
    auto invalid = ingress(id, 8);
    invalid.kind = Authority::RoomIngress::Kind::Input;
    invalid.sequence = 1;
    invalid.dx = 1;
    ++invalid.sessionEpoch;
    invalid.transportLease = 20s;
    auto good = enqueue(valid), bad = enqueue(invalid);
    authority->requestTick();
    const auto maintained = awaitIngress(warmA),
               peer = awaitIngress(warmB);
    const auto accepted = awaitIngress(good),
               rejected = awaitIngress(bad);
    ASSERT_TRUE(maintained);
    ASSERT_TRUE(peer);
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(rejected);
    ASSERT_TRUE(accepted->commit.reply);
    ASSERT_TRUE(accepted->receipt);
    ASSERT_FALSE(rejected->commit.reply);
    EXPECT_EQ(
        rejected->commit.reply.error(),
        arena::protocol::ERR_UNAUTHENTICATED
    );
    EXPECT_FALSE(rejected->receipt);
    const auto first = maintained->commit.committed;
    const auto after = accepted->commit.committed;
    ASSERT_EQ(peer->commit.committed, first);
    ASSERT_EQ(rejected->commit.committed, after);
    EXPECT_NE(&after->core, &first->core);
    EXPECT_EQ(after->revision, first->revision + 1);
    const auto* original = first->directory->find(id);
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(original);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->nextSequence, original->nextSequence + 1);
    EXPECT_EQ(route->receipts.size(), original->receipts.size() + 1);
    const auto sequence = accepted->receipt->sequence;
    EXPECT_EQ(sequence, original->nextSequence);
    EXPECT_EQ(
        std::count_if(
            route->inbox.begin(),
            route->inbox.end(),
            [&](const auto& entry)
            { return entry.sequence == sequence; }
        ),
        1
    );
    const auto deadline = [&](auto duration)
    {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                   config.now().time_since_epoch() + duration
        )
            .count();
    };
    EXPECT_EQ(lease(*after, 7), deadline(25s));
    EXPECT_EQ(lease(*after, 8), deadline(30s));
    EXPECT_EQ(lease(*first, 7), deadline(30s));
    EXPECT_EQ(lease(*first, 8), deadline(30s));
    EXPECT_EQ(original->nextSequence, sequence);
    EXPECT_FALSE(original->receipts.contains(std::to_string(sequence))
    );
}

TEST_F(
    TypedRoomIngressTest,
    AuthorizedBusinessErrorPreservesFastPrefixAndSuffix
)
{
    config.directoryLimits.maxCommands = 6;
    open();
    const auto id = match();
    milliseconds += 1;
    auto warmA = enqueue(ingress(id, 7));
    auto warmB = enqueue(ingress(id, 8));
    auto warmC = enqueue(ingress(id, 7));
    auto input = ingress(id, 7);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 25s;
    auto malformed = ingress(id, 8);
    malformed.kind = Authority::RoomIngress::Kind::Input;
    malformed.sequence = 1;
    malformed.dx = 2;
    malformed.transportLease = 20s;
    auto prefix = enqueue(input);
    auto error = enqueue(malformed);
    input.sequence = 2;
    input.transportLease = 15s;
    auto suffix = enqueue(input);
    authority->requestTick();
    const auto a = awaitIngress(warmA), b = awaitIngress(warmB),
               c = awaitIngress(warmC);
    const auto first = awaitIngress(prefix),
               failed = awaitIngress(error),
               last = awaitIngress(suffix);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(c);
    ASSERT_TRUE(first);
    ASSERT_TRUE(failed);
    ASSERT_TRUE(last);
    ASSERT_TRUE(first->commit.reply);
    ASSERT_TRUE(last->commit.reply);
    ASSERT_TRUE(first->receipt);
    ASSERT_TRUE(last->receipt);
    ASSERT_FALSE(failed->commit.reply);
    EXPECT_EQ(
        failed->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(failed->receipt);
    const auto before = a->commit.committed;
    const auto after = first->commit.committed;
    ASSERT_EQ(b->commit.committed, before);
    ASSERT_EQ(c->commit.committed, before);
    ASSERT_EQ(failed->commit.committed, after);
    ASSERT_EQ(last->commit.committed, after);
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_NE(&after->meta, &before->meta);
    const auto* oldRoute = before->directory->find(id);
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(oldRoute);
    ASSERT_TRUE(route);
    EXPECT_EQ(first->receipt->sequence, oldRoute->nextSequence);
    EXPECT_EQ(last->receipt->sequence, first->receipt->sequence + 1);
    EXPECT_EQ(route->nextSequence, oldRoute->nextSequence + 2);
    EXPECT_EQ(route->receipts.size(), oldRoute->receipts.size() + 2);
    for (const auto& receipt : {first->receipt, last->receipt})
    {
        const auto found = std::find_if(
            route->inbox.begin(),
            route->inbox.end(),
            [&](const auto& entry)
            { return entry.sequence == receipt->sequence; }
        );
        ASSERT_NE(found, route->inbox.end());
        EXPECT_EQ(
            std::count_if(
                route->inbox.begin(),
                route->inbox.end(),
                [&](const auto& entry)
                { return entry.sequence == receipt->sequence; }
            ),
            1
        );
        const auto command = service::room::wire::decodeCommand(
            found->operation.payload
        );
        ASSERT_TRUE(command);
        EXPECT_EQ(
            command->sequence,
            receipt->sequence == first->receipt->sequence ? 1u : 2u
        );
    }
    const auto deadline = [&](auto duration)
    {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                   config.now().time_since_epoch() + duration
        )
            .count();
    };
    EXPECT_EQ(lease(*after, 7), deadline(15s));
    EXPECT_EQ(lease(*after, 8), deadline(20s));
    EXPECT_EQ(lease(*before, 7), deadline(30s));
    EXPECT_EQ(lease(*before, 8), deadline(30s));
    EXPECT_FALSE(oldRoute->receipts.contains(
        std::to_string(first->receipt->sequence)
    ));
    EXPECT_FALSE(oldRoute->receipts.contains(
        std::to_string(last->receipt->sequence)
    ));
}

TEST_F(
    TypedRoomIngressTest,
    ErrorOnlyFastMetadataWaitsForRealWalAndRecovers
)
{
    config.directoryLimits.maxCommands = 2;
    open();
    const auto id = match();
    milliseconds += 1;
    syncHeld = false;
    // A failed assertion destroys this owner before fixture teardown
    // pumps callbacks.
    const auto armLifetime = std::make_shared<int>(0);
    PendingIngress warm{
        std::make_shared<std::optional<IngressResult>>(),
        {}};
    const auto accepted = authority->submitIngress(
        ingress(id),
        Authority::Clock::now() + 3s,
        [this,
         result = warm.result,
         arm = std::weak_ptr<int>(armLifetime)](IngressResult value)
        {
            const bool committed = bool(value);
            result->emplace(std::move(value));
            if (committed && !arm.expired())
                holdWal();
        }
    );
    ASSERT_TRUE(accepted);
    auto malformed = ingress(id);
    malformed.kind = Authority::RoomIngress::Kind::Input;
    malformed.sequence = 1;
    malformed.dx = 2;
    malformed.transportLease = 20s;
    auto pending = enqueue(malformed);
    authority->requestTick();
    ASSERT_TRUE(until(
        [&] { return warm.result->has_value() && syncHeld.load(); }
    ));
    ASSERT_TRUE(warm.result->has_value());
    ASSERT_TRUE(**warm.result);
    const auto before = (**warm.result)->commit.committed;
    const auto originalMeta = before->meta.SerializeAsString();
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(lease(*authority->snapshot()), lease(*before));
    unblockSync();
    const auto result = awaitIngress(pending);
    ASSERT_TRUE(result);
    ASSERT_FALSE(result->commit.reply);
    EXPECT_EQ(
        result->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(result->receipt);
    const auto after = result->commit.committed;
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_NE(&after->meta, &before->meta);
    EXPECT_EQ(
        after->directory->find(id)->nextSequence,
        before->directory->find(id)->nextSequence
    );
    EXPECT_EQ(
        lease(*after),
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.now().time_since_epoch() + 20s
        )
            .count()
    );
    EXPECT_EQ(before->meta.SerializeAsString(), originalMeta);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_TRUE(keys.contains("authority/meta"));
    EXPECT_FALSE(keys.contains("authority/core"));
    const auto revision = after->revision;
    const auto encodedCore = encodeCoreCheckpoint(after->core)
                                 .value();
    const auto metadata = after->meta.SerializeAsString();
    close();
    open();
    EXPECT_EQ(authority->snapshot()->revision, revision);
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core).value(),
        encodedCore
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        metadata
    );
}

TEST_F(
    TypedRoomIngressTest,
    FastCapacityErrorPreservesCutoffSpaceAndExactLease
)
{
    config.directoryLimits.maxCommands = 4;
    config.directoryLimits.maxInbox = 4;
    open();
    const auto id = match();
    milliseconds += 1;
    auto warmA = enqueue(ingress(id, 7));
    auto malformedWarm = ingress(id, 8);
    malformedWarm.actorIncarnation = 0;
    auto warmB = enqueue(malformedWarm);
    auto input = ingress(id, 7);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 25s;
    auto prefix = enqueue(input);
    input.sequence = 2;
    input.transportLease = 20s;
    auto capacity = enqueue(input);
    authority->requestTick();
    const auto a = awaitIngress(warmA), b = awaitIngress(warmB);
    const auto first = awaitIngress(prefix),
               failed = awaitIngress(capacity);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_FALSE(b->commit.reply);
    EXPECT_EQ(
        b->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(b->receipt);
    ASSERT_TRUE(first);
    ASSERT_TRUE(failed);
    ASSERT_TRUE(first->commit.reply);
    ASSERT_TRUE(first->receipt);
    ASSERT_FALSE(failed->commit.reply);
    EXPECT_EQ(
        failed->commit.reply.error(),
        arena::protocol::ERR_UNAVAILABLE
    );
    EXPECT_FALSE(failed->receipt);
    const auto before = a->commit.committed;
    const auto after = failed->commit.committed;
    ASSERT_EQ(b->commit.committed, before);
    ASSERT_EQ(first->commit.committed, after);
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_NE(&after->meta, &before->meta);
    const auto* oldRoute = before->directory->find(id);
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(oldRoute);
    ASSERT_TRUE(route);
    EXPECT_EQ(route->nextSequence, oldRoute->nextSequence + 1);
    EXPECT_EQ(route->receipts.size(), oldRoute->receipts.size() + 1);
    EXPECT_LT(route->inbox.size(), config.directoryLimits.maxInbox);
    EXPECT_EQ(
        lease(*after),
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.now().time_since_epoch() + 20s
        )
            .count()
    );
    EXPECT_GT(lease(*before), lease(*after));
    EXPECT_FALSE(oldRoute->receipts.contains(
        std::to_string(first->receipt->sequence)
    ));
}

class PendingControlMaintenanceTest : public LobbyAuthorityTest
{
protected:
    void
    verifyControlBeforeMaintenance(bool prune, bool expiredTransport)
    {
        open();
        const auto id = match();
        ready(id);
        if (prune && !expiredTransport)
            milliseconds = 11001;
        authority->requestTick();
        ASSERT_TRUE(until(
            [&]
            {
                const auto* route = authority->snapshot()
                                        ->directory->find(id);
                return std::any_of(
                    route->inbox.begin(),
                    route->inbox.end(),
                    [](const auto& entry) {
                        return entry.operation.kind ==
                               RoomIngressKind::Tick;
                    }
                );
            }
        ));
        const auto apply = prepareAcceptedCutoff(id);
        const auto firstTime = milliseconds.load() + 50;
        const auto controlTime = firstTime + 50;
        const auto finalTime = controlTime + 2;
        call(
            [&](auto& work, auto capture)
            {
                const auto& entry = work.base->core.registry.entries
                                        .front();
                auto* receipt = work.meta.add_receipts();
                receipt->set_key("future-control-maintenance");
                receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST
                );
                receipt->set_request_fingerprint(std::string(32, 'f')
                );
                receipt->set_player_id(entry.snapshot.playerId.value()
                );
                receipt->set_session_id(
                    entry.snapshot.sessionId.value()
                );
                receipt->set_epoch(entry.snapshot.epoch);
                receipt->set_expires_nanos(
                    (controlTime + 1) * 1'000'000
                );
                receipt->set_reply(pong().SerializeAsString());
                if (expiredTransport)
                    work.meta.mutable_transports(0)
                        ->set_lease_deadline_nanos(
                            controlTime * 1'000'000
                        );
                capture(pong());
            }
        );
        const auto original = authority->snapshot();
        const auto originalImage = original->roomImages.at(id);
        const auto armLifetime = std::make_shared<int>(0);
        const auto
            controlKeys = std::make_shared<std::set<std::string>>();
        Pending data{std::make_shared<std::optional<Result>>(), {}};
        Pending control{
            std::make_shared<std::optional<Result>>(),
            {}};
        milliseconds = firstTime;
        holdWal();
        auto admitted = authority->submit(
            [](auto&, auto capture) { capture(pong()); },
            Authority::Clock::now() + 3s,
            [this,
             result = data.result,
             arm = std::weak_ptr<int>(armLifetime)](Result value)
            {
                const bool committed = bool(value);
                result->emplace(std::move(value));
                if (committed && !arm.expired())
                    holdWal();
            },
            true
        );
        ASSERT_TRUE(admitted);
        authority->requestTick();
        ASSERT_TRUE(until([] { return syncHeld.load(); }));
        EXPECT_FALSE(data.result->has_value());
        EXPECT_EQ(authority->snapshot(), original);
        milliseconds = controlTime;
        authority->requestTick();
        auto accepted = authority->submitRooms(
            {1, config.journal.maxRecordBytes},
            [id, apply, prune](const auto&, auto, auto)
            {
                std::vector<RoomDirectoryCommand> commands;
                if (prune)
                    commands.emplace_back(RoomPruneReceipts{id});
                else
                    commands.emplace_back(apply);
                return Authority::RoomDelta{
                    std::move(commands),
                    pong()};
            },
            Authority::Clock::now() + 3s,
            [this,
             result = control.result,
             controlKeys,
             finalTime,
             arm = std::weak_ptr<int>(armLifetime)](Result value)
            {
                const bool committed = bool(value);
                result->emplace(std::move(value));
                if (committed && !arm.expired())
                {
                    *controlKeys = lastWalKeys(
                        directory / "authority.wal"
                    );
                    milliseconds = finalTime;
                    holdWal();
                }
            }
        );
        ASSERT_TRUE(accepted);
        unblockSync();
        ASSERT_TRUE(until(
            [&]
            { return data.result->has_value() && syncHeld.load(); }
        ));
        ASSERT_TRUE(**data.result);
        const auto first = (**data.result)->committed;
        ASSERT_TRUE(first->core.queue.lastNow);
        EXPECT_EQ(
            *first->core.queue.lastNow,
            Authority::Clock::time_point{} +
                std::chrono::milliseconds(firstTime)
        );
        EXPECT_FALSE(control.result->has_value());
        EXPECT_EQ(authority->snapshot(), first);
        EXPECT_EQ(first->roomImages.at(id), originalImage);
        const auto firstMeta = first->meta.SerializeAsString();
        const auto firstCore = encodeCoreCheckpoint(first->core)
                                   .value();
        const auto receiptCount = first->directory->find(id)
                                      ->receipts.size();
        unblockSync();
        ASSERT_TRUE(until(
            [&]
            { return control.result->has_value() && syncHeld.load(); }
        ));
        ASSERT_TRUE(**control.result);
        const auto controlled = (**control.result)->committed;
        EXPECT_EQ(authority->snapshot(), controlled);
        if (expiredTransport)
        {
            EXPECT_NE(&controlled->core, &first->core);
            EXPECT_FALSE(controlKeys->contains("authority/core"));
        }
        else
        {
            EXPECT_EQ(&controlled->core, &first->core);
            EXPECT_EQ(&controlled->meta, &first->meta);
            EXPECT_FALSE(controlKeys->contains("authority/core"));
            EXPECT_FALSE(controlKeys->contains("authority/meta"));
        }
        EXPECT_EQ(controlled->meta.SerializeAsString(), firstMeta);
        EXPECT_EQ(
            encodeCoreCheckpoint(controlled->core).value(),
            firstCore
        );
        EXPECT_EQ(
            controlled->core.queue.search,
            first->core.queue.search
        );
        EXPECT_EQ(
            controlled->core.queue.lastNow,
            first->core.queue.lastNow
        );
        ASSERT_EQ(controlled->meta.receipts_size(), 1);
        EXPECT_EQ(
            controlled->meta.receipts(0).key(),
            "future-control-maintenance"
        );
        if (!prune)
        {
            EXPECT_NE(controlled->roomImages.at(id), originalImage);
            EXPECT_EQ(
                controlled->directory->find(id)->image.cursor,
                apply.image.cursor
            );
            EXPECT_EQ(first->roomImages.at(id), originalImage);
        }
        else if (!expiredTransport)
            EXPECT_LT(
                controlled->directory->find(id)->receipts.size(),
                receiptCount
            );
        EXPECT_TRUE(std::any_of(
            controlKeys->begin(),
            controlKeys->end(),
            [](const auto& key)
            { return key.starts_with("room-directory/"); }
        ));
        const auto controlledRevision = controlled->revision;
        unblockSync();
        ASSERT_TRUE(until(
            [&]
            {
                const auto current = authority->snapshot();
                return current->revision > controlledRevision &&
                       current->core.queue.lastNow &&
                       *current->core.queue.lastNow ==
                           Authority::Clock::time_point{} +
                               std::chrono::milliseconds(finalTime);
            }
        ));
        const auto maintained = authority->snapshot();
        EXPECT_NE(&maintained->core, &controlled->core);
        EXPECT_EQ(maintained->revision, controlledRevision + 1);
        EXPECT_EQ(maintained->meta.receipts_size(), 0);
        EXPECT_EQ(controlled->meta.SerializeAsString(), firstMeta);
        EXPECT_EQ(
            encodeCoreCheckpoint(first->core).value(),
            firstCore
        );
        EXPECT_EQ(
            controlled->core.queue.lastNow,
            first->core.queue.lastNow
        );
        EXPECT_TRUE(lastWalKeys(directory / "authority.wal")
                        .contains("authority/core"));
        if (expiredTransport)
            EXPECT_EQ(
                maintained->meta.transports_size(),
                first->meta.transports_size() - 1
            );
        const auto revision = maintained->revision;
        const auto core = encodeCoreCheckpoint(maintained->core)
                              .value();
        const auto meta = maintained->meta.SerializeAsString();
        close();
        open();
        EXPECT_EQ(authority->snapshot()->revision, revision);
        EXPECT_EQ(
            encodeCoreCheckpoint(authority->snapshot()->core).value(),
            core
        );
        EXPECT_EQ(
            authority->snapshot()->meta.SerializeAsString(),
            meta
        );
    }
};

TEST_F(
    PendingControlMaintenanceTest,
    ApplyAckPreservesDebtUntilFollowingDataWal
)
{
    verifyControlBeforeMaintenance(false, false);
}

TEST_F(
    PendingControlMaintenanceTest,
    PruneAckPreservesFutureMetadataAndPendingDebt
)
{
    verifyControlBeforeMaintenance(true, false);
}

TEST_F(
    PendingControlMaintenanceTest,
    ExpiredTransportStillForcesFullControlCandidate
)
{
    verifyControlBeforeMaintenance(false, true);
}

class QueueLocalMaintenanceTest : public TypedRoomIngressTest
{
protected:
    void SetUp() override
    {
        LobbyAuthorityTest::SetUp();
        open();
        const auto initial = authority->snapshot();
        ASSERT_TRUE(initial);
        ASSERT_TRUE(initial->core.registry.entries.empty());
        ASSERT_TRUE(initial->core.registry.rooms.empty());
        ASSERT_TRUE(initial->core.queue.entries.empty());
        ASSERT_TRUE(initial->roomImages.empty());
        ASSERT_EQ(initial->meta.transports_size(), 0);
        ASSERT_EQ(initial->meta.pending_rooms_size(), 0);
        ASSERT_EQ(initial->meta.receipts_size(), 0);
        ASSERT_EQ(initial->meta.settlements_size(), 0);
        auto core = initial->core;
        auto metadata = initial->meta;
        close();
        // Persist equal logical inputs before either implementation
        // recovers. Production entropy remains untouched; only this
        // empty test WAL is seeded.
        core.registry.epochWatermark = 100;
        core.registry.sessionWatermark = 1000;
        metadata.set_reserved_epoch(100);
        ASSERT_TRUE(OnlineRegistry::validateCheckpoint(
            core.registry,
            config.registry
        ));
        const auto encoded = encodeCoreCheckpoint(core);
        ASSERT_TRUE(encoded);
        AtomicJournal journal(context.get_executor(), config.journal);
        std::optional<AtomicJournal::Result> result;
        ASSERT_TRUE(journal.commit(
            journal.snapshot()->revision,
            {{"authority/core", *encoded},
             {"authority/meta", metadata.SerializeAsString()}},
            [&](auto value) { result.emplace(std::move(value)); }
        ));
        ASSERT_TRUE(until([&] { return result.has_value(); }));
        ASSERT_TRUE(*result);
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
        EXPECT_EQ(journal.stats().pending, 0u);
    }
    static std::string hexadecimal(std::string_view bytes)
    {
        constexpr char digits[] = "0123456789abcdef";
        std::string result;
        result.reserve(bytes.size() * 2);
        for (const unsigned char value : bytes)
        {
            result.push_back(digits[value >> 4]);
            result.push_back(digits[value & 15]);
        }
        return result;
    }
    void recordWitnessAndRecover(
        const std::shared_ptr<const Authority::Snapshot>& saved
    )
    {
        const auto core = encodeCoreCheckpoint(saved->core).value();
        const auto metadata = saved->meta.SerializeAsString();
        const auto revision = saved->revision;
        close();
        open();
        EXPECT_EQ(authority->snapshot()->revision, revision);
        EXPECT_EQ(
            encodeCoreCheckpoint(authority->snapshot()->core).value(),
            core
        );
        EXPECT_EQ(
            authority->snapshot()->meta.SerializeAsString(),
            metadata
        );
        close();
        AtomicJournal journal(context.get_executor(), config.journal);
        const std::map<std::string, std::string> values(
            journal.snapshot()->values.begin(),
            journal.snapshot()->values.end()
        );
        std::string framed;
        for (const auto& [key, value] : values)
        {
            framed += std::to_string(key.size()) + ':';
            framed += key;
            framed += std::to_string(value.size()) + ':';
            framed += value;
        }
        RecordProperty("canonical_core_hex", hexadecimal(core));
        RecordProperty("canonical_meta_hex", hexadecimal(metadata));
        // Compare exact recovered key/value bytes, not the random WAL
        // container identity.
        RecordProperty(
            "canonical_journal_values_hex",
            hexadecimal(framed)
        );
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
        EXPECT_EQ(journal.stats().pending, 0u);
    }
    service::match::QueueCheckpoint referenceAdvance(
        const service::match::QueueCheckpoint& source,
        Authority::Clock::time_point now
    )
    {
        auto policy = config.queue;
        policy.ticketIdSource = []() -> std::optional<std::uint64_t>
        { return {}; };
        bool eligibilityCalled = false;
        auto queue = service::match::MatchQueue::restore(
            source,
            policy,
            [&](auto, auto)
            {
                eligibilityCalled = true;
                return service::match::Availability::Gone;
            }
        );
        if (!queue)
            throw std::runtime_error(
                "real reference queue restore failed"
            );
        const auto assignments = (*queue)->advance(now);
        if (eligibilityCalled || !assignments.empty())
            throw std::runtime_error(
                "empty reference queue performed eligibility or "
                "assignment work"
            );
        return (*queue)->checkpoint();
    }
    void seedStaleSearch()
    {
        call(
            [this](auto& work, auto capture)
            {
                auto image = work.queue->checkpoint();
                if (image.metrics.queued || image.entries.empty() ||
                    !image.lastNow)
                    throw std::runtime_error(
                        "stale search fixture needs real retained "
                        "history"
                    );
                image.search.anchor = image.entries.front()
                                          .ticketId.value();
                image.search.bestCandidate.reset();
                image.search.bestGap = 0;
                image.search.candidateAfter = image.lastTicketId;
                image.search.ceiling = image.lastTicketId;
                image.search.time = *image.lastNow;
                auto policy = config.queue;
                policy.ticketIdSource =
                    []() -> std::optional<std::uint64_t>
                { return {}; };
                auto queue = service::match::MatchQueue::restore(
                    image,
                    policy
                );
                if (!queue)
                    throw std::runtime_error(
                        "canonical stale search fixture rejected by "
                        "real restore"
                    );
                work.queue = std::move(*queue);
                capture(pong());
            }
        );
    }
};

TEST_F(
    QueueLocalMaintenanceTest,
    EmptyPulseAdvancesRealQueueAndClearsStaleSearchAfterWal
)
{
    open();
    const auto id = match();
    ready(id);
    seedStaleSearch();
    const auto before = authority->snapshot();
    ASSERT_EQ(before->core.queue.metrics.queued, 0u);
    ASSERT_TRUE(before->core.queue.search.anchor);
    const auto oldCore = encodeCoreCheckpoint(before->core).value();
    const auto oldMeta = before->meta.SerializeAsString();
    milliseconds += 50;
    auto expected = before->core;
    expected.queue = referenceAdvance(
        before->core.queue,
        config.now()
    );
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(encodeCoreCheckpoint(before->core).value(), oldCore);
    unblockSync();
    ASSERT_TRUE(until(
        [&]
        { return authority->snapshot()->revision > before->revision; }
    ));
    const auto after = authority->snapshot();
    EXPECT_NE(&after->core, &before->core);
    EXPECT_EQ(after->core.queue, expected.queue);
    EXPECT_EQ(
        encodeCoreCheckpoint(after->core).value(),
        encodeCoreCheckpoint(expected).value()
    );
    EXPECT_EQ(after->meta.SerializeAsString(), oldMeta);
    EXPECT_FALSE(after->core.queue.search.anchor);
    EXPECT_EQ(after->core.queue.search.candidateAfter, 0u);
    EXPECT_EQ(*after->core.queue.lastNow, config.now());
    EXPECT_TRUE(before->core.queue.search.anchor);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_TRUE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    recordWitnessAndRecover(after);
}

TEST_F(
    QueueLocalMaintenanceTest,
    ClosedIngressPulsePreservesLeaseErrorsAndCancellationAtWal
)
{
    config.directoryLimits.maxCommands = 6;
    open();
    const auto id = match();
    ready(id);
    const auto before = authority->snapshot();
    const auto originalMeta = before->meta.SerializeAsString();
    milliseconds += 50;
    auto expected = before->core;
    expected.queue = referenceAdvance(
        before->core.queue,
        config.now()
    );
    auto input = ingress(id, 7);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 25s;
    auto malformed = ingress(id, 8);
    malformed.kind = Authority::RoomIngress::Kind::Input;
    malformed.sequence = 1;
    malformed.dx = 2;
    malformed.transportLease = 20s;
    auto valid = enqueue(input), failed = enqueue(malformed),
         cancelled = enqueue(input);
    cancelled.cancel();
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(valid.result->has_value());
    EXPECT_FALSE(failed.result->has_value());
    EXPECT_EQ(lease(*authority->snapshot(), 7), lease(*before, 7));
    EXPECT_EQ(lease(*authority->snapshot(), 8), lease(*before, 8));
    unblockSync();
    const auto committed = awaitIngress(valid),
               rejected = awaitIngress(failed),
               abandoned = awaitIngress(cancelled);
    ASSERT_TRUE(committed);
    ASSERT_TRUE(rejected);
    ASSERT_FALSE(abandoned);
    EXPECT_EQ(abandoned.error(), Authority::Error::Cancelled);
    ASSERT_TRUE(committed->commit.reply);
    ASSERT_TRUE(committed->receipt);
    ASSERT_FALSE(rejected->commit.reply);
    EXPECT_EQ(
        rejected->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(rejected->receipt);
    const auto after = committed->commit.committed;
    EXPECT_EQ(after, rejected->commit.committed);
    EXPECT_NE(&after->core, &before->core);
    EXPECT_EQ(
        encodeCoreCheckpoint(after->core).value(),
        encodeCoreCheckpoint(expected).value()
    );
    const auto expiry = [&](auto duration)
    {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                   config.now().time_since_epoch() + duration
        )
            .count();
    };
    EXPECT_EQ(lease(*after, 7), expiry(25s));
    EXPECT_EQ(lease(*after, 8), expiry(20s));
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(route);
    EXPECT_EQ(
        std::count_if(
            route->inbox.begin(),
            route->inbox.end(),
            [&](const auto& entry)
            { return entry.sequence == committed->receipt->sequence; }
        ),
        1
    );
    EXPECT_EQ(before->meta.SerializeAsString(), originalMeta);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_TRUE(keys.contains("authority/core"));
    EXPECT_TRUE(keys.contains("authority/meta"));
    recordWitnessAndRecover(after);
}

TEST_F(
    QueueLocalMaintenanceTest,
    ClosedRoomApplyRetainsCoreWithLiveMatchTicket
)
{
    open();
    const auto id = match();
    const auto session = login(9);
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto snapshot = authority->snapshot();
            return !snapshot->directory->find(id)->inbox.empty();
        }
    ));
    call(
        [session](auto& work, auto capture)
        {
            if (!work.queue->join(
                    PlayerId{9},
                    arena::domain::SessionId{session.session_id()},
                    17,
                    1500,
                    work.now
                ))
                throw std::runtime_error(
                    "live ticket admission failed"
                );
            capture(pong());
        }
    );
    const auto before = authority->snapshot();
    ASSERT_EQ(before->core.queue.metrics.queued, 1u);
    const auto apply = prepareAcceptedCutoff(id);
    Pending work{std::make_shared<std::optional<Result>>(), {}};
    holdWal();
    auto admitted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [apply](const auto&, auto, auto) {
            return Authority::RoomDelta{{apply}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = work.result](Result commit)
        { result->emplace(std::move(commit)); }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(work.result->has_value());
    unblockSync();

    const auto result = await(work);
    ASSERT_TRUE(result);
    const auto after = result->committed;
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_EQ(&after->meta, &before->meta);
    EXPECT_EQ(after->core.queue.metrics.queued, 1u);
    EXPECT_EQ(
        after->directory->find(id)->image.cursor,
        apply.image.cursor
    );
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_FALSE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    recordWitnessAndRecover(after);
}

TEST_F(
    QueueLocalMaintenanceTest,
    QueuedGenericPulseStillRunsExternalMutationOnce
)
{
    open();
    const auto session = login(7);
    manual();
    call(
        [session](auto& work, auto capture)
        {
            work.meta.set_ticket_next(1);
            work.meta.set_ticket_last(10);
            if (!work.queue->join(
                    PlayerId{7},
                    arena::domain::SessionId{session.session_id()},
                    17,
                    1500,
                    work.now
                ))
                throw std::runtime_error(
                    "real queued fallback admission failed"
                );
            capture(pong());
        }
    );
    const auto before = authority->snapshot();
    ASSERT_EQ(before->core.queue.metrics.queued, 1u);
    unsigned calls = 0;
    auto pending = submit(
        [&calls](auto& work, auto capture)
        {
            ++calls;
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        },
        true
    );
    milliseconds += 50;
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(calls, 1u);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    unblockSync();
    const auto result = await(pending);
    ASSERT_TRUE(result);
    EXPECT_EQ(calls, 1u);
    EXPECT_EQ(
        result->committed->meta.reserved_epoch(),
        before->meta.reserved_epoch() + 1
    );
    ASSERT_TRUE(result->committed->core.queue.lastNow);
    EXPECT_EQ(*result->committed->core.queue.lastNow, config.now());
    EXPECT_EQ(result->committed->core.queue.metrics.queued, 1u);
    EXPECT_EQ(
        result->committed->core.queue.metrics.matchedPairs,
        before->core.queue.metrics.matchedPairs
    );
    recordWitnessAndRecover(result->committed);
}

TEST_F(
    QueueLocalMaintenanceTest,
    ExpiredTransportAndReceiptStillRunFullPulseEffects
)
{
    open();
    const auto session = login(7);
    manual();
    call(
        [session](auto& work, auto capture)
        {
            work.meta.mutable_transports(0)->set_lease_deadline_nanos(
                50'000'000
            );
            auto* receipt = work.meta.add_receipts();
            receipt->set_key("queue-local-expiry");
            receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST);
            receipt->set_request_fingerprint(std::string(32, 'f'));
            receipt->set_player_id(session.player_id());
            receipt->set_session_id(session.session_id());
            receipt->set_epoch(session.session_epoch());
            receipt->set_expires_nanos(50'000'000);
            receipt->set_reply(pong().SerializeAsString());
            capture(pong());
        }
    );
    const auto before = authority->snapshot();
    milliseconds = 50;
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(before->meta.transports_size(), 1);
    EXPECT_EQ(before->meta.receipts_size(), 1);
    unblockSync();
    ASSERT_TRUE(until(
        [&]
        { return authority->snapshot()->revision > before->revision; }
    ));
    const auto after = authority->snapshot();
    EXPECT_EQ(after->meta.transports_size(), 0);
    EXPECT_EQ(after->meta.receipts_size(), 0);
    ASSERT_EQ(after->core.registry.entries.size(), 1u);
    EXPECT_EQ(
        after->core.registry.entries.front().snapshot.presence,
        Presence::Detached
    );
    EXPECT_EQ(
        after->core.registry.entries.front().snapshot.graceDeadline,
        Authority::Clock::time_point{} + 150ms
    );
    EXPECT_EQ(*after->core.queue.lastNow, config.now());
    recordWitnessAndRecover(after);
}

TEST_F(
    QueueLocalMaintenanceTest,
    RecoveredLegacyCountersAndUnorderedRegistryNormalizeAtWal
)
{
    open();
    const auto id = match();
    ready(id);
    const auto canonical = authority->snapshot();
    auto historical = canonical->core;
    historical.rooms.incarnationHighWater = 0;
    historical.rooms.counterVersion = 0;
    historical.rooms.roomCounters.clear();
    historical.rooms.unattributedCounters = {};
    std::reverse(
        historical.registry.entries.begin(),
        historical.registry.entries.end()
    );
    for (auto& room : historical.registry.rooms)
        std::reverse(room.players.begin(), room.players.end());
    const auto oldEncoding = encodeCoreCheckpoint(historical);
    ASSERT_TRUE(oldEncoding);
    const auto metadata = canonical->meta.SerializeAsString();
    close();
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        std::optional<AtomicJournal::Result> result;
        ASSERT_TRUE(journal.commit(
            journal.snapshot()->revision,
            {{"authority/core", *oldEncoding}},
            [&](auto value) { result.emplace(std::move(value)); }
        ));
        ASSERT_TRUE(until([&] { return result.has_value(); }));
        ASSERT_TRUE(*result);
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
    }
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(recovered->core.rooms.counterVersion, 0u);
    EXPECT_LT(
        recovered->core.rooms.incarnationHighWater,
        recovered->meta.incarnation_high_water()
    );
    ASSERT_EQ(recovered->core.registry.entries.size(), 2u);
    EXPECT_GT(
        recovered->core.registry.entries.front()
            .snapshot.playerId.value(),
        recovered->core.registry.entries.back()
            .snapshot.playerId.value()
    );
    EXPECT_EQ(recovered->meta.SerializeAsString(), metadata);
    ASSERT_TRUE(recovered->roomImages.at(id)->managed);
    ASSERT_EQ(
        recovered->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Playing
    );
    const auto* recoveredRoute = recovered->directory->find(id);
    ASSERT_TRUE(recoveredRoute);
    ASSERT_FALSE(std::any_of(
        recoveredRoute->inbox.begin(),
        recoveredRoute->inbox.end(),
        [](const auto& entry)
        { return entry.operation.kind == RoomIngressKind::Tick; }
    ));
    milliseconds += 50;
    auto expected = canonical->core;
    expected.queue = referenceAdvance(
        recovered->core.queue,
        config.now()
    );
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), recovered);
    EXPECT_EQ(authority->snapshot()->core.rooms.counterVersion, 0u);
    unblockSync();
    ASSERT_TRUE(until(
        [&] {
            return authority->snapshot()->revision >
                   recovered->revision;
        }
    ));
    const auto normalized = authority->snapshot();
    EXPECT_EQ(normalized->core.rooms.counterVersion, 1u);
    EXPECT_EQ(
        normalized->core.rooms.incarnationHighWater,
        normalized->meta.incarnation_high_water()
    );
    EXPECT_EQ(
        encodeCoreCheckpoint(normalized->core).value(),
        encodeCoreCheckpoint(expected).value()
    );
    EXPECT_EQ(normalized->meta.SerializeAsString(), metadata);
    EXPECT_EQ(recovered->core.rooms.counterVersion, 0u);
    const auto* route = normalized->directory->find(id);
    ASSERT_TRUE(route);
    const auto tick = std::find_if(
        route->inbox.begin(),
        route->inbox.end(),
        [](const auto& entry)
        { return entry.operation.kind == RoomIngressKind::Tick; }
    );
    ASSERT_NE(tick, route->inbox.end());
    EXPECT_EQ(tick->sequence, recoveredRoute->nextSequence);
    EXPECT_EQ(route->nextSequence, recoveredRoute->nextSequence + 1);
    EXPECT_EQ(
        std::count_if(
            route->inbox.begin(),
            route->inbox.end(),
            [](const auto& entry)
            { return entry.operation.kind == RoomIngressKind::Tick; }
        ),
        1
    );
    const auto cutoff = service::room::wire::decodeCutoff(
        tick->operation.payload
    );
    ASSERT_TRUE(cutoff);
    ASSERT_EQ(cutoff->roster.size(), 2u);
    EXPECT_EQ(cutoff->roster[0].member.playerId.value(), 7u);
    EXPECT_EQ(cutoff->roster[1].member.playerId.value(), 8u);
    ASSERT_EQ(cutoff->currentAuthorizations.size(), 2u);
    EXPECT_EQ(
        cutoff->nowNanos,
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.now().time_since_epoch()
        )
            .count()
    );
    RecordProperty(
        "due_cutoff_payload_hex",
        hexadecimal(tick->operation.payload)
    );
    recordWitnessAndRecover(normalized);
}

class IngressBatchLookupTest : public QueueLocalMaintenanceTest
{
protected:
    PendingIngress tracked(
        Authority::RoomIngress intent,
        const std::shared_ptr<std::vector<int>>& order,
        int ordinal
    )
    {
        PendingIngress pending{
            std::make_shared<std::optional<IngressResult>>(),
            {}};
        auto accepted = authority->submitIngress(
            std::move(intent),
            Authority::Clock::now() + 3s,
            [result = pending.result,
             order,
             ordinal](IngressResult value)
            {
                order->push_back(ordinal);
                result->emplace(std::move(value));
            }
        );
        if (!accepted)
            throw std::runtime_error(
                "batch lookup public admission failed"
            );
        pending.cancel = std::move(*accepted);
        return pending;
    }
    void verifyInput(
        const Authority::Snapshot& snapshot,
        const Authority::RoomIngressReceipt& receipt,
        std::uint64_t sequence,
        std::uint64_t player
    )
    {
        const auto* route = snapshot.directory->find(receipt.room);
        ASSERT_TRUE(route);
        const auto entry = std::find_if(
            route->inbox.begin(),
            route->inbox.end(),
            [&](const auto& value)
            { return value.sequence == receipt.sequence; }
        );
        ASSERT_NE(entry, route->inbox.end());
        EXPECT_EQ(
            std::count_if(
                route->inbox.begin(),
                route->inbox.end(),
                [&](const auto& value)
                { return value.sequence == receipt.sequence; }
            ),
            1
        );
        const auto command = service::room::wire::decodeCommand(
            entry->operation.payload
        );
        ASSERT_TRUE(command);
        ASSERT_TRUE(command->caller);
        EXPECT_EQ(command->sequence, sequence);
        EXPECT_EQ(command->caller->member.playerId.value(), player);
    }
    std::size_t
    inputCount(const Authority::Snapshot& snapshot, RoomIdentity id)
    {
        const auto* route = snapshot.directory->find(id);
        if (!route)
            throw std::runtime_error("batch lookup room missing");
        return static_cast<std::size_t>(std::count_if(
            route->inbox.begin(),
            route->inbox.end(),
            [](const auto& entry)
            { return entry.operation.kind == RoomIngressKind::Input; }
        ));
    }
    std::int64_t deadline(std::chrono::milliseconds duration)
    {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                   config.now().time_since_epoch() + duration
        )
            .count();
    }
};

TEST_F(
    IngressBatchLookupTest,
    RepeatedCallerKeepsEveryLeaseSetterAndBusinessErrorInOrder
)
{
    open();
    const auto id = match();
    ready(id);
    const auto before = authority->snapshot();
    const auto oldMeta = before->meta.SerializeAsString();
    milliseconds += 50;
    auto input = ingress(id, 7);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 1s;
    const auto order = std::make_shared<std::vector<int>>();
    auto first = tracked(input, order, 1);
    input.sequence = 2;
    input.dx = 2;
    input.transportLease = 100ms;
    auto second = tracked(input, order, 2);
    input.dx = -1;
    input.transportLease = 2s;
    auto third = tracked(input, order, 3);
    input.sequence = 3;
    input.dx = 2;
    input.transportLease = 100ms;
    auto fourth = tracked(input, order, 4);
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_TRUE(order->empty());
    for (const auto* pending : {&first, &second, &third, &fourth})
        EXPECT_FALSE(pending->result->has_value());
    EXPECT_EQ(before->meta.SerializeAsString(), oldMeta);
    unblockSync();
    const auto a = awaitIngress(first), b = awaitIngress(second),
               c = awaitIngress(third), d = awaitIngress(fourth);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(c);
    ASSERT_TRUE(d);
    ASSERT_TRUE(a->commit.reply);
    ASSERT_TRUE(c->commit.reply);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(c->receipt);
    ASSERT_FALSE(b->commit.reply);
    ASSERT_FALSE(d->commit.reply);
    EXPECT_EQ(
        b->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_EQ(
        d->commit.reply.error(),
        arena::protocol::ERR_INVALID_REQUEST
    );
    EXPECT_FALSE(b->receipt);
    EXPECT_FALSE(d->receipt);
    EXPECT_EQ(*order, (std::vector<int>{1, 2, 3, 4}));
    const auto after = a->commit.committed;
    EXPECT_EQ(after, b->commit.committed);
    EXPECT_EQ(after, c->commit.committed);
    EXPECT_EQ(after, d->commit.committed);
    EXPECT_EQ(c->receipt->sequence, a->receipt->sequence + 1);
    EXPECT_EQ(lease(*after, 7), deadline(100ms));
    EXPECT_LT(lease(*after, 7), lease(*before, 7));
    EXPECT_EQ(lease(*after, 8), lease(*before, 8));
    EXPECT_EQ(before->meta.SerializeAsString(), oldMeta);
    verifyInput(*after, *a->receipt, 1, 7);
    verifyInput(*after, *c->receipt, 2, 7);
    EXPECT_EQ(inputCount(*after, id), inputCount(*before, id) + 2);
    recordWitnessAndRecover(after);
}

TEST_F(
    IngressBatchLookupTest,
    RecoveredReverseBindingsKeepGatewayAndPlayerKeysDistinct
)
{
    open();
    const auto id = match();
    ready(id);
    const auto original = authority->snapshot();
    auto core = original->core;
    auto metadata = original->meta;
    ASSERT_EQ(metadata.transports_size(), 2);
    for (auto& transport : *metadata.mutable_transports())
    {
        transport.set_gateway_instance(
            transport.player_id() == 7 ? "batch-gateway-a"
                                       : "batch-gateway-b"
        );
        transport.set_connection_id(777);
    }
    metadata.mutable_transports()->SwapElements(0, 1);
    std::reverse(
        core.registry.entries.begin(),
        core.registry.entries.end()
    );
    const auto encoded = encodeCoreCheckpoint(core);
    ASSERT_TRUE(encoded);
    close();
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        std::optional<AtomicJournal::Result> result;
        ASSERT_TRUE(journal.commit(
            journal.snapshot()->revision,
            {{"authority/core", *encoded},
             {"authority/meta", metadata.SerializeAsString()}},
            [&](auto value) { result.emplace(std::move(value)); }
        ));
        ASSERT_TRUE(until([&] { return result.has_value(); }));
        ASSERT_TRUE(*result);
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
    }
    open();
    const auto before = authority->snapshot();
    ASSERT_EQ(
        before->core.registry.entries.front().snapshot.playerId.value(
        ),
        8u
    );
    ASSERT_EQ(before->meta.transports(0).player_id(), 8u);
    const auto oldMeta = before->meta.SerializeAsString();
    auto alice = ingress(id, 7), bob = ingress(id, 8);
    ASSERT_EQ(alice.externalConnection, bob.externalConnection);
    ASSERT_NE(alice.gatewayInstance, bob.gatewayInstance);
    for (auto* input : {&alice, &bob})
    {
        input->kind = Authority::RoomIngress::Kind::Input;
        input->sequence = 1;
        input->dx = 1;
    }
    alice.transportLease = 1s;
    bob.transportLease = 2s;
    const auto order = std::make_shared<std::vector<int>>();
    auto a1 = tracked(alice, order, 1), b1 = tracked(bob, order, 2);
    alice.sequence = bob.sequence = 2;
    alice.transportLease = 100ms;
    bob.transportLease = 500ms;
    auto a2 = tracked(alice, order, 3), b2 = tracked(bob, order, 4);
    milliseconds += 50;
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_TRUE(order->empty());
    unblockSync();
    const auto a = awaitIngress(a1), b = awaitIngress(b1),
               c = awaitIngress(a2), d = awaitIngress(b2);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(c);
    ASSERT_TRUE(d);
    ASSERT_TRUE(a->commit.reply);
    ASSERT_TRUE(b->commit.reply);
    ASSERT_TRUE(c->commit.reply);
    ASSERT_TRUE(d->commit.reply);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(b->receipt);
    ASSERT_TRUE(c->receipt);
    ASSERT_TRUE(d->receipt);
    EXPECT_EQ(*order, (std::vector<int>{1, 2, 3, 4}));
    const auto after = a->commit.committed;
    EXPECT_EQ(after, b->commit.committed);
    EXPECT_EQ(after, c->commit.committed);
    EXPECT_EQ(after, d->commit.committed);
    EXPECT_EQ(b->receipt->sequence, a->receipt->sequence + 1);
    EXPECT_EQ(c->receipt->sequence, a->receipt->sequence + 2);
    EXPECT_EQ(d->receipt->sequence, a->receipt->sequence + 3);
    EXPECT_EQ(lease(*after, 7), deadline(100ms));
    EXPECT_EQ(lease(*after, 8), deadline(500ms));
    EXPECT_EQ(after->meta.transports(0).player_id(), 8u);
    EXPECT_EQ(after->meta.transports(1).player_id(), 7u);
    EXPECT_EQ(before->meta.SerializeAsString(), oldMeta);
    verifyInput(*after, *a->receipt, 1, 7);
    verifyInput(*after, *b->receipt, 1, 8);
    verifyInput(*after, *c->receipt, 2, 7);
    verifyInput(*after, *d->receipt, 2, 8);
    EXPECT_EQ(inputCount(*after, id), inputCount(*before, id) + 4);
    recordWitnessAndRecover(after);
}

TEST_F(
    IngressBatchLookupTest,
    StaleEpochAfterLeaseSetStillRejectsAndReplaysPrefixOnce
)
{
    open();
    const auto id = match();
    ready(id);
    const auto before = authority->snapshot();
    const auto oldMeta = before->meta.SerializeAsString();
    milliseconds += 50;
    auto input = ingress(id, 7);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 1s;
    const auto order = std::make_shared<std::vector<int>>();
    auto first = tracked(input, order, 1);
    auto stale = input;
    ++stale.sessionEpoch;
    stale.sequence = 2;
    stale.transportLease = 30s;
    auto invalid = tracked(stale, order, 2);
    input.sequence = 2;
    input.transportLease = 2s;
    auto last = tracked(input, order, 3);
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_TRUE(order->empty());
    unblockSync();
    const auto a = awaitIngress(first), b = awaitIngress(invalid),
               c = awaitIngress(last);
    ASSERT_TRUE(a);
    ASSERT_TRUE(b);
    ASSERT_TRUE(c);
    ASSERT_TRUE(a->commit.reply);
    ASSERT_TRUE(c->commit.reply);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(c->receipt);
    ASSERT_FALSE(b->commit.reply);
    EXPECT_EQ(
        b->commit.reply.error(),
        arena::protocol::ERR_UNAUTHENTICATED
    );
    EXPECT_FALSE(b->receipt);
    EXPECT_EQ(*order, (std::vector<int>{1, 2, 3}));
    const auto after = a->commit.committed;
    EXPECT_EQ(after, b->commit.committed);
    EXPECT_EQ(after, c->commit.committed);
    EXPECT_EQ(c->receipt->sequence, a->receipt->sequence + 1);
    EXPECT_EQ(lease(*after, 7), deadline(2s));
    EXPECT_EQ(lease(*after, 8), lease(*before, 8));
    EXPECT_EQ(before->meta.SerializeAsString(), oldMeta);
    verifyInput(*after, *a->receipt, 1, 7);
    verifyInput(*after, *c->receipt, 2, 7);
    EXPECT_EQ(inputCount(*after, id), inputCount(*before, id) + 2);
    recordWitnessAndRecover(after);
}

TEST_F(
    LobbyAuthorityTest,
    GenericSaturationLeavesTwoRealApplyPublicationsAndArchiveCredit
)
{
    config.maxPending = 4;
    const auto archived = archiveSource();
    const auto other = manual(55);
    const auto joined = login(9, other.room);
    ASSERT_TRUE(joined.accepted());
    ASSERT_EQ(joined.player_id(), 9u);
    ASSERT_EQ(joined.room_id(), other.room);
    const std::array ids{archived, other};
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto current = authority->snapshot();
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](const auto id)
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
                }
            );
        }
    ));
    const std::array applies{
        prepareAcceptedCutoff(ids[0]),
        prepareAcceptedCutoff(ids[1])};
    const auto before = authority->snapshot();
    ASSERT_TRUE(std::any_of(
        before->core.registry.entries.begin(),
        before->core.registry.entries.end(),
        [&](const auto& entry)
        {
            return entry.snapshot.playerId == PlayerId{9} &&
                   entry.snapshot.roomId &&
                   entry.snapshot.roomId->value() == other.room;
        }
    ));
    const auto manualApply = service::room::wire::decodeImage(
        applies[1].image.checkpoint
    );
    ASSERT_TRUE(manualApply);
    ASSERT_FALSE(manualApply->managed);
    ASSERT_EQ(manualApply->actor.players.size(), 1u);
    ASSERT_GT(
        applies[1].image.tick,
        before->directory->find(other)->image.tick
    );
    holdWal();
    struct ReleaseHeldWal
    {
        ~ReleaseHeldWal()
        {
            holdNextSync = false;
            unblockSync();
        }
    } releaseHeldWal;
    auto order = std::make_shared<std::vector<std::string>>();
    std::vector<Pending> generic;
    const auto enqueueGeneric = [&]
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submit(
            [](auto& work, auto capture)
            {
                work.meta.set_reserved_epoch(
                    work.meta.reserved_epoch() + 1
                );
                capture(pong());
            },
            Authority::Clock::now() + 3s,
            [result = item.result, order](Result value)
            {
                order->push_back("generic");
                result->emplace(std::move(value));
            }
        );
        if (admitted)
        {
            item.cancel = std::move(*admitted);
            generic.push_back(std::move(item));
        }
        return admitted;
    };
    ASSERT_TRUE(enqueueGeneric());
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    for (std::size_t n = 0; n < config.maxPending; ++n)
    {
        auto admitted = enqueueGeneric();
        if (!admitted)
        {
            EXPECT_EQ(admitted.error(), Authority::Error::Capacity);
            break;
        }
    }
    RecordProperty(
        "generic_admitted_at_capacity",
        static_cast<int>(generic.size())
    );
    EXPECT_EQ(generic.size(), 1u);
    EXPECT_GE(authority->stats().rejected, 1u);
    auto publisherAdmitted = std::make_shared<bool>(false);
    Pending callbackProbe{
        std::make_shared<std::optional<Result>>(),
        {}};
    const auto probeResult = callbackProbe.result;
    std::array<Pending, 2> published;
    std::array<bool, 2> admittedApply{};
    for (std::size_t n = 0; n < applies.size(); ++n)
    {
        Pending item{std::make_shared<std::optional<Result>>(), {}};
        auto admitted = authority->submitRooms(
            {1, config.journal.maxRecordBytes},
            [apply = applies[n]](const auto&, auto, auto) {
                return Authority::RoomDelta{{apply}, pong()};
            },
            Authority::Clock::now() + 3s,
            [this,
             n,
             id = ids[n],
             result = item.result,
             order,
             publisherAdmitted,
             probeResult](Result value)
            {
                EXPECT_TRUE(value)
                    << "Apply index=" << n << " room=" << id.room
                    << " error="
                    << (value ? -1 : static_cast<int>(value.error()));
                EXPECT_FALSE(order->empty());
                if (n == 0)
                {
                    EXPECT_EQ(order->back(), "generic");
                    if (*publisherAdmitted)
                    {
                        // This callback still owns its physical
                        // credit; the second Apply and real publisher
                        // retain the other two typed credits in FIFO
                        // order.
                        EXPECT_EQ(authority->stats().pending, 3u);
                        auto probe = authority->submit(
                            [](auto&, auto capture)
                            { capture(pong()); },
                            Authority::Clock::now() + 3s,
                            [probeResult](Result result) {
                                probeResult->emplace(std::move(result)
                                );
                            }
                        );
                        EXPECT_TRUE(probe);
                        EXPECT_EQ(authority->stats().pending, 4u);
                        auto full = authority->submitRooms(
                            {1, 64},
                            [](const auto&, auto, auto) {
                                return Authority::RoomDelta{
                                    {},
                                    pong()};
                            },
                            Authority::Clock::now() + 3s,
                            [](Result)
                            {
                                ADD_FAILURE()
                                    << "credit released before Apply "
                                       "callback returned";
                            }
                        );
                        EXPECT_FALSE(full);
                        if (!full)
                            EXPECT_EQ(
                                full.error(),
                                Authority::Error::Capacity
                            );
                    }
                }
                else
                    EXPECT_EQ(order->back(), "apply0");
                order->push_back(n == 0 ? "apply0" : "apply1");
                result->emplace(std::move(value));
            }
        );
        admittedApply[n] = bool(admitted);
        EXPECT_TRUE(admitted)
            << "Apply admission index=" << n
            << " room=" << ids[n].room << " error="
            << (admitted ? -1 : static_cast<int>(admitted.error()));
        if (admitted)
            item.cancel = std::move(*admitted);
        published[n] = std::move(item);
    }
    RecordProperty(
        "two_real_apply_publications_admitted",
        admittedApply[0] && admittedApply[1]
    );
    const auto beforePublisher = generic.size() +
                                 unsigned(admittedApply[0]) +
                                 unsigned(admittedApply[1]);
    startArchiver(archiverConfig());
    EXPECT_TRUE(until(
        [&]
        {
            return archives->stats().written == 1 &&
                   (authority->stats().pending > beforePublisher ||
                    archiver->stats().rejected > 0);
        }
    ));
    *publisherAdmitted = authority->stats().pending > beforePublisher;
    RecordProperty(
        "real_archive_publisher_admitted_after_two_apply",
        *publisherAdmitted
    );
    EXPECT_TRUE(*publisherAdmitted);
    EXPECT_EQ(authority->stats().pending, config.maxPending);
    auto extra = authority->submitRooms(
        {1, 64},
        [other](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{other}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [](Result)
        { ADD_FAILURE() << "full four-credit admission called back"; }
    );
    EXPECT_FALSE(extra);
    if (!extra)
        EXPECT_EQ(extra.error(), Authority::Error::Capacity);
    EXPECT_EQ(authority->snapshot(), before);
    for (const auto& item : published)
        EXPECT_FALSE(item.result->has_value());
    for (const auto& item : generic)
        EXPECT_FALSE(item.result->has_value());
    EXPECT_FALSE(before->directory->archive(archived));
    // Cancelled after the actual generic WAL began: its loan and
    // durable-success callback must both survive until the real ACK.
    generic.front().cancel();
    EXPECT_EQ(authority->stats().pending, config.maxPending);
    unblockSync();
    std::uint64_t lastGenericRevision = 0;
    for (auto& item : generic)
    {
        auto result = await(item);
        EXPECT_TRUE(result);
        if (result)
            lastGenericRevision = result->committed->revision;
    }
    for (std::size_t n = 0; n < published.size(); ++n)
        if (admittedApply[n])
        {
            auto result = await(published[n]);
            ASSERT_TRUE(result)
                << "Apply completion index=" << n
                << " room=" << ids[n].room << " error="
                << (result ? -1 : static_cast<int>(result.error()));
            EXPECT_GT(
                result->committed->revision,
                lastGenericRevision
            );
            const auto* route = result->committed->directory->find(
                ids[n]
            );
            EXPECT_EQ(route->image, applies[n].image);
            EXPECT_TRUE(route->inbox.empty());
        }
    if (*publisherAdmitted)
        EXPECT_TRUE(await(callbackProbe));
    EXPECT_TRUE(until(
        [&]
        {
            return authority->snapshot()->directory->archive(archived
                   ) &&
                   archiver->stats().pending == 0 &&
                   authority->stats().pending == 0;
        }
    ));
    EXPECT_FALSE(archiver->stats().failed);
    EXPECT_EQ(archiver->stats().rejected, 0u);
    EXPECT_EQ(order->size(), generic.size() + 2);
    closeArchiver();
    const auto committed = authority->snapshot();
    close();
    ASSERT_FALSE(authority);
    open();
    EXPECT_EQ(authority->snapshot()->revision, committed->revision);
    for (std::size_t n = 0; n < ids.size(); ++n)
        EXPECT_EQ(
            authority->snapshot()->directory->find(ids[n])->image,
            applies[n].image
        );
    EXPECT_TRUE(authority->snapshot()->directory->archive(archived));
    EXPECT_EQ(authority->stats().pending, 0u);
    close();
    archives->stop();
    ASSERT_TRUE(until([&] { return archives->stats().closed; }));
    EXPECT_EQ(archives->stats().pending, 0u);
    EXPECT_EQ(archives->stats().pendingBytes, 0u);
}

#include "../../services/lobby/src/IngressQos.h"

class IngressQosTest : public TypedRoomIngressTest
{
protected:
    using Policy = service::lobby::detail::IngressQos;
    struct ReleaseWal
    {
        ~ReleaseWal()
        {
            holdNextSync = false;
            unblockSync();
        }
    };
    std::array<RoomIdentity, 2> populatedRooms()
    {
        open();
        const std::array ids{manual(55), manual(56)};
        login(7, ids[0].room);
        login(8, ids[0].room);
        login(9, ids[1].room);
        pulse(ids);
        for (const auto id : ids)
        {
            auto pending = applyAcceptedCutoff(id);
            if (!await(pending))
                throw std::runtime_error(
                    "QoS fixture real Apply failed"
                );
        }
        return ids;
    }
    void pulse(const std::array<RoomIdentity, 2>& ids)
    {
        milliseconds += 50;
        authority->requestTick();
        if (!until(
                [&]
                {
                    const auto current = authority->snapshot();
                    return std::all_of(
                        ids.begin(),
                        ids.end(),
                        [&](auto id)
                        {
                            const auto* route = current->directory
                                                    ->find(id);
                            return std::any_of(
                                route->inbox.begin(),
                                route->inbox.end(),
                                [](const auto& input) {
                                    return input.operation.kind ==
                                           RoomIngressKind::Tick;
                                }
                            );
                        }
                    );
                }
            ))
            throw std::runtime_error(
                "QoS fixture durable cutoff missing"
            );
    }
    Authority::RoomIngress input(
        RoomIdentity id, std::uint64_t player, std::uint64_t sequence
    )
    {
        auto value = ingress(id, player);
        value.kind = Authority::RoomIngress::Kind::Input;
        value.sequence = sequence;
        value.dx = 1;
        return value;
    }
    void capacity(
        Authority::RoomIngress value,
        const std::shared_ptr<unsigned>& callbacks
    )
    {
        auto accepted = authority->submitIngress(
            std::move(value),
            Authority::Clock::now() + 3s,
            [callbacks](IngressResult) { ++*callbacks; }
        );
        EXPECT_FALSE(accepted);
        if (!accepted)
            EXPECT_EQ(accepted.error(), Authority::Error::Capacity);
    }
    Pending blocker()
    {
        return submit(
            [](auto& work, auto capture)
            {
                work.meta.set_reserved_epoch(
                    work.meta.reserved_epoch() + 1
                );
                capture(pong());
            }
        );
    }
    std::vector<Policy::Loan>
    own(Policy& policy,
        const std::shared_ptr<const Authority::Snapshot>& source,
        const Authority::RoomIngress& value,
        Authority::Clock::time_point now)
    {
        std::vector<Policy::Loan> loans;
        for (unsigned n = 0; n < 64; ++n)
        {
            auto decision = policy.admit(source, value, false, now);
            if (!decision.loan || decision.rejected ||
                decision.activated)
                throw std::runtime_error(
                    "unpressured member admission changed"
                );
            loans.push_back(*decision.loan);
        }
        return loans;
    }
    Authority::RoomIngress resume(RoomIdentity id)
    {
        const auto before = authority->snapshot();
        const auto found = std::find_if(
            before->core.registry.entries.begin(),
            before->core.registry.entries.end(),
            [](const auto& entry)
            { return entry.snapshot.playerId == PlayerId{7}; }
        );
        if (found == before->core.registry.entries.end())
            throw std::runtime_error("resume source missing");
        const service::auth::TokenClaims previous{
            PlayerId{7},
            found->snapshot.epoch,
            found->expiresAt};
        const auto nextEpoch = before->meta.reserved_epoch() + 1;
        auto issued = tokens->issue(PlayerId{7}, nextEpoch);
        if (!issued || !tokens->verify(issued->encoded))
            throw std::runtime_error(
                "real resumed token signing failed"
            );
        auto committed = call(
            [issued = *issued, previous](auto& work, auto capture)
            {
                work.meta.set_reserved_epoch(issued.claims.epoch);
                const auto handle = work.meta.transport_high_water() +
                                    1;
                work.meta.set_transport_high_water(handle);
                const SessionBinding next{
                    PlayerId{7},
                    handle,
                    issued.claims.epoch};
                auto installed = work.online->installVerified(
                    issued,
                    handle,
                    previous,
                    work.leaseClock(),
                    work.kickFactory()(next)
                );
                if (!installed || !installed->resumed)
                    throw std::runtime_error(
                        "real same-member resume failed"
                    );
                auto* transports = work.meta.mutable_transports();
                for (int n = transports->size(); n-- > 0;)
                    if (transports->Get(n).player_id() == 7)
                        transports->DeleteSubrange(n, 1);
                auto* transport = work.meta.add_transports();
                transport->set_gateway_instance("resumed-gateway");
                transport->set_connection_id(handle + 1000);
                transport->set_handle(handle);
                transport->set_player_id(7);
                transport->set_epoch(issued.claims.epoch);
                transport->set_token_expires_at_unix(
                    issued.claims.expiresAt
                );
                transport->set_lease_deadline_nanos(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        work.now.time_since_epoch() + 30s
                    )
                        .count()
                );
                capture(pong());
            }
        );
        const auto current = std::find_if(
            committed.committed->core.registry.entries.begin(),
            committed.committed->core.registry.entries.end(),
            [](const auto& entry)
            { return entry.snapshot.playerId == PlayerId{7}; }
        );
        if (current ==
                committed.committed->core.registry.entries.end() ||
            current->snapshot.sessionId !=
                found->snapshot.sessionId ||
            current->snapshot.roomEpoch != found->snapshot.roomEpoch)
            throw std::runtime_error(
                "resume changed canonical membership"
            );
        return input(id, 7, 1);
    }
    void terminalLoans(bool walFailure)
    {
        config.maxRoomPending = 64;
        const auto ids = populatedRooms();
        const auto before = authority->snapshot();
        holdWal();
        ReleaseWal release;
        auto writing = blocker();
        ASSERT_TRUE(until([] { return syncHeld.load(); }));
        std::vector<PendingIngress> pending;
        for (unsigned n = 1; n <= 64; ++n)
            pending.push_back(enqueue(input(ids[0], 7, n)));
        auto callbacks = std::make_shared<unsigned>(0);
        capacity(input(ids[0], 7, 65), callbacks);
        EXPECT_EQ(authority->stats().ingressQosActivated, 1u);
        EXPECT_EQ(authority->stats().roomPending, 64u);
        EXPECT_EQ(authority->snapshot(), before);
        if (walFailure)
            failNextSync = true;
        else
            authority->stop();
        context.restart();
        context.poll();
        EXPECT_FALSE(authority->stats().stopped);
        EXPECT_FALSE(writing.result->has_value());
        unblockSync();
        const auto generic = await(writing);
        EXPECT_EQ(bool(generic), !walFailure);
        for (auto& item : pending)
        {
            const auto result = awaitIngress(item);
            EXPECT_FALSE(result);
        }
        ASSERT_TRUE(until([&] { return authority->stats().stopped; })
        );
        EXPECT_TRUE(authority->stats().journal.closed);
        EXPECT_EQ(authority->stats().pending, 0u);
        EXPECT_EQ(authority->stats().roomPending, 0u);
        EXPECT_EQ(*callbacks, 0u);
        EXPECT_EQ(
            lease(*authority->snapshot(), 7),
            lease(*before, 7)
        );
        EXPECT_EQ(
            authority->snapshot()
                ->directory->find(ids[0])
                ->nextSequence,
            before->directory->find(ids[0])->nextSequence
        );
        if (walFailure)
        {
            EXPECT_TRUE(authority->stats().failed);
            EXPECT_EQ(authority->snapshot(), before);
        }
    }
};

TEST_F(
    IngressQosTest,
    PressureRejectsOnlyOwningMemberAndOtherRoomsReachRealApply
)
{
    config.maxRoomPending = 64;
    const auto ids = populatedRooms();
    const auto before = authority->snapshot();
    holdWal();
    ReleaseWal release;
    auto writing = blocker();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    std::vector<PendingIngress> hot;
    for (unsigned n = 1; n <= 64; ++n)
        hot.push_back(enqueue(input(ids[0], 7, n)));
    auto callbacks = std::make_shared<unsigned>(0);
    capacity(input(ids[0], 8, 1), callbacks);
    capacity(input(ids[1], 9, 1), callbacks);
    EXPECT_EQ(authority->stats().ingressQosActivated, 0u);
    capacity(input(ids[0], 7, 65), callbacks);
    EXPECT_EQ(authority->stats().ingressQosActivated, 1u);
    EXPECT_EQ(authority->stats().ingressQosRejected, 1u);
    RecordProperty(
        "global_pressure_hot_qos_activated",
        std::to_string(authority->stats().ingressQosActivated)
    );
    RecordProperty(
        "global_pressure_hot_qos_rejected",
        std::to_string(authority->stats().ingressQosRejected)
    );
    EXPECT_EQ(authority->stats().roomPending, 64u);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(lease(*authority->snapshot(), 7), lease(*before, 7));
    for (auto& item : hot)
    {
        EXPECT_FALSE(item.result->has_value());
        item.cancel();
    }
    EXPECT_EQ(authority->stats().roomPending, 64u);
    authority->requestTick();
    unblockSync();
    EXPECT_TRUE(await(writing));
    for (auto& item : hot)
    {
        const auto result = awaitIngress(item);
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), Authority::Error::Cancelled);
    }
    ASSERT_TRUE(until(
        [&]
        {
            return authority->stats().pending == 0 &&
                   !authority->stats().writeInFlight;
        }
    ));
    const auto drained = authority->snapshot();
    auto first = enqueue(input(ids[0], 7, 65));
    // The actual refusal of 65 fences larger sequences. Exact retries
    // remain possible, but cancelled 1..64 are never declared
    // Applied.
    auto second = enqueue(input(ids[0], 7, 65));
    capacity(input(ids[0], 7, 66), callbacks);
    capacity(input(ids[0], 7, 67), callbacks);
    auto malformed = input(ids[0], 7, 68);
    malformed.actorIncarnation = malformed.membershipEpoch =
        malformed.sequence = 0;
    malformed.dx = 99;
    capacity(malformed, callbacks);
    auto readyHot = ingress(ids[0], 7);
    readyHot.transportLease = 100ms;
    capacity(readyHot, callbacks);
    auto sameRoom = enqueue(input(ids[0], 8, 1));
    auto otherRoom = enqueue(input(ids[1], 9, 1));
    auto readyOther = enqueue(ingress(ids[0], 8));
    auto stale = input(ids[0], 7, 69);
    ++stale.sessionEpoch;
    stale.transportLease = 100ms;
    auto unauthorized = enqueue(stale);
    EXPECT_EQ(authority->stats().ingressQosActivated, 1u);
    EXPECT_EQ(authority->snapshot(), drained);
    EXPECT_EQ(*callbacks, 0u);
    authority->requestTick();
    auto a = awaitIngress(first), b = awaitIngress(second),
         c = awaitIngress(sameRoom), d = awaitIngress(otherRoom),
         e = awaitIngress(readyOther),
         denied = awaitIngress(unauthorized);
    for (const auto* result : {&a, &b, &c, &d, &e})
    {
        ASSERT_TRUE(*result);
        ASSERT_TRUE((*result)->commit.reply);
        ASSERT_TRUE((*result)->receipt);
    }
    ASSERT_TRUE(denied);
    ASSERT_FALSE(denied->commit.reply);
    EXPECT_EQ(
        denied->commit.reply.error(),
        arena::protocol::ERR_UNAUTHENTICATED
    );
    EXPECT_FALSE(denied->receipt);
    EXPECT_EQ(
        lease(*denied->commit.committed, 7),
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.now().time_since_epoch() + 30s
        )
            .count()
    );
    EXPECT_EQ(authority->stats().ingressQosActivated, 1u);
    EXPECT_EQ(*callbacks, 0u);
    // Real Runtime execution consumes the outstanding earlier cutoff,
    // then a new cutoff containing the normal members' Inputs.
    for (const auto id : ids)
    {
        auto pending = applyAcceptedCutoff(id);
        ASSERT_TRUE(await(pending));
    }
    pulse(ids);
    for (const auto id : ids)
    {
        auto pending = applyAcceptedCutoff(id);
        ASSERT_TRUE(await(pending));
    }
    const auto applied = authority->snapshot();
    for (const auto& [id, player] :
         {std::pair{ids[0], std::uint64_t{8}},
          std::pair{ids[1], std::uint64_t{9}}})
    {
        const auto& actor = applied->roomImages.at(id)->actor;
        const auto normal = std::find_if(
            actor.players.begin(),
            actor.players.end(),
            [&](const auto& value)
            { return value.member.playerId.value() == player; }
        );
        ASSERT_NE(normal, actor.players.end());
        EXPECT_EQ(normal->sequence, 1u);
    }
    const auto& hotActor = applied->roomImages.at(ids[0])->actor;
    const auto unchangedHot = std::find_if(
        hotActor.players.begin(),
        hotActor.players.end(),
        [](const auto& player)
        { return player.member.playerId == PlayerId{7}; }
    );
    ASSERT_NE(unchangedHot, hotActor.players.end());
    EXPECT_EQ(unchangedHot->sequence, 0u)
        << "Admission must not resynchronize the cancelled input "
           "prefix to 65";
    EXPECT_TRUE(applied->directory->find(ids[0])
                    ->receipts
                    .at(std::to_string(c->receipt->sequence))
                    .applied);
    EXPECT_TRUE(applied->directory->find(ids[1])
                    ->receipts
                    .at(std::to_string(d->receipt->sequence))
                    .applied);
}

class IngressPrefixTest : public IngressQosTest
{
protected:
    std::uint64_t sequence(RoomIdentity id, std::uint64_t player)
    {
        for (const auto& entry :
             authority->snapshot()->roomImages.at(id)->actor.players)
            if (entry.member.playerId.value() == player)
                return entry.sequence;
        throw std::runtime_error("prefix fixture member missing");
    }

    Pending typedApply(RoomIdentity id)
    {
        const auto source = authority->snapshot();
        const auto* route = source->directory->find(id);
        auto cutoff = std::find_if(
            route->inbox.begin(),
            route->inbox.end(),
            [](const auto& entry)
            { return entry.operation.kind == RoomIngressKind::Tick; }
        );
        if (cutoff == route->inbox.end())
            throw std::runtime_error("prefix cutoff missing");
        auto context = service::room::wire::decodeCutoff(
            cutoff->operation.payload
        );
        if (!context)
            throw std::runtime_error("prefix cutoff invalid");
        for (auto it = route->inbox.begin(); it != cutoff; ++it)
        {
            auto command = service::room::wire::decodeCommand(
                it->operation.payload
            );
            if (!command)
                throw std::runtime_error("prefix command invalid");
            context->commands.push_back(std::move(*command));
        }
        auto proposal = service::room::RoomRuntime::step(
            *source->roomImages.at(id),
            *context
        );
        if (!proposal)
            throw std::runtime_error("prefix real runtime rejected");
        auto applied = prepareAcceptedCutoff(id);
        for (std::size_t i = 0; i < context->commands.size(); ++i)
        {
            const auto& actual = proposal->results[i];
            if (actual.error || !actual.input)
                throw std::runtime_error(
                    "prefix expected real Input result"
                );
            arena::room::CommandResult result;
            result.set_input(
                static_cast<arena::room::InputStatus>(*actual.input)
            );
            auto reply = encodeRoomReply(
                context->commands[i],
                result,
                proposal->image
            );
            if (!reply)
                throw std::runtime_error(
                    "prefix real public reply rejected"
                );
            applied.replies[i].response = reply->SerializeAsString();
        }
        return submit(
            [applied](auto& work, auto capture)
            {
                work.roomChanges.push_back(applied);
                capture(pong());
            }
        );
    }

    arena::protocol::RoomInputStatus result(
        RoomIdentity id, const Authority::RoomIngressReceipt& receipt
    )
    {
        const auto& saved = authority->snapshot()
                                ->directory->find(id)
                                ->receipts.at(
                                    std::to_string(receipt.sequence)
                                );
        if (!saved.applied)
            throw std::runtime_error("prefix receipt not durable");
        arena::protocol::Envelope reply;
        if (!reply.ParseFromString(saved.response) ||
            !reply.has_room_input_response())
            throw std::runtime_error(
                "prefix actual Input reply missing"
            );
        return reply.room_input_response().result();
    }
};

TEST_F(
    IngressPrefixTest,
    RealRefusalFencesSuccessorsUntilMissingInputIsDurablyApplied
)
{
    config.maxRoomPending = 64;
    const auto ids = populatedRooms();
    holdWal();
    ReleaseWal release;
    auto writing = blocker();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    std::vector<PendingIngress> prefix;
    for (unsigned n = 1; n <= 64; ++n)
        prefix.push_back(enqueue(input(ids[0], 7, n)));
    const auto callbacks = std::make_shared<unsigned>(0);
    capacity(input(ids[0], 7, 65), callbacks);
    capacity(input(ids[1], 9, 1), callbacks);
    authority->requestTick();
    unblockSync();
    ASSERT_TRUE(await(writing));
    for (auto& pending : prefix)
    {
        const auto accepted = awaitIngress(pending);
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(accepted->receipt);
    }
    for (const auto id : ids)
    {
        auto applied = typedApply(id);
        ASSERT_TRUE(await(applied));
    }
    ASSERT_EQ(sequence(ids[0], 7), 64u);
    ASSERT_EQ(authority->stats().roomPending, 0u);
    // Actual capacity has returned, but larger Inputs cannot
    // repair 65.
    capacity(input(ids[0], 7, 66), callbacks);
    auto missing = enqueue(input(ids[0], 7, 65));
    auto unrelated = enqueue(input(ids[1], 9, 1));
    authority->requestTick();
    auto accepted = awaitIngress(missing);
    const auto other = awaitIngress(unrelated);
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(accepted->receipt);
    ASSERT_TRUE(other);
    ASSERT_TRUE(other->receipt);
    EXPECT_EQ(sequence(ids[0], 7), 64u);
    capacity(input(ids[0], 7, 66), callbacks);
    holdWal();
    auto applied = typedApply(ids[0]);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(sequence(ids[0], 7), 64u);
    capacity(input(ids[0], 7, 66), callbacks);
    unblockSync();
    ASSERT_TRUE(await(applied));
    EXPECT_EQ(sequence(ids[0], 7), 65u);
    EXPECT_EQ(
        result(ids[0], *accepted->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    auto appliedOther = typedApply(ids[1]);
    ASSERT_TRUE(await(appliedOther));
    EXPECT_EQ(sequence(ids[1], 9), 1u);
    EXPECT_EQ(
        result(ids[1], *other->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    auto successor = enqueue(input(ids[0], 7, 66));
    authority->requestTick();
    auto final = awaitIngress(successor);
    ASSERT_TRUE(final);
    ASSERT_TRUE(final->receipt);
    auto finalApply = typedApply(ids[0]);
    ASSERT_TRUE(await(finalApply));
    EXPECT_EQ(sequence(ids[0], 7), 66u);
    EXPECT_EQ(
        result(ids[0], *final->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(*callbacks, 0u);
}

TEST_F(
    IngressPrefixTest,
    RefusalInboxScanIsOncePerMemberAndExactCommittedPublication
)
{
    const auto ids = populatedRooms();
    auto two = enqueue(input(ids[0], 7, 2));
    auto one = enqueue(input(ids[0], 7, 1));
    authority->requestTick();
    ASSERT_TRUE(awaitIngress(two));
    ASSERT_TRUE(awaitIngress(one));
    const auto source = authority->snapshot();
    ASSERT_EQ(sequence(ids[0], 7), 0u);
    const auto now = Authority::Clock::time_point{} + 10s;
    Policy policy;
    auto value = input(ids[0], 7, 1);
    auto loans = own(policy, source, value, now);
    ASSERT_TRUE(policy.admit(source, value, true, now).activated);
    EXPECT_EQ(policy.refusalInboxScans(), 0u)
        << "Already-reserved sequence must use the cheap comparison";
    for (const auto& loan : loans)
        policy.release(loan);
    auto a = policy.admit(source, value, false, now);
    auto b = policy.admit(source, value, false, now);
    ASSERT_TRUE(a.loan);
    ASSERT_TRUE(b.loan);
    for (std::uint64_t n = 1000; n < 2000; ++n)
        EXPECT_TRUE(
            policy.admit(source, input(ids[0], 7, n), false, now)
                .rejected
        );
    EXPECT_EQ(policy.refusalInboxScans(), 1u);
    const auto published = call(
        [](auto& work, auto capture)
        {
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            capture(pong());
        }
    );
    ASSERT_NE(published.committed, source);
    for (std::uint64_t n = 1000; n < 2000; ++n)
        EXPECT_TRUE(policy
                        .admit(
                            published.committed,
                            input(ids[0], 7, n),
                            false,
                            now
                        )
                        .rejected);
    EXPECT_EQ(policy.refusalInboxScans(), 2u);
    // The cached maximum still recognizes the exact missing sequence.
    EXPECT_TRUE(policy
                    .admit(
                        published.committed,
                        input(ids[0], 7, 3),
                        false,
                        now
                    )
                    .rejected);
    policy.release(*a.loan);
    policy.release(*b.loan);
    EXPECT_TRUE(policy
                    .admit(
                        published.committed,
                        input(ids[0], 7, 4),
                        false,
                        now + 2s
                    )
                    .rejected);
    // Continuing fenced traffic must preserve the original quiet
    // policy.
    auto missing = policy.admit(
        published.committed,
        input(ids[0], 7, 3),
        false,
        now + 2s
    );
    auto retry = policy.admit(
        published.committed,
        input(ids[0], 7, 3),
        false,
        now + 2s
    );
    ASSERT_TRUE(missing.loan);
    ASSERT_TRUE(retry.loan);
    EXPECT_TRUE(policy
                    .admit(
                        published.committed,
                        input(ids[0], 7, 3),
                        false,
                        now + 2s
                    )
                    .rejected);
    EXPECT_EQ(policy.refusalInboxScans(), 2u);
    policy.release(*missing.loan);
    policy.release(*retry.loan);
}

TEST_F(
    IngressPrefixTest,
    HealthyOutOfOrderAndCanonicalGapKeepTheirOriginalRuntimeResults
)
{
    const auto ids = populatedRooms();
    auto second = enqueue(input(ids[0], 7, 2));
    auto first = enqueue(input(ids[0], 7, 1));
    authority->requestTick();
    const auto a = awaitIngress(first), b = awaitIngress(second);
    ASSERT_TRUE(a);
    ASSERT_TRUE(a->receipt);
    ASSERT_TRUE(b);
    ASSERT_TRUE(b->receipt);
    auto both = typedApply(ids[0]);
    ASSERT_TRUE(await(both));
    EXPECT_EQ(sequence(ids[0], 7), 2u);
    EXPECT_EQ(
        result(ids[0], *a->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    EXPECT_EQ(
        result(ids[0], *b->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
    auto ahead = enqueue(input(ids[0], 7, 4));
    authority->requestTick();
    const auto gap = awaitIngress(ahead);
    ASSERT_TRUE(gap);
    ASSERT_TRUE(gap->receipt);
    auto rejected = typedApply(ids[0]);
    ASSERT_TRUE(await(rejected));
    EXPECT_EQ(sequence(ids[0], 7), 2u);
    EXPECT_EQ(
        result(ids[0], *gap->receipt),
        arena::protocol::ROOM_INPUT_GAP
    );
    auto missing = enqueue(input(ids[0], 7, 3));
    authority->requestTick();
    const auto accepted = awaitIngress(missing);
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(accepted->receipt);
    auto applied = typedApply(ids[0]);
    ASSERT_TRUE(await(applied));
    EXPECT_EQ(sequence(ids[0], 7), 3u);
    EXPECT_EQ(
        result(ids[0], *accepted->receipt),
        arena::protocol::ROOM_INPUT_APPLIED
    );
}

TEST_F(
    IngressQosTest,
    CancelledCompletionRetainsItsOwnPressureLoanUntilReturn
)
{
    config.maxRoomPending = 64;
    const auto ids = populatedRooms();
    const auto before = authority->snapshot();
    holdWal();
    ReleaseWal release;
    auto writing = blocker();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    auto observed = std::make_shared<bool>(false);
    auto callbacks = std::make_shared<unsigned>(0);
    PendingIngress first{
        std::make_shared<std::optional<IngressResult>>(),
        {}};
    const auto probe = input(ids[0], 7, 65);
    auto accepted = authority->submitIngress(
        input(ids[0], 7, 1),
        Authority::Clock::now() + 3s,
        [this, observed, callbacks, probe, result = first.result](
            IngressResult value
        )
        {
            EXPECT_FALSE(value);
            EXPECT_EQ(authority->stats().roomPending, 64u);
            EXPECT_EQ(authority->stats().ingressQosActivated, 0u);
            capacity(probe, callbacks);
            EXPECT_EQ(authority->stats().ingressQosActivated, 1u);
            EXPECT_EQ(authority->stats().ingressQosRejected, 1u);
            *observed = true;
            result->emplace(std::move(value));
        }
    );
    ASSERT_TRUE(accepted);
    first.cancel = std::move(*accepted);
    std::vector<PendingIngress> rest;
    for (unsigned n = 2; n <= 64; ++n)
        rest.push_back(enqueue(input(ids[0], 7, n)));
    first.cancel();
    for (auto& item : rest)
        item.cancel();
    authority->requestTick();
    EXPECT_EQ(authority->stats().roomPending, 64u);
    unblockSync();
    EXPECT_TRUE(await(writing));
    EXPECT_FALSE(awaitIngress(first));
    for (auto& item : rest)
        EXPECT_FALSE(awaitIngress(item));
    EXPECT_TRUE(*observed);
    EXPECT_EQ(*callbacks, 0u);
    ASSERT_TRUE(until([&] { return authority->stats().pending == 0; })
    );
    EXPECT_EQ(authority->stats().roomPending, 0u);
    EXPECT_EQ(lease(*authority->snapshot(), 7), lease(*before, 7));
}

TEST_F(
    IngressQosTest,
    StopDrainsPressuredPhysicalLoansWithoutPublishingInputs
)
{
    terminalLoans(false);
}
TEST_F(
    IngressQosTest,
    WalFailureRollsBackPressuredPhysicalLoansWithoutPublishingInputs
)
{
    terminalLoans(true);
}

TEST_F(
    IngressQosTest,
    PolicySharesReadyAndMalformedQuotaThenRecoversAfterQuiescence
)
{
    const auto ids = populatedRooms();
    const auto source = authority->snapshot();
    const auto now = Authority::Clock::time_point{} + 10s;
    Policy policy;
    const auto hot = input(ids[0], 7, 1);
    auto loans = own(policy, source, hot, now);
    auto normal = policy
                      .admit(source, input(ids[0], 8, 1), true, now);
    EXPECT_FALSE(normal.activated);
    EXPECT_FALSE(normal.rejected);
    EXPECT_FALSE(normal.loan);
    auto malformed = hot;
    malformed.actorIncarnation = malformed.membershipEpoch =
        malformed.sequence = 0;
    malformed.dx = 99;
    auto trigger = policy.admit(source, malformed, true, now);
    EXPECT_TRUE(trigger.activated);
    EXPECT_TRUE(trigger.rejected);
    EXPECT_FALSE(trigger.loan);
    EXPECT_TRUE(
        policy.admit(source, ingress(ids[0], 7), true, now + 2s)
            .rejected
    ) << "Quiet time cannot discard outstanding physical loans";
    for (const auto& loan : loans)
        policy.release(loan);
    const auto resumedTime = now + 2s;
    auto a = policy.admit(source, hot, false, resumedTime);
    auto b = policy.admit(
        source,
        ingress(ids[0], 7),
        false,
        resumedTime
    );
    ASSERT_TRUE(a.loan);
    ASSERT_TRUE(b.loan);
    EXPECT_TRUE(
        policy.admit(source, malformed, false, resumedTime).rejected
    );
    policy.release(*a.loan);
    policy.release(*b.loan);
    EXPECT_TRUE(
        policy.admit(source, hot, false, resumedTime + 49ms).rejected
    );
    auto next = policy.admit(source, hot, false, resumedTime + 75ms);
    ASSERT_TRUE(next.loan);
    policy.release(*next.loan);
    auto preservedFraction = policy.admit(
        source,
        ingress(ids[0], 7),
        false,
        resumedTime + 100ms
    );
    ASSERT_TRUE(preservedFraction.loan)
        << "The 25ms remainder at 75ms must not postpone the next "
           "20Hz credit";
    policy.release(*preservedFraction.loan);
    EXPECT_TRUE(
        policy.admit(source, hot, false, resumedTime + 100ms).rejected
    );
    const auto quiet = resumedTime + 1100ms;
    std::vector<Policy::Loan> recovered;
    for (unsigned n = 0; n < 3; ++n)
    {
        auto decision = policy.admit(source, hot, false, quiet);
        ASSERT_TRUE(decision.loan);
        EXPECT_FALSE(decision.rejected);
        recovered.push_back(*decision.loan);
    }
    for (const auto& loan : recovered)
        policy.release(loan);
    EXPECT_EQ(policy.retainedMembers(), 0u);
}

TEST_F(
    IngressQosTest,
    PolicyPreservesResumeAndSeparatesNewMembershipPhysicalLoans
)
{
    const auto ids = populatedRooms();
    const auto oldIntent = input(ids[0], 7, 1);
    const auto now = Authority::Clock::time_point{} + 10s;
    Policy policy;
    auto loans = own(policy, authority->snapshot(), oldIntent, now);
    ASSERT_TRUE(
        policy.admit(authority->snapshot(), oldIntent, true, now)
            .activated
    );
    for (const auto& loan : loans)
        policy.release(loan);
    auto a = policy
                 .admit(authority->snapshot(), oldIntent, false, now);
    auto b = policy
                 .admit(authority->snapshot(), oldIntent, false, now);
    ASSERT_TRUE(a.loan);
    ASSERT_TRUE(b.loan);
    policy.release(*a.loan);
    policy.release(*b.loan);
    const auto unfrozen = authority->snapshot()->directory->find(
        ids[0]
    );
    call(
        [id = ids[0],
         epoch = unfrozen->ownerEpoch](auto& work, auto capture)
        {
            const auto* route = work.base->directory->find(id);
            const auto deadline = std::chrono::duration_cast<
                                      std::chrono::nanoseconds>(
                                      work.now.time_since_epoch() + 5s
            )
                                      .count();
            work.roomChanges.push_back(
                RoomPrepare{id, epoch, 1, "worker-b", deadline}
            );
            work.roomChanges.push_back(RoomFreeze{id, 1, false});
            work.roomChanges.push_back(RoomFrozen{
                id,
                1,
                roomImageFingerprint(id, route->image)});
            capture(pong());
        }
    );
    ASSERT_EQ(
        authority->snapshot()
            ->directory->find(ids[0])
            ->handoff->phase,
        RoomMigrationPhase::Frozen
    );
    EXPECT_TRUE(
        policy.admit(authority->snapshot(), oldIntent, false, now)
            .rejected
    );
    EXPECT_EQ(policy.retainedMembers(), 1u)
        << "Frozen ownership still retains the same logical member";
    call(
        [id = ids[0]](auto& work, auto capture)
        {
            work.roomChanges.push_back(RoomAbort{id, 1});
            capture(pong());
        }
    );
    EXPECT_TRUE(
        policy.admit(authority->snapshot(), oldIntent, false, now)
            .rejected
    );
    EXPECT_EQ(policy.retainedMembers(), 1u);
    const auto disconnected = binding(7);
    call(
        [disconnected](auto& work, auto capture)
        {
            work.online->detach(disconnected);
            auto* transports = work.meta.mutable_transports();
            for (int n = transports->size(); n-- > 0;)
                if (transports->Get(n).player_id() == 7)
                    transports->DeleteSubrange(n, 1);
            capture(pong());
        }
    );
    const auto detached = policy.admit(
        authority->snapshot(),
        oldIntent,
        false,
        now
    );
    EXPECT_FALSE(detached.loan);
    EXPECT_FALSE(detached.rejected);
    EXPECT_EQ(policy.retainedMembers(), 1u)
        << "Detached/Grace still owns the same logical membership";
    const auto resumed = resume(ids[0]);
    EXPECT_NE(resumed.sessionEpoch, oldIntent.sessionEpoch);
    EXPECT_NE(
        resumed.externalConnection,
        oldIntent.externalConnection
    );
    EXPECT_EQ(resumed.membershipEpoch, oldIntent.membershipEpoch);
    EXPECT_TRUE(policy
                    .admit(authority->snapshot(), resumed, false, now)
                    .rejected);
    const auto stale = policy.admit(
        authority->snapshot(),
        oldIntent,
        false,
        now
    );
    EXPECT_FALSE(stale.rejected);
    EXPECT_FALSE(stale.activated);
    EXPECT_FALSE(stale.loan);
    EXPECT_EQ(policy.retainedMembers(), 1u);
    auto oldPhysical = policy.admit(
        authority->snapshot(),
        resumed,
        false,
        now + 50ms
    );
    ASSERT_TRUE(oldPhysical.loan);
    const auto current = binding(7);
    call(
        [current, id = ids[0]](auto& work, auto capture)
        {
            if (!work.online->leaveRoom(current) ||
                !work.online->joinRoom(current, RoomId{id.room}))
                throw std::runtime_error(
                    "real membership generation replacement failed"
                );
            capture(pong());
        }
    );
    const auto replacement = input(ids[0], 7, 1);
    ASSERT_NE(replacement.membershipEpoch, resumed.membershipEpoch);
    auto fresh = own(
        policy,
        authority->snapshot(),
        replacement,
        now + 50ms
    );
    EXPECT_EQ(policy.retainedMembers(), 2u);
    policy.release(*oldPhysical.loan);
    EXPECT_EQ(policy.retainedMembers(), 1u);
    auto triggered = policy.admit(
        authority->snapshot(),
        replacement,
        true,
        now + 50ms
    );
    EXPECT_TRUE(triggered.activated
    ) << "Old loan must not decrement the new generation's 64 loans";
    EXPECT_TRUE(triggered.rejected);
    for (const auto& loan : fresh)
        policy.release(loan);
    const auto first = binding(7), second = binding(8);
    call(
        [first, second, id = ids[0]](auto& work, auto capture)
        {
            if (!work.online->leaveRoom(first) ||
                !work.online->leaveRoom(second))
                throw std::runtime_error(
                    "retired room membership release failed"
                );
            const auto* route = work.base->directory->find(id);
            work.roomChanges.push_back(RoomRetire{
                id,
                route->owner,
                route->ownerEpoch,
                route->image.cursor,
                roomImageFingerprint(id, route->image)});
            capture(pong());
        }
    );
    auto other = policy.admit(
        authority->snapshot(),
        input(ids[1], 9, 1),
        false,
        now + 50ms
    );
    ASSERT_TRUE(other.loan);
    EXPECT_EQ(policy.retainedMembers(), 1u);
    policy.release(*other.loan);
    EXPECT_EQ(policy.retainedMembers(), 0u);
}

TEST_F(
    IngressQosTest,
    PolicyRefundsOnlyAdmissionRollbackAndNeverCachesAuthorization
)
{
    const auto ids = populatedRooms();
    const auto source = authority->snapshot();
    const auto value = input(ids[0], 7, 1);
    const auto now = Authority::Clock::time_point{} + 10s;
    Policy policy;
    auto reverse = value;
    reverse.sequence = 2;
    auto reversed = policy.admit(source, reverse, false, now);
    auto first = policy.admit(source, value, false, now);
    auto conflict = value;
    conflict.dx = -1;
    auto conflicting = policy.admit(source, conflict, false, now);
    ASSERT_TRUE(reversed.loan);
    ASSERT_TRUE(first.loan);
    ASSERT_TRUE(conflicting.loan);
    policy.release(*reversed.loan);
    policy.release(*first.loan);
    policy.release(*conflicting.loan);
    auto loans = own(policy, source, value, now);
    ASSERT_TRUE(policy.admit(source, value, true, now).activated);
    for (const auto& loan : loans)
        policy.release(loan);
    auto a = policy.admit(source, value, false, now),
         b = policy.admit(source, value, false, now);
    ASSERT_TRUE(a.loan);
    ASSERT_TRUE(b.loan);
    policy.release(*a.loan, true);
    auto retry = policy.admit(source, ingress(ids[0], 7), false, now);
    ASSERT_TRUE(retry.loan);
    policy.release(*retry.loan);
    policy.release(*b.loan);
    EXPECT_TRUE(policy.admit(source, value, false, now).rejected);
    auto invalid = value;
    ++invalid.sessionEpoch;
    const auto unknown = policy.admit(source, invalid, false, now);
    EXPECT_FALSE(unknown.loan);
    EXPECT_FALSE(unknown.rejected);
    EXPECT_FALSE(unknown.activated);
    EXPECT_EQ(policy.retainedMembers(), 1u);
}

#include "../../services/lobby/src/MetadataFirstIndex.h"

TEST_F(
    MetadataRoomIndexTest,
    UnorderedManagedRegistryNormalizesOnlyAfterWalAndReopens
)
{
    const auto last = seedThousand();
    const auto original = authority->snapshot();
    const auto canonicalCore = encodeCoreCheckpoint(original->core);
    ASSERT_TRUE(canonicalCore);
    const auto canonicalMeta = original->meta.SerializeAsString();
    auto shuffled = original->core;
    std::reverse(
        shuffled.registry.entries.begin(),
        shuffled.registry.entries.end()
    );
    std::reverse(
        shuffled.registry.rooms.begin(),
        shuffled.registry.rooms.end()
    );
    for (auto& room : shuffled.registry.rooms)
        std::reverse(room.players.begin(), room.players.end());
    ASSERT_TRUE(OnlineRegistry::validateCheckpoint(
        shuffled.registry,
        config.registry
    ));
    const auto shuffledCore = encodeCoreCheckpoint(shuffled);
    ASSERT_TRUE(shuffledCore);
    ASSERT_NE(*shuffledCore, *canonicalCore);
    close();

    std::map<std::string, std::string> expectedValues;
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        for (const auto& [key, value] : journal.snapshot()->values)
            expectedValues.emplace(key, value);
        ASSERT_EQ(
            expectedValues.at("authority/core"),
            *canonicalCore
        );
        ASSERT_EQ(expectedValues.at("authority/meta"), canonicalMeta);
        const auto seeded = std::make_shared<
            std::optional<AtomicJournal::Result>>();
        ASSERT_TRUE(journal.commit(
            journal.snapshot()->revision,
            {{"authority/core", *shuffledCore}},
            [seeded](auto result)
            { seeded->emplace(std::move(result)); }
        ));
        ASSERT_TRUE(until([&] { return seeded->has_value(); }));
        ASSERT_TRUE(**seeded);
        journal.stop();
        ASSERT_TRUE(until([&] { return journal.stats().closed; }));
    }
    open();
    const auto recovered = authority->snapshot();
    ASSERT_EQ(recovered->roomImages.size(), 1000U);
    ASSERT_EQ(recovered->meta.transports_size(), 2000);
    ASSERT_EQ(encodeCoreCheckpoint(recovered->core), shuffledCore);
    ASSERT_EQ(recovered->meta.SerializeAsString(), canonicalMeta);
    ASSERT_EQ(
        recovered->core.registry.entries.front().snapshot.playerId,
        original->core.registry.entries.back().snapshot.playerId
    );
    ASSERT_EQ(
        recovered->core.registry.rooms.front().roomId,
        original->core.registry.rooms.back().roomId
    );
    {
        std::lock_guard lock(syncMutex);
        releaseSync = false;
        syncHeld = false;
        holdNextSync = true;
    }
    struct ReleaseHeldWal
    {
        ~ReleaseHeldWal()
        {
            unblockSync();
        }
    } releaseHeldWal;
    auto pending = submit([](auto&, auto capture) { capture(pong()); }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), recovered);
    EXPECT_EQ(encodeCoreCheckpoint(recovered->core), shuffledCore);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto normalized = committed->committed;
    EXPECT_EQ(normalized->revision, recovered->revision + 1);
    EXPECT_EQ(encodeCoreCheckpoint(normalized->core), canonicalCore);
    EXPECT_EQ(normalized->meta.SerializeAsString(), canonicalMeta);
    EXPECT_EQ(
        normalized->directory->find(last)->image,
        recovered->directory->find(last)->image
    );
    EXPECT_EQ(encodeCoreCheckpoint(recovered->core), shuffledCore);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_TRUE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    close();
    open();
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core),
        canonicalCore
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        canonicalMeta
    );
    EXPECT_EQ(authority->snapshot()->roomImages.size(), 1000U);
    close();
    {
        AtomicJournal journal(context.get_executor(), config.journal);
        const std::map<std::string, std::string> actualValues(
            journal.snapshot()->values.begin(),
            journal.snapshot()->values.end()
        );
        EXPECT_EQ(actualValues, expectedValues);
        journal.stop();
        EXPECT_TRUE(until([&] { return journal.stats().closed; }));
    }
}

TEST(
    MetadataFirstIndexTest,
    FixedSeedFirstOccurrenceMatchesEmplaceWithoutReordering
)
{
    using Row = std::pair<std::uint64_t, std::uint64_t>;
    const auto max = std::numeric_limits<std::uint64_t>::max();
    std::vector<std::vector<std::uint64_t>> keys{
        {},
        {max},
        {0, max, 0, max},
        {9, 3, 9, 1, 3, 9},
        {max, max - 1, 1, max, 0, max - 1}};
    std::mt19937_64 random(0x37f1a7ULL);
    for (unsigned sample = 0; sample < 256; ++sample)
    {
        std::vector<std::uint64_t> values;
        const auto size = random() % 129;
        for (std::size_t i = 0; i < size; ++i)
        {
            const auto value = random();
            values.push_back(value % 7 == 0 ? max : value % 31);
        }
        keys.push_back(std::move(values));
    }
    std::size_t lookups = 0;
    for (std::size_t sample = 0; sample < keys.size(); ++sample)
    {
        SCOPED_TRACE(sample);
        std::vector<Row> source;
        for (const auto key : keys[sample])
            source.emplace_back(key, source.size());
        const auto unchanged = source;
        std::map<std::uint64_t, const Row*> oracle;
        for (const auto& value : source)
            oracle.emplace(value.first, &value);
        const service::lobby::detail::MetadataFirstIndex<Row> index(
            source,
            [](const Row& value) { return value.first; }
        );
        auto queries = keys[sample];
        for (std::uint64_t key = 0; key < 33; ++key)
            queries.push_back(key);
        queries.insert(queries.end(), {max, max - 1, max - 2});
        for (const auto key : queries)
        {
            ++lookups;
            const auto expected = oracle.find(key);
            const auto actual = index.find(key);
            if (expected == oracle.end())
                EXPECT_EQ(actual, index.end()) << key;
            else
            {
                ASSERT_NE(actual, index.end()) << key;
                EXPECT_EQ(actual->first, key);
                EXPECT_EQ(actual->second, expected->second);
            }
        }
        EXPECT_EQ(source, unchanged);
    }
    ::testing::Test::RecordProperty(
        "fixed_seed_arrays",
        std::to_string(keys.size())
    );
    ::testing::Test::RecordProperty(
        "first_occurrence_lookups",
        std::to_string(lookups)
    );
}

TEST_F(
    LobbyAuthorityTest,
    NearFourMiBOverlayDefersLargeCutoffWithoutLosingItsDurableSequence
)
{
    config.directoryLimits.maxCommands = 1024;
    open();
    const auto large = manual(55), small = manual(56);
    login(9, large.room);
    login(10, small.room);
    milliseconds += 50;
    authority->requestTick();
    const auto hasTick = [](const auto& snapshot, RoomIdentity id)
    {
        const auto* room = snapshot->directory->find(id);
        return std::any_of(
            room->inbox.begin(),
            room->inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
    };
    ASSERT_TRUE(until(
        [&]
        {
            return hasTick(authority->snapshot(), large) &&
                   hasTick(authority->snapshot(), small);
        }
    ));
    const auto warm = authority->snapshot();
    const auto tickPayload = [&](RoomIdentity id)
    {
        const auto* route = warm->directory->find(id);
        return std::find_if(
                   route->inbox.begin(),
                   route->inbox.end(),
                   [](const auto& input) {
                       return input.operation.kind ==
                              RoomIngressKind::Tick;
                   }
        )->operation.payload;
    };
    const std::array priorCutoffs{
        tickPayload(large),
        tickPayload(small)};
    auto warmLarge = applyAcceptedCutoff(large);
    ASSERT_TRUE(await(warmLarge));
    auto warmSmall = applyAcceptedCutoff(small);
    ASSERT_TRUE(await(warmSmall));
    ASSERT_EQ(
        authority->snapshot()
            ->roomImages.at(large)
            ->actor.players.size(),
        1u
    );
    ASSERT_EQ(
        authority->snapshot()
            ->roomImages.at(small)
            ->actor.players.size(),
        1u
    );
    std::vector<RoomDirectoryCommand> commands;
    const auto epoch = authority->snapshot()
                           ->directory->find(large)
                           ->ownerEpoch;
    for (std::uint64_t seq = 1; seq <= 64; ++seq)
    {
        auto input = workerCommand(
            large,
            service::room::RuntimeCommandKind::Input,
            9
        );
        input.sequence = seq;
        input.dx = 1;
        const auto encoded = service::room::wire::encodeCommand(input
        );
        ASSERT_TRUE(encoded);
        commands.emplace_back(RoomAccept{
            large,
            epoch,
            {"large-budget-input/" + std::to_string(seq),
             RoomIngressKind::Input,
             0,
             *encoded}});
    }
    call(
        [commands](auto& work, auto capture)
        {
            work.roomChanges = commands;
            capture(pong());
        }
    );
    const auto before = authority->snapshot();
    const auto largeSequence = before->directory->find(large)
                                   ->nextSequence;
    ASSERT_EQ(before->directory->find(large)->inbox.size(), 64u);
    ASSERT_FALSE(hasTick(before, large));
    ASSERT_FALSE(hasTick(before, small));
    const auto oldCore = encodeCoreCheckpoint(before->core).value();
    const auto originalMeta = before->meta.SerializeAsString();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    const auto lifetime = std::make_shared<int>(0);
    const auto firstKeys = std::make_shared<std::set<std::string>>();
    const auto
        measuredCosts = std::make_shared<std::array<std::size_t, 3>>(
        );
    struct ReleaseHeldWal
    {
        ~ReleaseHeldWal()
        {
            holdNextSync = false;
            unblockSync();
        }
    } releaseHeldWal;
    holdWal();
    auto accepted = authority->submit(
        [limit = config.journal.maxRecordBytes,
         limits = config.directoryLimits,
         boot = config.bootId,
         large,
         small,
         priorCutoffs,
         measuredCosts](auto& work, auto capture)
        {
            const auto& member = work.base->core.registry.entries
                                     .front()
                                     .snapshot;
            auto* receipt = work.meta.add_receipts();
            receipt->set_key("cutoff-byte-budget-padding");
            receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST);
            receipt->set_request_fingerprint(std::string(32, 'f'));
            receipt->set_player_id(member.playerId.value());
            receipt->set_session_id(member.sessionId.value());
            receipt->set_epoch(member.epoch);
            receipt->set_expires_nanos(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    work.now.time_since_epoch() + 60s
                )
                    .count()
            );
            arena::protocol::Envelope reply;
            reply.set_msg_id(arena::protocol::MSG_ERROR);
            reply.mutable_error()->set_code(
                arena::protocol::ERR_UNAVAILABLE
            );
            receipt->set_reply(reply.SerializeAsString());
            const auto core = encodeCoreCheckpoint(work.base->core)
                                  .value();
            const auto
                seed = 4 + std::string_view("authority/core").size() +
                       9 + core.size() +
                       std::string_view("authority/meta").size() + 9 +
                       work.meta.ByteSizeLong();
            if (seed + 4096 >= limit)
                throw std::runtime_error(
                    "cutoff padding qualification failed"
                );
            reply.mutable_error()->set_message(
                std::string(limit - seed - 4096, 'p')
            );
            receipt->set_reply(reply.SerializeAsString());
            RoomMigration query(limits, boot);
            const auto measure =
                [&](RoomIdentity id, std::size_t index)
            {
                auto cutoff = service::room::wire::decodeCutoff(
                    priorCutoffs[index]
                );
                if (!cutoff)
                    throw std::runtime_error(
                        "cutoff qualification decode failed"
                    );
                cutoff->nowNanos = std::chrono::duration_cast<
                                       std::chrono::nanoseconds>(
                                       work.now.time_since_epoch()
                )
                                       .count();
                cutoff->wallMillis = static_cast<std::uint64_t>(
                                         work.wallNow
                                     ) *
                                     1000;
                const auto
                    payload = service::room::wire::encodeCutoff(
                        *cutoff
                    );
                if (!payload)
                    throw std::runtime_error(
                        "cutoff qualification encode failed"
                    );
                const auto* route = work.base->directory->find(id);
                const auto logical = route->admittedTick + 1;
                const auto cost = query.acceptCost(
                    *work.base->directory,
                    RoomAccept{
                        id,
                        route->ownerEpoch,
                        {"tick/" + std::to_string(logical),
                         RoomIngressKind::Tick,
                         logical,
                         *payload}},
                    cutoff->nowNanos
                );
                if (!cost || !cost->roomValueBytes)
                    throw std::runtime_error(
                        "cutoff qualification cost failed"
                    );
                std::size_t bytes = cost->roomKey.size() +
                                    *cost->roomValueBytes + 9;
                if (cost->metadataWrite)
                    bytes += cost->metadataWrite->first.size() +
                             cost->metadataWrite->second + 9;
                return bytes;
            };
            const auto actualSeed = 4 +
                                    std::string_view("authority/core")
                                        .size() +
                                    9 + core.size() +
                                    std::string_view("authority/meta")
                                        .size() +
                                    9 + work.meta.ByteSizeLong();
            if (actualSeed >= limit)
                throw std::runtime_error(
                    "cutoff seed qualification exceeded journal"
                );
            (*measuredCosts)[0] = limit - actualSeed;
            (*measuredCosts)[1] = measure(small, 1);
            (*measuredCosts)[2] = measure(large, 0);
            if (actualSeed >= limit ||
                (*measuredCosts)[1] >= (*measuredCosts)[0] ||
                (*measuredCosts)[2] <= (*measuredCosts)[0])
                throw std::runtime_error(
                    "cutoff byte gap not qualified"
                );
            capture(pong());
        },
        Authority::Clock::now() + 3s,
        [this,
         result = pending.result,
         firstKeys,
         weak = std::weak_ptr<int>(lifetime)](Result value)
        {
            result->emplace(std::move(value));
            if (**result && !weak.expired())
            {
                *firstKeys = lastWalKeys(directory / "authority.wal");
                // Stop after the first real ACK so its deferred debt
                // can be reopened.
                authority->stop();
            }
        },
        true
    );
    ASSERT_TRUE(accepted);
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&] { return syncHeld.load() || pending.result->has_value(); }
    ));
    ASSERT_TRUE(syncHeld.load())
        << "remaining=" << (*measuredCosts)[0]
        << " small=" << (*measuredCosts)[1]
        << " large=" << (*measuredCosts)[2] << " error="
        << (pending.result->has_value() && !**pending.result
                ? static_cast<int>((**pending.result).error())
                : -1);
    EXPECT_LT((*measuredCosts)[1], (*measuredCosts)[0]);
    EXPECT_GT((*measuredCosts)[2], (*measuredCosts)[0]);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(encodeCoreCheckpoint(before->core).value(), oldCore);
    EXPECT_EQ(before->meta.SerializeAsString(), originalMeta);
    unblockSync();
    ASSERT_TRUE(until(
        [&] {
            return pending.result->has_value() &&
                   authority->stats().stopped;
        }
    ));
    ASSERT_TRUE(**pending.result);
    const auto first = (**pending.result)->committed;
    EXPECT_TRUE(hasTick(first, small));
    EXPECT_FALSE(hasTick(first, large));
    EXPECT_EQ(
        first->directory->find(large)->nextSequence,
        largeSequence
    );
    EXPECT_EQ(first->directory->find(large)->inbox.size(), 64u);
    EXPECT_TRUE(firstKeys->contains(
        "room-directory/room/" + std::to_string(small.room) + "/" +
        std::to_string(small.incarnation)
    ));
    EXPECT_FALSE(firstKeys->contains(
        "room-directory/room/" + std::to_string(large.room) + "/" +
        std::to_string(large.incarnation)
    ));
    const auto smallSequence = first->directory->find(small)
                                   ->nextSequence;
    close();
    open();
    EXPECT_FALSE(hasTick(authority->snapshot(), large));
    EXPECT_TRUE(hasTick(authority->snapshot(), small));
    EXPECT_EQ(
        authority->snapshot()->directory->find(large)->nextSequence,
        largeSequence
    );
    call(
        [](auto& work, auto capture)
        {
            auto* receipts = work.meta.mutable_receipts();
            for (int i = receipts->size(); i-- > 0;)
                if (receipts->Get(i).key() ==
                    "cutoff-byte-budget-padding")
                    receipts->DeleteSubrange(i, 1);
            capture(pong());
        }
    );
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(
        until([&] { return hasTick(authority->snapshot(), large); })
    );
    const auto final = authority->snapshot();
    EXPECT_EQ(
        final->directory->find(large)->nextSequence,
        largeSequence + 1
    );
    EXPECT_EQ(
        final->directory->find(small)->nextSequence,
        smallSequence
    );
    const auto* room = final->directory->find(large);
    const auto tick = std::find_if(
        room->inbox.begin(),
        room->inbox.end(),
        [](const auto& input)
        { return input.operation.kind == RoomIngressKind::Tick; }
    );
    ASSERT_NE(tick, room->inbox.end());
    EXPECT_EQ(tick->sequence, largeSequence);
    const auto savedCore = encodeCoreCheckpoint(final->core);
    const auto savedMeta = final->meta.SerializeAsString();
    close();
    open();
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core),
        savedCore
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        savedMeta
    );
    EXPECT_EQ(
        authority->snapshot()->directory->find(large)->nextSequence,
        largeSequence + 1
    );
}

TEST_F(
    LobbyAuthorityTest,
    CancelledOversizedPulseKeepsOriginalCancellationBeforeCapacity
)
{
    config.journal.maxRecordBytes = 4096;
    open();
    login(7);
    const auto before = authority->snapshot();
    const auto originalWal = bytes(directory / "authority.wal");
    const auto
        cancellation = std::make_shared<Authority::Cancellation>();
    const auto invoked = std::make_shared<unsigned>(0);
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submit(
        [cancellation, invoked](auto& work, auto capture)
        {
            ++*invoked;
            const auto& member = work.base->core.registry.entries
                                     .front()
                                     .snapshot;
            auto* receipt = work.meta.add_receipts();
            receipt->set_key("cancelled-oversized-overlay");
            receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST);
            receipt->set_request_fingerprint(std::string(32, 'c'));
            receipt->set_player_id(member.playerId.value());
            receipt->set_session_id(member.sessionId.value());
            receipt->set_epoch(member.epoch);
            receipt->set_expires_nanos(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    work.now.time_since_epoch() + 60s
                )
                    .count()
            );
            arena::protocol::Envelope reply;
            reply.set_msg_id(arena::protocol::MSG_ERROR);
            reply.mutable_error()->set_code(
                arena::protocol::ERR_UNAVAILABLE
            );
            reply.mutable_error()->set_message(std::string(8192, 'c')
            );
            receipt->set_reply(reply.SerializeAsString());
            (*cancellation)();
            capture(pong());
        },
        Authority::Clock::now() + 3s,
        [this, result = pending.result](Result value)
        {
            result->emplace(std::move(value));
            // Fence only subsequent independent maintenance after
            // this result.
            authority->stop();
        },
        true
    );
    ASSERT_TRUE(admitted);
    *cancellation = *admitted;
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&] {
            return pending.result->has_value() &&
                   authority->stats().stopped;
        }
    ));
    EXPECT_EQ(*invoked, 1u);
    ASSERT_FALSE(**pending.result);
    EXPECT_EQ(
        (**pending.result).error(),
        Authority::Error::Cancelled
    );
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(bytes(directory / "authority.wal"), originalWal);
    EXPECT_EQ(authority->stats().pending, 0u);
    EXPECT_TRUE(authority->stats().journal.closed);
}

TEST_F(
    TypedRoomIngressTest,
    GeneratedTickAfterInputWaitsForOneWalAndRecoversBothCommands
)
{
    open();
    const auto id = match();
    ready(id);
    const auto before = authority->snapshot();
    ASSERT_TRUE(before->directory->find(id)->inbox.empty());
    auto input = ingress(id);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 20s;
    auto pending = enqueue(input);
    milliseconds += 50;
    syncHeld = false;
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(lease(*before), lease(*authority->snapshot()));
    unblockSync();
    const auto committed = awaitIngress(pending);
    ASSERT_TRUE(committed);
    ASSERT_TRUE(committed->receipt);
    ASSERT_TRUE(committed->commit.reply);
    const auto after = committed->commit.committed;
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(route);
    ASSERT_EQ(route->inbox.size(), 2u);
    EXPECT_EQ(
        route->inbox.front().operation.kind,
        RoomIngressKind::Input
    );
    EXPECT_EQ(
        route->inbox.front().sequence,
        committed->receipt->sequence
    );
    EXPECT_EQ(
        route->inbox.back().operation.kind,
        RoomIngressKind::Tick
    );
    EXPECT_EQ(
        route->inbox.back().sequence,
        committed->receipt->sequence + 1
    );
    EXPECT_EQ(
        route->admittedTick,
        before->directory->find(id)->admittedTick + 1
    );
    EXPECT_EQ(after->roomImages.at(id), before->roomImages.at(id));
    EXPECT_EQ(
        lease(*after),
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.now().time_since_epoch() + 20s
        )
            .count()
    );
    const auto inputBytes = route->inbox.front().operation.payload;
    const auto tickBytes = route->inbox.back().operation.payload;
    const auto coreBytes = encodeCoreCheckpoint(after->core).value();
    const auto metaBytes = after->meta.SerializeAsString();
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(
        encodeCoreCheckpoint(recovered->core).value(),
        coreBytes
    );
    EXPECT_EQ(recovered->meta.SerializeAsString(), metaBytes);
    const auto* durable = recovered->directory->find(id);
    ASSERT_TRUE(durable);
    ASSERT_EQ(durable->inbox.size(), 2u);
    EXPECT_EQ(durable->inbox.front().operation.payload, inputBytes);
    EXPECT_EQ(durable->inbox.back().operation.payload, tickBytes);
    EXPECT_EQ(durable->nextSequence, route->nextSequence);
    auto applied = applyAcceptedCutoff(id);
    ASSERT_TRUE(await(applied));
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->logicalCutoff,
        before->roomImages.at(id)->logicalCutoff + 1
    );
    EXPECT_TRUE(
        authority->snapshot()->directory->find(id)->inbox.empty()
    );
}

TEST_F(
    LobbyAuthorityTest,
    GeneratedTickPreservesValidatedSettlementAckWhileInvalidPrefixStillRejects
)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match();
    ready(id);
    settlementIntent(id);
    const auto before = authority->snapshot();
    ASSERT_TRUE(before->directory->find(id)->inbox.empty());
    ASSERT_EQ(
        before->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
    auto invalid = submit(
        [](auto& work, auto capture)
        {
            auto* intent = work.meta.mutable_settlements(0);
            intent->set_attempts(1);
            intent->set_phase(
                arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
            );
            capture(pong());
        }
    );
    const auto rejected = await(invalid);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    service::room::RuntimeCommand ack;
    ack.kind = service::room::RuntimeCommandKind::SettlementAck;
    ack.matchId = before->roomImages.at(id)
                      ->managed->allocation.matchId;
    ack.committed = true;
    const auto encoded = service::room::wire::encodeCommand(ack);
    ASSERT_TRUE(encoded);
    const auto epoch = before->directory->find(id)->ownerEpoch;
    auto pending = submit(
        [id, epoch, payload = *encoded](auto& work, auto capture)
        {
            auto* intent = work.meta.mutable_settlements(0);
            intent->set_attempts(1);
            intent->set_phase(
                arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
            );
            intent->set_retention_deadline_nanos(
                work.now.time_since_epoch().count() + 30'000'000'000LL
            );
            work.roomChanges.push_back(RoomAccept{
                id,
                epoch,
                {"ack-proof",
                 RoomIngressKind::Settlement,
                 0,
                 payload}});
            capture(pong());
        },
        true
    );
    milliseconds += 50;
    syncHeld = false;
    holdWal();
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto after = committed->committed;
    const auto* route = after->directory->find(id);
    ASSERT_TRUE(route);
    ASSERT_EQ(route->inbox.size(), 2u);
    EXPECT_EQ(
        route->inbox.front().operation.kind,
        RoomIngressKind::Settlement
    );
    EXPECT_EQ(route->inbox.front().operation.payload, *encoded);
    EXPECT_EQ(
        route->inbox.back().operation.kind,
        RoomIngressKind::Tick
    );
    EXPECT_EQ(
        after->meta.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    EXPECT_EQ(after->roomImages.at(id), before->roomImages.at(id));
    const auto coreBytes = encodeCoreCheckpoint(after->core).value();
    const auto metaBytes = after->meta.SerializeAsString();
    const auto tickBytes = route->inbox.back().operation.payload;
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(
        encodeCoreCheckpoint(recovered->core).value(),
        coreBytes
    );
    EXPECT_EQ(recovered->meta.SerializeAsString(), metaBytes);
    const auto* durable = recovered->directory->find(id);
    ASSERT_TRUE(durable);
    ASSERT_EQ(durable->inbox.size(), 2u);
    EXPECT_EQ(durable->inbox.front().operation.payload, *encoded);
    EXPECT_EQ(durable->inbox.back().operation.payload, tickBytes);
    EXPECT_EQ(
        recovered->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
}

TEST_F(
    TypedRoomIngressTest,
    AcceptPruneAndEmptyShareImageMapOnlyAfterTheirRealWalAck
)
{
    open();
    const auto id = match();
    ready(id);
    // Ready setup needs three commands; recover with the original
    // two-command budget before the target transactions.
    close();
    config.directoryLimits.maxCommands = 2;
    open();
    auto lifetime = std::make_shared<int>(0);
    PendingIngress warm{
        std::make_shared<std::optional<IngressResult>>(),
        {}};
    syncHeld = false;
    auto admitted = authority->submitIngress(
        ingress(id, 8),
        Authority::Clock::now() + 3s,
        [this,
         result = warm.result,
         weak = std::weak_ptr<int>(lifetime)](IngressResult value)
        {
            result->emplace(std::move(value));
            if (!weak.expired())
            {
                // The first ACK arms the actual next batch, without a
                // second pulse or a late teardown rearm.
                holdWal();
            }
        }
    );
    ASSERT_TRUE(admitted);
    warm.cancel = std::move(*admitted);
    auto input = ingress(id);
    input.kind = Authority::RoomIngress::Kind::Input;
    input.sequence = 1;
    input.dx = 1;
    input.transportLease = 20s;
    auto pending = enqueue(input);
    milliseconds += 1;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&] { return warm.result->has_value() && syncHeld.load(); }
    ));
    auto warmed = awaitIngress(warm);
    ASSERT_TRUE(warmed);
    const auto before = warmed->commit.committed;
    const auto oldLease = lease(*before);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(lease(*authority->snapshot()), oldLease);
    unblockSync();
    auto accepted = awaitIngress(pending);
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(accepted->receipt);
    auto latest = accepted->commit.committed;
    EXPECT_EQ(&latest->core, &before->core);
    EXPECT_NE(&latest->meta, &before->meta);
    EXPECT_NE(lease(*latest), oldLease);
    EXPECT_EQ(&latest->roomImages, &before->roomImages);
    EXPECT_EQ(latest->roomImages.at(id), before->roomImages.at(id));
    EXPECT_EQ(lease(*before), oldLease);
    for (const bool empty : {false, true})
    {
        const auto prior = latest;
        Pending mutation{
            std::make_shared<std::optional<Result>>(),
            {}};
        holdWal();
        auto call = authority->submitRooms(
            {1, 1024},
            [id, empty](const auto&, auto, auto)
            {
                Authority::RoomDelta delta;
                if (!empty)
                {
                    delta.commands.push_back(RoomPruneReceipts{id});
                }
                delta.reply = pong();
                return delta;
            },
            Authority::Clock::now() + 3s,
            [result = mutation.result](Result value)
            { result->emplace(std::move(value)); }
        );
        ASSERT_TRUE(call);
        mutation.cancel = std::move(*call);
        ASSERT_TRUE(until([] { return syncHeld.load(); }));
        EXPECT_FALSE(mutation.result->has_value());
        EXPECT_EQ(authority->snapshot(), prior);
        unblockSync();
        auto result = await(mutation);
        ASSERT_TRUE(result);
        latest = result->committed;
        EXPECT_EQ(latest->revision, prior->revision + 1);
        EXPECT_EQ(&latest->roomImages, &prior->roomImages);
        EXPECT_EQ(
            latest->roomImages.at(id),
            before->roomImages.at(id)
        );
    }
    const auto core = encodeCoreCheckpoint(latest->core).value();
    const auto meta = latest->meta.SerializeAsString();
    const auto checkpoint = latest->directory->find(id)
                                ->image.checkpoint;
    const auto nextSequence = latest->directory->find(id)
                                  ->nextSequence;
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(encodeCoreCheckpoint(recovered->core).value(), core);
    EXPECT_EQ(recovered->meta.SerializeAsString(), meta);
    EXPECT_EQ(
        recovered->directory->find(id)->image.checkpoint,
        checkpoint
    );
    EXPECT_EQ(
        recovered->directory->find(id)->nextSequence,
        nextSequence
    );
    EXPECT_EQ(
        service::room::wire::encodeImage(*recovered->roomImages.at(id)
        )
            .value(),
        service::room::wire::encodeImage(*latest->roomImages.at(id))
            .value()
    );
}

TEST_F(
    LobbyAuthorityTest,
    MixedWorkerApplyAndMembershipRetireUseFreshImmutableImageMaps
)
{
    open();
    const auto first = manual(55);
    login(7, first.room);
    const auto second = manual(56);
    login(8, second.room);
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto view = authority->snapshot();
            return !view->directory->find(first)->inbox.empty() &&
                   !view->directory->find(second)->inbox.empty();
        }
    ));
    const auto before = authority->snapshot();
    const auto oldImage = before->roomImages.at(first);
    const auto oldBytes = service::room::wire::encodeImage(*oldImage)
                              .value();
    const auto oldChecksum = oldImage->actor.checksum;
    const auto applied = prepareAcceptedCutoff(first);
    holdWal();
    auto pending = submit(
        [applied, second](auto& work, auto capture)
        {
            // A pure Prune cannot make a mixed Apply transaction
            // eligible to reuse the old image map.
            work.roomChanges.push_back(applied);
            work.roomChanges.push_back(RoomPruneReceipts{second});
            capture(pong(applied.image.checksum));
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(before->roomImages.at(first), oldImage);
    unblockSync();
    auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto after = committed->committed;
    EXPECT_NE(&after->roomImages, &before->roomImages);
    EXPECT_NE(after->roomImages.at(first), oldImage);
    EXPECT_EQ(
        after->roomImages.at(first)->actor.checksum,
        applied.image.checksum
    );
    EXPECT_EQ(
        after->roomImages.at(first)->logicalCutoff,
        oldImage->logicalCutoff + 1
    );
    EXPECT_TRUE(after->directory->find(first)->inbox.empty());
    EXPECT_EQ(oldImage->actor.checksum, oldChecksum);
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldImage).value(),
        oldBytes
    );
    const auto route = *after->directory->find(first);
    const auto member = binding(7);
    holdWal();
    auto retiring = submit(
        [route, member](auto& work, auto capture)
        {
            if (!work.online->leaveRoom(member))
            {
                throw std::runtime_error(
                    "real manual member did not leave"
                );
            }
            work.roomChanges.push_back(RoomRetire{
                route.identity,
                route.owner,
                route.ownerEpoch,
                route.image.cursor,
                roomImageFingerprint(route.identity, route.image)});
            capture(pong());
        }
    );
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(retiring.result->has_value());
    EXPECT_EQ(authority->snapshot(), after);
    EXPECT_TRUE(authority->snapshot()->roomImages.contains(first));
    unblockSync();
    auto retired = await(retiring);
    ASSERT_TRUE(retired);
    const auto final = retired->committed;
    EXPECT_NE(&final->roomImages, &after->roomImages);
    EXPECT_FALSE(final->roomImages.contains(first));
    EXPECT_TRUE(final->roomImages.contains(second));
    EXPECT_EQ(
        final->directory->find(first)->lifecycle,
        RoomRouteLifecycle::Retired
    );
    EXPECT_TRUE(after->roomImages.contains(first));
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldImage).value(),
        oldBytes
    );
    const auto finalCore = encodeCoreCheckpoint(final->core).value();
    const auto finalMeta = final->meta.SerializeAsString();
    close();
    open();
    EXPECT_EQ(
        encodeCoreCheckpoint(authority->snapshot()->core).value(),
        finalCore
    );
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        finalMeta
    );
    EXPECT_FALSE(authority->snapshot()->roomImages.contains(first));
    EXPECT_TRUE(authority->snapshot()->roomImages.contains(second));
}

TEST_F(
    LobbyAuthorityTest,
    ImageMapCopyMoveAndMovedFromViewsOutliveSnapshotsWithoutParentChains
)
{
    static_assert(std::is_const_v<std::remove_reference_t<decltype((
                      std::declval<Authority::Snapshot&>().roomImages
                  ))>>);
    open();
    const auto id = manual();
    auto original = authority->snapshot();
    const auto* map = &original->roomImages;
    const auto imageBytes = service::room::wire::encodeImage(
                                *original->roomImages.at(id)
    )
                                .value();
    const auto coreBytes = encodeCoreCheckpoint(original->core)
                               .value();
    const auto metaBytes = original->meta.SerializeAsString();
    auto copied = std::make_unique<Authority::Snapshot>(*original);
    auto moved = std::make_unique<Authority::Snapshot>(
        std::move(*copied)
    );
    EXPECT_EQ(&copied->roomImages, map);
    EXPECT_EQ(&moved->roomImages, map);
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    auto result = await(pending);
    ASSERT_TRUE(result);
    const auto latest = result->committed;
    EXPECT_EQ(&latest->roomImages, map);
    std::weak_ptr<const Authority::Snapshot> obsolete = original;
    original.reset();
    close();
    EXPECT_TRUE(obsolete.expired());
    EXPECT_EQ(
        service::room::wire::encodeImage(*moved->roomImages.at(id))
            .value(),
        imageBytes
    );
    moved.reset();
    // Move preserves every borrowed immutable reference in its
    // source.
    EXPECT_EQ(&copied->roomImages, map);
    EXPECT_EQ(
        service::room::wire::encodeImage(*copied->roomImages.at(id))
            .value(),
        imageBytes
    );
    EXPECT_EQ(encodeCoreCheckpoint(copied->core).value(), coreBytes);
    EXPECT_EQ(copied->meta.SerializeAsString(), metaBytes);
    copied.reset();
    EXPECT_EQ(&latest->roomImages, map);
    EXPECT_EQ(
        service::room::wire::encodeImage(*latest->roomImages.at(id))
            .value(),
        imageBytes
    );
    EXPECT_TRUE(obsolete.expired());
}

TEST_F(
    LobbyAuthorityTest,
    RoomOnlySettlementWitnessSurvivesPruneAndGeneratedTick
)
{
    config.rooms.battleDurationTicks = 1;
    config.directoryLimits.receiptRetentionNanos = 1'000'000;
    open();
    const auto id = match();
    ready(id);
    settlementIntent(id);
    const auto settling = authority->snapshot();
    ASSERT_EQ(
        settling->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
    ASSERT_TRUE(settling->directory->find(id)->inbox.empty());
    service::room::RuntimeCommand ack;
    ack.kind = service::room::RuntimeCommandKind::SettlementAck;
    ack.matchId = settling->roomImages.at(id)
                      ->managed->allocation.matchId;
    ack.committed = true;
    const auto payload = service::room::wire::encodeCommand(ack);
    ASSERT_TRUE(payload);
    const auto epoch = settling->directory->find(id)->ownerEpoch;
    const auto witnessed =
        call(
            [id, epoch, payload = *payload](auto& work, auto capture)
            {
                auto* intent = work.meta.mutable_settlements(0);
                intent->set_attempts(1);
                intent->set_phase(arena::lobby_meta::
                                      SettlementDelivery::ACKNOWLEDGED
                );
                intent->set_retention_deadline_nanos(
                    work.now.time_since_epoch().count() +
                    30'000'000'000LL
                );
                work.roomChanges.push_back(RoomAccept{
                    id,
                    epoch,
                    {"inherit-witness",
                     RoomIngressKind::Settlement,
                     0,
                     payload}});
                capture(pong());
            }
        ).committed;
    ASSERT_EQ(
        witnessed->meta.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    ASSERT_EQ(witnessed->directory->find(id)->inbox.size(), 1u);
    // Expire applied Ready/Tick receipts without advancing Queue or
    // transport retention. The pending witness remains unprunable.
    milliseconds += 1;
    const auto expiredAt = std::chrono::duration_cast<
                               std::chrono::nanoseconds>(
                               config.now().time_since_epoch()
    )
                               .count();
    const auto* seeded = witnessed->directory->find(id);
    ASSERT_TRUE(std::any_of(
        seeded->receipts.begin(),
        seeded->receipts.end(),
        [expiredAt](const auto& row) {
            return row.second.applied &&
                   row.second.expiresAt <= expiredAt;
        }
    ));
    ASSERT_FALSE(seeded->receipts.at("inherit-witness").applied);
    EXPECT_LE(
        seeded->receipts.at("inherit-witness").expiresAt,
        expiredAt
    );
    const auto core = encodeCoreCheckpoint(witnessed->core).value();
    const auto meta = witnessed->meta.SerializeAsString();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    holdWal();
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto) {
            return Authority::RoomDelta{
                {RoomPruneReceipts{id}},
                pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), witnessed);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto controls = committed->committed;
    EXPECT_EQ(&controls->core, &witnessed->core);
    EXPECT_EQ(&controls->meta, &witnessed->meta);
    EXPECT_EQ(&controls->roomImages, &witnessed->roomImages);
    EXPECT_EQ(encodeCoreCheckpoint(controls->core).value(), core);
    EXPECT_EQ(controls->meta.SerializeAsString(), meta);
    const auto* route = controls->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 1u);
    EXPECT_EQ(route->inbox.front().operation.id, "inherit-witness");
    EXPECT_EQ(route->inbox.front().operation.payload, *payload);
    EXPECT_TRUE(std::none_of(
        route->receipts.begin(),
        route->receipts.end(),
        [](const auto& row) { return row.second.applied; }
    ));
    EXPECT_FALSE(route->receipts.at("inherit-witness").applied);
    // The public control builder and the generated Tick are distinct
    // owner transactions; each must wait for its own real WAL ACK.
    holdWal();
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_EQ(authority->snapshot(), controls);
    unblockSync();
    ASSERT_TRUE(until(
        [&]
        {
            const auto view = authority->snapshot();
            const auto* current = view->directory->find(id);
            return view->revision > controls->revision && current &&
                   current->inbox.size() == 2 &&
                   current->inbox.back().operation.kind ==
                       RoomIngressKind::Tick;
        }
    ));
    const auto final = authority->snapshot();
    EXPECT_EQ(&final->roomImages, &controls->roomImages);
    EXPECT_EQ(
        final->meta.settlements(0).phase(),
        arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
    );
    EXPECT_EQ(
        final->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
    const auto expectedRoute = *final->directory->find(id);
    EXPECT_EQ(
        expectedRoute.inbox.front().operation.id,
        "inherit-witness"
    );
    EXPECT_EQ(
        expectedRoute.inbox.front().operation.payload,
        *payload
    );
    EXPECT_EQ(
        expectedRoute.inbox.back().operation.kind,
        RoomIngressKind::Tick
    );
    const auto finalCore = encodeCoreCheckpoint(final->core).value();
    const auto finalMeta = final->meta.SerializeAsString();
    const auto image = service::room::wire::encodeImage(
                           *final->roomImages.at(id)
    )
                           .value();
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(*recovered->directory->find(id), expectedRoute);
    EXPECT_EQ(
        encodeCoreCheckpoint(recovered->core).value(),
        finalCore
    );
    EXPECT_EQ(recovered->meta.SerializeAsString(), finalMeta);
    EXPECT_EQ(
        service::room::wire::encodeImage(*recovered->roomImages.at(id)
        )
            .value(),
        image
    );
}

TEST_F(
    LobbyAuthorityTest,
    NoResultManagedApplyWaitsForWalAndRecoversWithoutChangingAllocation
)
{
    open();
    const auto id = match();
    ready(id);
    milliseconds += 50;
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto* route = authority->snapshot()
                                    ->directory->find(id);
            return route && !route->inbox.empty();
        }
    ));
    const auto before = authority->snapshot();
    const auto oldImage = before->roomImages.at(id);
    ASSERT_TRUE(oldImage->managed);
    ASSERT_FALSE(oldImage->managed->result);
    ASSERT_EQ(
        oldImage->managed->phase,
        service::room::RuntimePhase::Playing
    );
    const auto applied = prepareAcceptedCutoff(id);
    const auto decoded = service::room::wire::decodeImage(
        applied.image.checkpoint
    );
    ASSERT_TRUE(decoded);
    ASSERT_TRUE(decoded->managed);
    ASSERT_FALSE(decoded->managed->result);
    ASSERT_EQ(
        decoded->managed->phase,
        service::room::RuntimePhase::Playing
    );
    ASSERT_EQ(
        decoded->managed->allocation,
        oldImage->managed->allocation
    );

    // A structurally valid image cannot replace the canonical
    // allocation.
    auto changed = *decoded;
    ++changed.managed->allocation.initialMmr[0];
    const auto changedBytes = service::room::wire::encodeImage(changed
    );
    ASSERT_TRUE(changedBytes);
    auto forged = applied;
    forged.image.checkpoint = *changedBytes;
    Pending forbidden{std::make_shared<std::optional<Result>>(), {}};
    const auto commits = authority->stats().committed;
    auto refused = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [forged](const auto&, auto, auto) {
            return Authority::RoomDelta{{forged}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = forbidden.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(refused);
    forbidden.cancel = std::move(*refused);
    const auto rejection = await(forbidden);
    ASSERT_FALSE(rejection);
    EXPECT_EQ(rejection.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(authority->stats().committed, commits);

    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    holdWal();
    auto admitted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [applied](const auto&, auto, auto)
        {
            return Authority::RoomDelta{
                {applied},
                pong(applied.image.checksum)};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(before->roomImages.at(id), oldImage);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto after = committed->committed;
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_EQ(&after->meta, &before->meta);
    EXPECT_NE(&after->roomImages, &before->roomImages);
    EXPECT_NE(after->roomImages.at(id), oldImage);
    EXPECT_EQ(
        after->roomImages.at(id)->managed->allocation,
        oldImage->managed->allocation
    );
    EXPECT_FALSE(after->roomImages.at(id)->managed->result);
    EXPECT_EQ(
        after->roomImages.at(id)->actor.checksum,
        applied.image.checksum
    );
    EXPECT_EQ(
        after->roomImages.at(id)->logicalCutoff,
        oldImage->logicalCutoff + 1
    );
    EXPECT_TRUE(after->directory->find(id)->inbox.empty());
    const auto route = *after->directory->find(id);
    const auto core = encodeCoreCheckpoint(after->core).value();
    const auto meta = after->meta.SerializeAsString();
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(*recovered->directory->find(id), route);
    EXPECT_EQ(encodeCoreCheckpoint(recovered->core).value(), core);
    EXPECT_EQ(recovered->meta.SerializeAsString(), meta);
    EXPECT_EQ(
        service::room::wire::encodeImage(*recovered->roomImages.at(id)
        )
            .value(),
        applied.image.checkpoint
    );
    EXPECT_EQ(before->roomImages.at(id), oldImage);
}

TEST_F(
    LobbyAuthorityTest,
    TypedMixedApplyProjectionKeepsSharedLeavesUntilWalAndAfterReopen
)
{
    open();
    const auto managed = match();
    const std::array ids{manual(55), manual(56), manual(57)};
    for (std::size_t index = 0; index < ids.size(); ++index)
        login(9 + index, ids[index].room);
    authority->requestTick();
    ASSERT_TRUE(until(
        [&]
        {
            const auto view = authority->snapshot();
            return std::all_of(
                ids.begin(),
                ids.end(),
                [&](auto id)
                { return !view->directory->find(id)->inbox.empty(); }
            );
        }
    ));
    const auto before = authority->snapshot();
    const auto first = prepareAcceptedCutoff(ids[0]);
    const auto second = prepareAcceptedCutoff(ids[1]);
    const auto* same = before->directory->find(managed);
    ASSERT_TRUE(same);
    ASSERT_TRUE(before->roomImages.at(managed)->managed);
    const RoomApply unchanged{
        managed,
        same->owner,
        same->ownerEpoch,
        same->image,
        {},
        {}};
    const auto oldFirst = before->roomImages.at(ids[0]);
    const auto oldSecond = before->roomImages.at(ids[1]);
    const auto firstBytes = service::room::wire::encodeImage(*oldFirst
    )
                                .value();
    const auto secondBytes = service::room::wire::encodeImage(
                                 *oldSecond
    )
                                 .value();
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    holdWal();
    auto admitted = authority->submitRooms(
        {5, config.journal.maxRecordBytes},
        [first,
         second,
         unchanged,
         untouched = ids[2]](const auto&, auto, auto)
        {
            // The repeated proposal and interleaved Prune must use
            // the same final canonical image as the original full
            // projection.
            return Authority::RoomDelta{
                {second,
                 RoomPruneReceipts{untouched},
                 unchanged,
                 first,
                 second},
                pong(first.image.checksum)};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    ASSERT_TRUE(until([] { return syncHeld.load(); }));
    EXPECT_FALSE(pending.result->has_value());
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(before->roomImages.at(ids[0]), oldFirst);
    EXPECT_EQ(before->roomImages.at(ids[1]), oldSecond);
    unblockSync();
    const auto committed = await(pending);
    ASSERT_TRUE(committed);
    const auto after = committed->committed;
    EXPECT_EQ(&after->core, &before->core);
    EXPECT_EQ(&after->meta, &before->meta);
    EXPECT_NE(&after->roomImages, &before->roomImages);
    EXPECT_EQ(after->roomImages.size(), before->roomImages.size());
    EXPECT_EQ(
        after->roomImages.at(managed),
        before->roomImages.at(managed)
    );
    EXPECT_EQ(
        after->roomImages.at(ids[2]),
        before->roomImages.at(ids[2])
    );
    for (const auto& apply : {first, second})
    {
        EXPECT_NE(
            after->roomImages.at(apply.room),
            before->roomImages.at(apply.room)
        );
        EXPECT_EQ(
            service::room::wire::encodeImage(
                *after->roomImages.at(apply.room)
            )
                .value(),
            apply.image.checkpoint
        );
        EXPECT_TRUE(after->directory->find(apply.room)->inbox.empty()
        );
        EXPECT_FALSE(
            before->directory->find(apply.room)->inbox.empty()
        );
    }
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldFirst).value(),
        firstBytes
    );
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldSecond).value(),
        secondBytes
    );
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_FALSE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    std::map<RoomIdentity, RoomRouteRecord> routes;
    std::map<RoomIdentity, std::string> checkpoints;
    for (const auto& [id, image] : after->roomImages)
    {
        routes.emplace(id, *after->directory->find(id));
        checkpoints.emplace(
            id,
            service::room::wire::encodeImage(*image).value()
        );
    }
    close();
    open();
    const auto recovered = authority->snapshot();
    EXPECT_EQ(recovered->roomImages.size(), checkpoints.size());
    for (const auto& [id, bytes] : checkpoints)
    {
        EXPECT_EQ(*recovered->directory->find(id), routes.at(id));
        EXPECT_EQ(
            service::room::wire::encodeImage(
                *recovered->roomImages.at(id)
            )
                .value(),
            bytes
        );
    }
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldFirst).value(),
        firstBytes
    );
    EXPECT_EQ(
        service::room::wire::encodeImage(*oldSecond).value(),
        secondBytes
    );
}

TEST_F(
    LobbyAuthorityTest,
    SettlingApplyCannotConsumeTheOnlyAcknowledgedSettlementWitness
)
{
    config.rooms.battleDurationTicks = 1;
    open();
    const auto id = match();
    ready(id);
    settlementIntent(id);
    const auto settling = authority->snapshot();
    ASSERT_TRUE(settling->roomImages.at(id)->managed->result);
    ASSERT_EQ(
        settling->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
    ASSERT_TRUE(settling->directory->find(id)->inbox.empty());
    service::room::RuntimeCommand ack;
    ack.kind = service::room::RuntimeCommandKind::SettlementAck;
    ack.matchId = settling->roomImages.at(id)
                      ->managed->allocation.matchId;
    ack.committed = true;
    const auto payload = service::room::wire::encodeCommand(ack);
    ASSERT_TRUE(payload);
    const auto epoch = settling->directory->find(id)->ownerEpoch;
    const auto before =
        call(
            [id, epoch, payload = *payload](auto& work, auto capture)
            {
                auto* intent = work.meta.mutable_settlements(0);
                intent->set_attempts(1);
                intent->set_phase(arena::lobby_meta::
                                      SettlementDelivery::ACKNOWLEDGED
                );
                intent->set_retention_deadline_nanos(
                    work.now.time_since_epoch().count() +
                    30'000'000'000LL
                );
                work.roomChanges.push_back(RoomAccept{
                    id,
                    epoch,
                    {"sole-ack-witness",
                     RoomIngressKind::Settlement,
                     0,
                     payload}});
                capture(pong());
            }
        ).committed;
    const auto* route = before->directory->find(id);
    ASSERT_EQ(route->inbox.size(), 1u);
    ASSERT_EQ(route->inbox.front().operation.id, "sole-ack-witness");
    auto value = route->image;
    value.cursor = route->inbox.front().sequence;
    const RoomApply applied{
        id,
        route->owner,
        route->ownerEpoch,
        value,
        {{route->inbox.front().sequence, {}}},
        {}};
    // The directory alone permits this cursor advance. Metadata must
    // still reject removing the ACK witness while retaining Settling.
    RoomMigration query(config.directoryLimits, config.bootId);
    const auto plan = query.plan(
        *before->directory,
        {applied},
        config.now().time_since_epoch().count()
    );
    ASSERT_TRUE(plan);
    ASSERT_TRUE(plan->planned().find(id)->inbox.empty());
    ASSERT_EQ(
        plan->planned().find(id)->image.checkpoint,
        route->image.checkpoint
    );
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    const auto commits = authority->stats().committed;
    auto admitted = authority->submitRooms(
        {1, config.journal.maxRecordBytes},
        [applied](const auto&, auto, auto) {
            return Authority::RoomDelta{{applied}, pong()};
        },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    pending.cancel = std::move(*admitted);
    const auto rejected = await(pending);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->stats().committed, commits);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(
        authority->snapshot()->directory->find(id)->inbox.size(),
        1u
    );
    const auto durable = *route;
    const auto meta = before->meta.SerializeAsString();
    close();
    open();
    EXPECT_EQ(*authority->snapshot()->directory->find(id), durable);
    EXPECT_EQ(authority->snapshot()->meta.SerializeAsString(), meta);
    EXPECT_EQ(
        authority->snapshot()->roomImages.at(id)->managed->phase,
        service::room::RuntimePhase::Settling
    );
}

namespace
{
struct CountedMetadataKey
{
    std::string_view value;
    static inline std::size_t comparisons{0};
    friend bool
    operator<(CountedMetadataKey left, CountedMetadataKey right)
    {
        ++comparisons;
        return left.value < right.value;
    }
    friend bool
    operator==(CountedMetadataKey left, CountedMetadataKey right)
    {
        ++comparisons;
        return left.value == right.value;
    }
};
} // namespace

TEST(
    MetadataFirstIndexTest,
    RepeatedStringRowsKeepFirstAndLogarithmicLookup
)
{
    constexpr std::size_t count = 2002;
    arena::lobby_meta::Metadata metadata;
    for (std::size_t index = 0; index != count; ++index)
    {
        auto* receipt = metadata.add_receipts();
        receipt->set_key("receipt-" + std::to_string(count - index));
        receipt->set_expires_nanos(
            static_cast<std::int64_t>(index + 1)
        );
    }
    auto* duplicate = metadata.add_receipts();
    duplicate->set_key(metadata.receipts(777).key());
    duplicate->set_expires_nanos(999999);
    const auto unchanged = metadata.SerializeAsString();
    using Index = service::lobby::detail::MetadataFirstIndex<
        arena::lobby_meta::Receipt,
        CountedMetadataKey>;
    CountedMetadataKey::comparisons = 0;
    const Index index(
        metadata.receipts(),
        [](const auto& row) { return CountedMetadataKey{row.key()}; }
    );
    const auto
        preparationComparisons = CountedMetadataKey::comparisons;
    CountedMetadataKey::comparisons = 0;
    for (std::size_t ordinal = 0; ordinal != count; ++ordinal)
    {
        const auto found = index.find({metadata.receipts(ordinal).key(
        )});
        ASSERT_NE(found, index.end());
        EXPECT_EQ(found->ordinal, ordinal);
        EXPECT_EQ(found->second, &metadata.receipts(ordinal));
        EXPECT_EQ(
            found->second->expires_nanos(),
            metadata.receipts(ordinal).expires_nanos()
        );
    }
    EXPECT_EQ(index.find({"absent"}), index.end());
    const auto lookupComparisons = CountedMetadataKey::comparisons;
    // This bound scales with binary search, not all-pairs
    // comparisons.
    EXPECT_LT(preparationComparisons, count * 64);
    EXPECT_LT(lookupComparisons, count * 32);
    EXPECT_EQ(metadata.SerializeAsString(), unchanged);
    testing::Test::RecordProperty(
        "retained_receipt_rows",
        std::to_string(count)
    );
    testing::Test::RecordProperty(
        "lookup_comparisons",
        std::to_string(lookupComparisons)
    );
}

TEST(
    MetadataFirstIndexTest,
    RepeatedTransportPairsRetainOriginalPositions
)
{
    arena::lobby_meta::Metadata metadata;
    const std::array<std::pair<std::string, std::uint64_t>, 7> keys{
        {{"gateway-b", 9},
         {"gateway-a", 9},
         {"gateway-b", 2},
         {"gateway-a", 9},
         {"gateway-a", 2},
         {"gateway-aa", 9},
         {std::string("gateway-a\0tail", 14), 9}}};
    for (std::size_t ordinal = 0; ordinal != keys.size(); ++ordinal)
    {
        auto* row = metadata.add_transports();
        row->set_gateway_instance(keys[ordinal].first);
        row->set_connection_id(keys[ordinal].second);
        row->set_lease_deadline_nanos(
            static_cast<std::int64_t>(ordinal)
        );
    }
    using Key = std::pair<std::string_view, std::uint64_t>;
    const service::lobby::detail::MetadataFirstIndex<
        arena::lobby_meta::Transport,
        Key>
        index(
            metadata.transports(),
            [](const auto& row) -> Key {
                return {row.gateway_instance(), row.connection_id()};
            }
        );
    std::map<Key, std::size_t> oracle;
    for (std::size_t ordinal = 0; ordinal != keys.size(); ++ordinal)
        oracle.emplace(
            Key{keys[ordinal].first, keys[ordinal].second},
            ordinal
        );
    for (const auto& [key, ordinal] : oracle)
    {
        const auto found = index.find(key);
        ASSERT_NE(found, index.end());
        EXPECT_EQ(found->ordinal, ordinal);
        EXPECT_EQ(found->second, &metadata.transports(ordinal));
        metadata.mutable_transports(static_cast<int>(found->ordinal))
            ->set_lease_deadline_nanos(
                100 + static_cast<std::int64_t>(ordinal)
            );
        EXPECT_EQ(
            index.find(key)->second->lease_deadline_nanos(),
            100 + static_cast<std::int64_t>(ordinal)
        );
    }
    EXPECT_EQ(metadata.transports(3).lease_deadline_nanos(), 3);
    EXPECT_EQ(index.find({"gateway-c", 9}), index.end());
    EXPECT_EQ(index.find({"gateway-a", 1}), index.end());
    for (std::size_t ordinal = 0; ordinal != keys.size(); ++ordinal)
    {
        EXPECT_EQ(
            metadata.transports(ordinal).gateway_instance(),
            keys[ordinal].first
        );
        EXPECT_EQ(
            metadata.transports(ordinal).connection_id(),
            keys[ordinal].second
        );
    }
}

TEST_F(
    LobbyAuthorityTest,
    ReceiptRetentionIndexPreservesReorderedExpiryFenceAndMissingRows
)
{
    open();
    const auto session = login(9);
    call(
        [&](auto& work, auto capture)
        {
            for (std::size_t index = 0; index != 2002; ++index)
            {
                auto* receipt = work.meta.add_receipts();
                receipt->set_key(
                    "login-receipt-" + std::to_string(2002 - index)
                );
                receipt->set_method(arena::protocol::MSG_LOGIN_REQUEST
                );
                receipt->set_request_fingerprint(std::string(32, 'f')
                );
                receipt->set_player_id(session.player_id());
                receipt->set_session_id(session.session_id());
                receipt->set_epoch(session.session_epoch());
                receipt->set_expires_nanos(
                    10'000'000'000LL +
                    static_cast<std::int64_t>(index)
                );
                receipt->set_reply(pong(index + 1).SerializeAsString()
                );
            }
            capture(pong());
        }
    );
    const auto original = authority->snapshot();
    ASSERT_EQ(original->meta.receipts_size(), 2002);
    const auto
        reordered = call(
                        [](auto& work, auto capture)
                        {
                            auto* receipts = work.meta
                                                 .mutable_receipts();
                            for (int first = 0,
                                     last = receipts->size() - 1;
                                 first < last;
                                 ++first, --last)
                                receipts->SwapElements(first, last);
                            receipts->DeleteSubrange(17, 1);
                            capture(pong());
                        }
        ).committed;
    ASSERT_EQ(reordered->meta.receipts_size(), 2001);
    for (const auto& row : reordered->meta.receipts())
    {
        const auto before = std::find_if(
            original->meta.receipts().begin(),
            original->meta.receipts().end(),
            [&](const auto& saved)
            { return saved.key() == row.key(); }
        );
        ASSERT_NE(before, original->meta.receipts().end());
        EXPECT_EQ(
            row.SerializeAsString(),
            before->SerializeAsString()
        );
    }
    const auto metadata = reordered->meta.SerializeAsString();
    auto renewed = submit(
        [](auto& work, auto capture)
        {
            auto* receipt = work.meta.mutable_receipts(1500);
            receipt->set_expires_nanos(receipt->expires_nanos() + 1);
            capture(pong());
        }
    );
    const auto denied = await(renewed);
    ASSERT_FALSE(denied);
    EXPECT_EQ(denied.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), reordered);
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        metadata
    );
    auto duplicate = submit(
        [](auto& work, auto capture)
        {
            *work.meta.add_receipts() = work.meta.receipts(100);
            capture(pong());
        }
    );
    const auto invalid = await(duplicate);
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), reordered);
    close();
    open();
    EXPECT_EQ(
        authority->snapshot()->meta.SerializeAsString(),
        metadata
    );
}
