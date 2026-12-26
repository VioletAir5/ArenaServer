#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <iostream>
#include <memory>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include <boost/asio/io_context.hpp>

#include "DueCohortCollector.candidate.h"
#include "auth/JwtTokens.h"
#include "lobby/ReplayArchiver.h"
#include "lobby/RoomCoordinator.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"
using namespace std::chrono_literals;
using namespace service::lobby;
using Authority = LobbyAuthority;
using Mono = std::chrono::steady_clock;
// Compile the explicit smoke or formal profile; neither changes the
// collector.
#ifndef ARENA_FORMAL_ENTRY
#define ARENA_FORMAL_ENTRY 0
#endif
constexpr bool Formal = ARENA_FORMAL_ENTRY != 0;
constexpr std::size_t Rooms = Formal ? 1000 : 2;
constexpr std::size_t HotRooms = Formal ? 1 : 0;
constexpr std::size_t TotalRooms = Rooms + HotRooms;
constexpr std::size_t MeasureSeconds = Formal ? 60 : 1;
constexpr std::uint64_t BattleTicks = 100000;
constexpr std::uint64_t HotRate = 100000;
std::int64_t wallNow()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
    )
        .count();
}
std::int64_t monoNanos()
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               Mono::now().time_since_epoch()
    )
        .count();
}
std::int64_t ownerNanos()
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               Authority::Clock::now().time_since_epoch()
    )
        .count();
}
std::size_t fdCount()
{
    std::size_t n = 0;
    for (const auto& p :
         std::filesystem::directory_iterator("/proc/self/fd"))
    {
        (void)p;
        ++n;
    }
    return n;
}
std::size_t statusValue(const char* name)
{
    std::ifstream in("/proc/self/status");
    std::string line;
    while (std::getline(in, line))
        if (line.starts_with(name))
        {
            auto i = line.find_first_of("0123456789");
            return i == std::string::npos
                       ? 0
                       : std::stoull(line.substr(i));
        }
    return 0;
}
std::size_t taskCount()
{
    std::size_t n = 0;
    for (const auto& p :
         std::filesystem::directory_iterator("/proc/self/task"))
    {
        (void)p;
        ++n;
    }
    return n;
}

using Collector = arena::benchmark::
    DueCohortCollector<Rooms, MeasureSeconds * 20>;
struct BridgeObserver
{
    std::array<std::uint64_t, Collector::bitmapWords> bitmap{};
    AckLatencyHistogram histogram;
    std::optional<Collector> cohort;
    Authority* instance = nullptr;
    Mono::time_point warmStart{}, start{}, end{};
    std::uint64_t callbacks = 0, lateSelected = 0;
    bool invalid = false, armed = false;
    void bind(
        Authority* authority,
        const std::array<RoomIdentity, Rooms>& ids,
        Mono::time_point now,
        std::optional<RoomIdentity> hot
    )
    {
        if (cohort)
            throw std::logic_error(
                "bridge cannot rebind its observed Authority"
            );
        instance = authority;
        warmStart = now;
        start = warmStart + 10s;
        end = start + std::chrono::seconds(MeasureSeconds);
        cohort.emplace(
            authority,
            ids,
            bitmap,
            histogram,
            warmStart,
            hot
        );
    }
    void observe(const Authority::AutoAckObservation& event) noexcept
    {
        if (!cohort || callbacks == UINT64_MAX)
        {
            invalid = true;
            return;
        }
        ++callbacks;
        const auto before = cohort->seen();
        cohort->observe(instance, event);
        if (cohort->seen() > before && event.acknowledged >= end)
            ++lateSelected;
    }
};
struct Harness
{
    boost::asio::io_context io;
    /// Identities come only from canonical managed allocations.
    std::array<RoomIdentity, TotalRooms> identities{};
    struct HotCounts
    {
        std::uint64_t scheduled = 0, offered = 0, admitted = 0,
                      rejected = 0;
        std::uint64_t driverMissed = 0, pending = 0, peakPending = 0;
        std::uint64_t sequence = 0, batches = 0, unknown = 0;
    };
    /// Shared callbacks stay alive through Authority's physical
    /// close.
    std::shared_ptr<HotCounts>
        hotCounts = std::make_shared<HotCounts>();
    std::filesystem::path output;
    std::unique_ptr<service::room::RoomWorker> a, b;
    std::shared_ptr<ReplayArchiveStore> archive;
    std::unique_ptr<Authority> authority;
    std::unique_ptr<RoomCoordinator> coordinator;
    std::unique_ptr<ReplayArchiver> archiver;
    std::ofstream samples;
    std::size_t peakFD = 0, peakRSS = 0;
    bool physicallyClosed = false;
    Authority::Stats finalAuthority;
    bool bootstrapOwnersDrained = false,
         workerIdentityPreserved = false;
    explicit Harness(std::filesystem::path p)
        : output(std::move(p))
        , samples(output / "resources.csv")
    {
        samples
            << "phase,mono_ns,fd,rss_kb,hwm_kb,authority_pending,"
               "authority_room_pending,write_inflight,coord_jobs,"
               "coord_rpc,coord_wal,worker_a_jobs,worker_b_jobs,"
               "worker_a_peers,worker_b_peers,worker_a_active,worker_"
               "b_active,archive_controller_pending,archive_"
               "controller_bytes,archive_published_groups,archive_"
               "controller_failed,archive_store_pending,archive_"
               "store_bytes,archive_files,archive_file_bytes,archive_"
               "poisoned,archive_closed\n";
    }
    void sample(const char* phase)
    {
        auto fd = fdCount(), rss = statusValue("VmRSS:");
        peakFD = std::max(peakFD, fd);
        peakRSS = std::max(peakRSS, rss);
        const auto au = authority ? authority->stats()
                                  : Authority::Stats{};
        const auto co = coordinator ? coordinator->stats()
                                    : RoomCoordinator::Stats{};
        const auto wa = a ? a->stats()
                          : service::room::RoomWorker::Stats{},
                   wb = b ? b->stats()
                          : service::room::RoomWorker::Stats{};
        const auto ar = archiver ? archiver->stats()
                                 : ReplayArchiver::Stats{};
        const auto st = archive ? archive->stats()
                                : ReplayArchiveStore::Stats{};
        samples << phase << ',' << monoNanos() << ',' << fd << ','
                << rss << ',' << statusValue("VmHWM:") << ','
                << au.pending << ',' << au.roomPending << ','
                << au.writeInFlight << ',' << co.inflight << ','
                << co.rpcInflight << ',' << co.walInflight << ','
                << wa.activeJobs << ',' << wb.activeJobs << ','
                << wa.rpcPeers << ',' << wb.rpcPeers << ','
                << wa.activeRoutes << ',' << wb.activeRoutes << ','
                << ar.pending << ',' << ar.pendingBytes << ','
                << ar.publishedGroups << ',' << ar.failed << ','
                << st.pending << ',' << st.pendingBytes << ','
                << st.files << ',' << st.fileBytes << ','
                << st.poisoned << ',' << st.closed << '\n';
        samples.flush();
    }
    template <class P>
    bool until(P predicate, std::chrono::milliseconds budget = 10s)
    {
        auto end = Mono::now() + budget;
        while (!predicate() && Mono::now() < end)
        {
            io.restart();
            io.run_for(5ms);
        }
        return predicate();
    }

    void
    openOwners(bool automatic, BridgeObserver* observer = nullptr)
    {
        Authority::Config c;
        std::ifstream boot("/proc/sys/kernel/random/boot_id");
        std::getline(boot, c.bootId);
        c.journal.directory = output / "state" / "lobby";
        c.autoTicks = automatic;
        c.rooms.maxRooms = 1024;
        c.registry.maxRooms = 1024;
        c.registry.maxPlayers = TotalRooms * 2;
        c.rooms.battleDurationTicks = BattleTicks;
        c.directoryLimits.maxRooms = 1024;
        c.now = Authority::Clock::now;
        c.wallNow = wallNow;
        ReplayArchiveStore::Config store;
        store.directory = c.journal.directory / "archives";
        std::filesystem::create_directories(
            store.directory.parent_path()
        );
        archive = std::make_shared<ReplayArchiveStore>(
            io.get_executor(),
            std::move(store)
        );
        c.archiveStore = archive;
        const auto warmStart = Mono::now();
        if (observer)
            c.onAutoAck = [observer](const auto& event) noexcept
            { observer->observe(event); };
        authority = std::make_unique<Authority>(
            io.get_executor(),
            std::move(c)
        );
        // Bind the new instance before the first io pump. The
        // observer outlives drain.
        if (observer)
            observer->bind(
                authority.get(),
                normalIds(),
                warmStart,
                HotRooms
                    ? std::optional<RoomIdentity>{identities.back()}
                    : std::nullopt
            );
        if (!until([&] { return authority->stats().ready; }))
            throw std::runtime_error("authority startup failed");
        RoomCoordinator::Config co;
        co.client.token = std::string(48, 'R');
        co.client.nodes = {
            {"room-a",
             {boost::asio::ip::address_v4::loopback(), a->port()}},
            {"room-b",
             {boost::asio::ip::address_v4::loopback(), b->port()}}};
        co.maxInflight = 128;
        co.policy.battleDurationTicks = BattleTicks;
        co.now = Authority::Clock::now;
        co.wallNow = wallNow;
        coordinator = std::make_unique<RoomCoordinator>(
            io.get_executor(),
            *authority,
            std::move(co)
        );
        if (!until(
                [&]
                {
                    return coordinator->stats().ready &&
                           coordinator->stats().healthyWorkers == 2;
                }
            ))
            throw std::runtime_error("actual worker probes failed");
        ReplayArchiver::Config policy;
        policy.now = Authority::Clock::now;
        archiver = std::make_unique<ReplayArchiver>(
            io.get_executor(),
            *authority,
            archive,
            std::move(policy)
        );
        sample(automatic ? "auto_open" : "bootstrap_open");
    }
    void open()
    {
        auto worker = [&](std::string node)
        {
            service::room::RoomWorker::Config c;
            c.nodeId = node;
            c.token = std::string(48, 'R');
            c.directory = output / "state" / node;
            c.maxRooms = 1024;
            return std::make_unique<service::room::RoomWorker>(
                io.get_executor(),
                std::move(c)
            );
        };
        a = worker("room-a");
        b = worker("room-b");
        openOwners(false);
    }
    static void capture(Authority::Capture cb)
    {
        arena::protocol::Envelope p;
        p.set_msg_id(arena::protocol::MSG_PONG);
        p.mutable_pong();
        cb(std::move(p));
    }
    void transact(Authority::Mutation mutation)
    {
        using Result = std::
            expected<Authority::CommitReply, Authority::Error>;
        auto done = std::make_shared<std::optional<Result>>();
        auto call = authority->submit(
            std::move(mutation),
            Authority::Clock::now() + 8s,
            [done](auto result) { *done = std::move(result); }
        );
        if (!call || !until([&] { return done->has_value(); }, 9s) ||
            !**done || !(***done).reply)
            throw std::runtime_error(
                "trusted setup transaction rejected or not ACKed"
            );
    }

    std::array<RoomIdentity, Rooms> normalIds() const
    {
        std::array<RoomIdentity, Rooms> result{};
        std::copy_n(identities.begin(), Rooms, result.begin());
        return result;
    }
    /** @brief Rechecks the actual registry binding before every
     * accepted command. This trusted component entry mirrors
     * LobbyService's bounded room ingress; it does not exercise
     * Gateway authentication or public RPC admission.
     */
    static bool appendCommand(
        Authority::WorkingState& work,
        RoomIdentity identity,
        std::uint64_t player,
        service::room::RuntimeCommand command
    )
    {
        const auto current = work.online->snapshot(
            arena::domain::PlayerId{player}
        );
        if (!current || current->presence != Presence::Online ||
            !current->roomId ||
            current->roomId->value() != identity.room)
            return false;
        const auto entry = std::find_if(
            work.base->core.registry.entries.begin(),
            work.base->core.registry.entries.end(),
            [&](const auto& value)
            { return value.snapshot.playerId.value() == player; }
        );
        if (entry == work.base->core.registry.entries.end())
            return false;
        const auto authorized = work.online->state(entry->binding);
        const auto* route = work.base->directory->find(identity);
        const auto image = work.base->roomImages.find(identity);
        if (!authorized ||
            authorized->session.sessionId != current->sessionId ||
            !route ||
            route->lifecycle != RoomRouteLifecycle::Active ||
            image == work.base->roomImages.end())
            return false;
        const RoomDirectoryLimits limits;
        std::size_t staged = 0, tail = 0;
        for (const auto& input : route->inbox)
            if (input.operation.kind == RoomIngressKind::Tick)
                tail = 0;
            else
                ++tail;
        for (const auto& change : work.roomChanges)
            if (const auto* accept = std::get_if<RoomAccept>(&change);
                accept && accept->room == identity)
            {
                ++staged;
                if (accept->operation.kind == RoomIngressKind::Tick)
                    tail = 0;
                else
                    ++tail;
            }
        if (work.roomChanges.size() >= limits.maxCommands ||
            tail >= image->second->policy.maxCommands ||
            route->inbox.size() + staged + 1 >= limits.maxInbox ||
            route->receipts.size() + staged + 1 >=
                limits.maxReceipts ||
            staged >= UINT64_MAX - route->nextSequence)
            return false;
        command.incarnation = identity.incarnation;
        command.caller = service::room::RuntimeAuthorization{
            {current->playerId,
             current->sessionId,
             current->roomEpoch},
            entry->binding.epoch,
            entry->binding.connectionId,
            true};
        auto encoded = service::room::wire::encodeCommand(command);
        if (!encoded || encoded->size() > limits.maxOperationBytes)
            return false;
        const auto sequence = route->nextSequence + staged;
        work.roomChanges.emplace_back(RoomAccept{
            identity,
            route->ownerEpoch,
            {std::to_string(sequence),
             command.kind == service::room::RuntimeCommandKind::Ready
                 ? RoomIngressKind::Ready
                 : RoomIngressKind::Input,
             0,
             std::move(*encoded)}});
        return true;
    }
    /** @brief Installs signed sessions, joins the real queue, then
     * waits for actual Authority matching and remote Coordinator
     * allocation.
     */
    void bootstrap()
    {
        service::auth::JwtConfig jwt;
        jwt.key = "cache-only-benchmark-signing-key-32-bytes";
        jwt.lifetime = 1h;
        jwt.now = wallNow;
        service::auth::JwtTokens tokens(std::move(jwt));
        transact(
            [](auto& work, auto cb)
            {
                work.meta.set_ticket_next(1);
                work.meta.set_ticket_last(TotalRooms * 2);
                capture(std::move(cb));
            }
        );
        for (std::size_t begin = 0; begin < TotalRooms; begin += 32)
        {
            const auto end = std::min(TotalRooms, begin + 32);
            const auto count = (end - begin) * 2;
            const auto firstEpoch = authority->snapshot()
                                        ->meta.reserved_epoch() +
                                    1;
            transact(
                [count](auto& work, auto cb)
                {
                    work.meta.set_reserved_epoch(
                        work.meta.reserved_epoch() + count
                    );
                    capture(std::move(cb));
                }
            );
            std::vector<service::auth::IssuedToken> issued;
            issued.reserve(count);
            for (std::size_t i = 0; i < count; ++i)
            {
                auto token = tokens.issue(
                    arena::domain::PlayerId{begin * 2 + i + 1},
                    firstEpoch + i
                );
                if (!token || !tokens.verify(token->encoded))
                    throw std::runtime_error(
                        "real signed session failed"
                    );
                issued.push_back(std::move(*token));
            }
            transact(
                [issued = std::move(issued)](auto& work, auto cb)
                {
                    for (const auto& token : issued)
                    {
                        const auto handle = work.meta
                                                .transport_high_water(
                                                ) +
                                            1;
                        work.meta.set_transport_high_water(handle);
                        const SessionBinding binding{
                            token.claims.playerId,
                            handle,
                            token.claims.epoch};
                        auto installed = work.online->installVerified(
                            token,
                            handle,
                            {},
                            work.leaseClock(),
                            work.kickFactory()(binding)
                        );
                        if (!installed)
                            throw std::runtime_error(
                                "session install failed"
                            );
                        auto* transport = work.meta.add_transports();
                        transport->set_gateway_instance(
                            "managed-component-fixture"
                        );
                        transport->set_connection_id(handle + 100);
                        transport->set_handle(handle);
                        transport->set_player_id(
                            token.claims.playerId.value()
                        );
                        transport->set_epoch(token.claims.epoch);
                        transport->set_token_expires_at_unix(
                            token.claims.expiresAt
                        );
                        transport->set_lease_deadline_nanos(
                            std::chrono::duration_cast<
                                std::chrono::nanoseconds>(
                                (work.now + 1h).time_since_epoch()
                            )
                                .count()
                        );
                        auto joined = work.queue->join(
                            token.claims.playerId,
                            installed->snapshot.sessionId,
                            1,
                            1500,
                            work.now
                        );
                        if (!joined)
                            throw std::runtime_error(
                                "real queue admission failed"
                            );
                    }
                    capture(std::move(cb));
                }
            );
            authority->requestTick();
            if (!until(
                    [&]
                    {
                        const auto view = authority->snapshot();
                        return view &&
                               view->roomImages.size() == end &&
                               view->meta.pending_rooms_size() == 0;
                    },
                    9s
                ))
                throw std::runtime_error(
                    "managed allocation did not canonical ACK"
                );
            {
                const auto view = authority->snapshot();
                std::size_t i = 0;
                for (const auto& [identity, image] : view->roomImages)
                {
                    if (!image->managed ||
                        image->managed->allocation.matchId == 0)
                        throw std::runtime_error(
                            "unmanaged room substituted"
                        );
                    identities[i++] = identity;
                }
            }
            transact(
                [this, begin, end](auto& work, auto cb)
                {
                    for (std::size_t i = begin; i < end; ++i)
                        for (const auto& member :
                             work.base->roomImages.at(identities[i])
                                 ->managed->allocation.members)
                        {
                            service::room::RuntimeCommand command;
                            command.kind = service::room::
                                RuntimeCommandKind::Ready;
                            command.ready = true;
                            if (!appendCommand(
                                    work,
                                    identities[i],
                                    member.playerId.value(),
                                    command
                                ))
                                throw std::runtime_error(
                                    "authorized Ready admission "
                                    "failed"
                                );
                        }
                    capture(std::move(cb));
                }
            );
            authority->requestTick();
            coordinator->wake();
            if (!until(
                    [&]
                    {
                        const auto view = authority->snapshot();
                        for (std::size_t i = begin; i < end; ++i)
                            if (view->roomImages.at(identities[i])
                                    ->managed->phase !=
                                service::room::RuntimePhase::Ready)
                                return false;
                        return true;
                    },
                    9s
                ))
                throw std::runtime_error(
                    "real Ready cutoff was not acknowledged"
                );
            // Runtime starts Playing only on the cutoff after Ready.
            authority->requestTick();
            coordinator->wake();
            if (!until(
                    [&]
                    {
                        const auto view = authority->snapshot();
                        for (std::size_t i = begin; i < end; ++i)
                        {
                            const auto& image = view->roomImages.at(
                                identities[i]
                            );
                            if (!image->managed ||
                                image->managed->phase !=
                                    service::room::RuntimePhase::
                                        Playing)
                                return false;
                        }
                        return true;
                    },
                    9s
                ))
                throw std::runtime_error(
                    "real Worker Ready inputs did not enter Playing"
                );
            sample("managed_bootstrap");
        }
        const auto view = authority->snapshot();
        if (view->core.registry.entries.size() != TotalRooms * 2 ||
            view->roomImages.size() != TotalRooms ||
            view->meta.pending_rooms_size())
            throw std::runtime_error(
                "managed bootstrap cardinality mismatch"
            );
        std::cout << "BOOTSTRAP_COMPLETE managed_rooms=" << TotalRooms
                  << " signed_players=" << TotalRooms * 2
                  << std::endl;
    }
    /** @brief Offers bounded batches without retrying rejected
     * commands. Scheduled slots missed by this single-threaded driver
     * remain explicit failures; they are never relabeled as actual
     * API offers.
     */
    void offerHot(const BridgeObserver& observer)
    {
        if constexpr (!HotRooms)
            return;
        const auto now = std::min(Mono::now(), observer.end);
        if (now <= observer.start)
            return;
        const auto elapsed = std::chrono::duration_cast<
                                 std::chrono::nanoseconds>(
                                 now - observer.start
        )
                                 .count();
        const auto target = static_cast<std::uint64_t>(elapsed) *
                            HotRate / 1000000000ULL;
        auto remaining = target - hotCounts->scheduled;
        hotCounts->scheduled = target;
        constexpr std::uint64_t MaxBatch = 64, MaxLoans = 4;
        while (remaining && hotCounts->pending < MaxLoans)
        {
            const auto count = std::min<std::uint64_t>(
                remaining,
                MaxBatch
            );
            hotCounts->sequence += count;
            hotCounts->offered += count;
            ++hotCounts->pending;
            ++hotCounts->batches;
            hotCounts->peakPending = std::max(
                hotCounts->peakPending,
                hotCounts->pending
            );
            const auto identity = identities.back();
            auto counts = hotCounts;
            auto result = authority->submit(
                [identity, count](auto& work, auto cb)
                {
                    const auto image = work.base->roomImages.find(
                        identity
                    );
                    if (image == work.base->roomImages.end() ||
                        !image->second->managed)
                    {
                        cb(std::unexpected(
                            arena::protocol::ERR_UNAVAILABLE
                        ));
                        return;
                    }
                    const auto player = image->second->managed
                                            ->allocation.members[0]
                                            .playerId.value();
                    // Reserve contiguous input sequences from actual
                    // acknowledged state plus the bounded pending
                    // canonical inbox. Rejected producer slots do not
                    // create actor sequence gaps.
                    std::uint64_t last = 0;
                    for (const auto& state :
                         image->second->actor.players)
                        if (state.member.playerId.value() == player)
                            last = state.sequence;
                    const auto* route = work.base->directory->find(
                        identity
                    );
                    if (!route)
                    {
                        cb(std::unexpected(
                            arena::protocol::ERR_UNAVAILABLE
                        ));
                        return;
                    }
                    for (const auto& input : route->inbox)
                        if (input.operation.kind ==
                            RoomIngressKind::Input)
                        {
                            auto decoded = service::room::wire::
                                decodeCommand(input.operation.payload
                                );
                            if (!decoded || !decoded->caller)
                                throw std::runtime_error(
                                    "canonical hot input is invalid"
                                );
                            if (decoded->caller->member.playerId
                                    .value() == player)
                                last = std::max(
                                    last,
                                    decoded->sequence
                                );
                        }
                    if (last > UINT64_MAX - count)
                        throw std::runtime_error(
                            "hot input sequence exhausted"
                        );
                    const auto original = work.roomChanges.size();
                    for (std::uint64_t i = 0; i < count; ++i)
                    {
                        service::room::RuntimeCommand command;
                        command.kind = service::room::
                            RuntimeCommandKind::Input;
                        command.sequence = last + i + 1;
                        command.dx = command.sequence % 2 ? 1 : -1;
                        command.dy = 0;
                        if (!appendCommand(
                                work,
                                identity,
                                player,
                                command
                            ))
                        {
                            work.roomChanges.erase(
                                work.roomChanges.begin() + original,
                                work.roomChanges.end()
                            );
                            cb(std::unexpected(
                                arena::protocol::ERR_UNAVAILABLE
                            ));
                            return;
                        }
                    }
                    capture(std::move(cb));
                },
                Authority::Clock::now() + 1s,
                [counts, count](auto committed)
                {
                    --counts->pending;
                    if (committed && committed->reply)
                        counts->admitted += count;
                    else
                    {
                        counts->rejected += count;
                        if (!committed)
                            ++counts->unknown;
                    }
                }
            );
            if (!result)
            {
                --counts->pending;
                counts->rejected += count;
            }
            remaining -= count;
        }
        hotCounts->driverMissed += remaining;
        hotCounts->sequence += remaining;
    }

    bool drainOwners(Mono::time_point end)
    {
        auto wait = [&](auto predicate)
        {
            auto remaining = std::chrono::duration_cast<
                std::chrono::milliseconds>(end - Mono::now());
            return remaining > 0ms &&
                   until(predicate, std::min(30000ms, remaining));
        };
        if (coordinator)
        {
            coordinator->stop();
            if (!wait([&] { return coordinator->stats().stopped; }))
                return false;
        }
        if (archiver)
        {
            archiver->stop();
            if (!wait([&] { return archiver->stats().stopped; }))
                return false;
        }
        if (authority)
        {
            authority->stop();
            if (!wait([&] { return authority->stats().stopped; }))
                return false;
        }
        if (archive)
        {
            archive->stop();
            if (!wait([&] { return archive->stats().closed; }))
                return false;
        }
        const auto au = authority ? authority->stats()
                                  : Authority::Stats{};
        const auto co = coordinator ? coordinator->stats()
                                    : RoomCoordinator::Stats{};
        const auto ar = archiver ? archiver->stats()
                                 : ReplayArchiver::Stats{};
        const auto st = archive ? archive->stats()
                                : ReplayArchiveStore::Stats{};
        const bool drained = (!authority ||
                              (au.stopped && !au.pending &&
                               !au.roomPending && !au.writeInFlight &&
                               au.journal.closed)) &&
                             (!coordinator ||
                              (co.stopped && !co.inflight &&
                               !co.rpcInflight && !co.walInflight &&
                               !co.cacheHintInflight)) &&
                             (!archiver ||
                              (ar.stopped && !ar.pending &&
                               !ar.pendingBytes)) &&
                             (!archive || (st.closed && !st.pending &&
                                           !st.pendingBytes &&
                                           !st.reservedBytes &&
                                           !st.reservedFiles));
        if (!drained)
            return false;
        if (authority)
            finalAuthority = au;
        sample("owners_closed");
        std::cout << "OWNERS_BARRIER proven=1 authority_wal_closed="
                  << au.journal.closed
                  << " archive_closed=" << st.closed
                  << " controller_pending=" << ar.pending
                  << " store_pending=" << st.pending << std::endl;
        archiver.reset();
        coordinator.reset();
        authority.reset();
        archive.reset();
        io.restart();
        io.poll();
        return true;
    }
    void restartAutomatic(BridgeObserver& observer)
    {
        const auto aId = a->stats().workerId,
                   bId = b->stats().workerId;
        if (!drainOwners(Mono::now() + 60s))
            throw std::runtime_error(
                "bootstrap owners physical drain failed"
            );
        bootstrapOwnersDrained = true;
        workerIdentityPreserved = a->stats().workerId == aId &&
                                  b->stats().workerId == bId &&
                                  a->stats().ready &&
                                  b->stats().ready &&
                                  !a->stats().journalClosed &&
                                  !b->stats().journalClosed;
        if (!workerIdentityPreserved)
            throw std::runtime_error(
                "bootstrap restart replaced or closed a Worker"
            );
        openOwners(true, &observer);
        std::cout
            << "AUTOMATIC_INSTANCE bound=1 worker_uuid_preserved=1 "
               "warm_start_ns="
            << std::chrono::duration_cast<std::chrono::nanoseconds>(
                   observer.warmStart.time_since_epoch()
               )
                   .count()
            << " T0_ns="
            << std::chrono::duration_cast<std::chrono::nanoseconds>(
                   observer.start.time_since_epoch()
               )
                   .count()
            << " T1_ns="
            << std::chrono::duration_cast<std::chrono::nanoseconds>(
                   observer.end.time_since_epoch()
               )
                   .count()
            << std::endl;
    }
    void requireHealthy(const BridgeObserver& observer)
    {
        if (!authority || !archiver || !archive ||
            authority->stats().failed || archiver->stats().failed ||
            archive->stats().poisoned || observer.invalid ||
            !observer.cohort || observer.cohort->errors())
            throw std::runtime_error(
                "bridge runtime or collector failed"
            );
    }
    void runCohort(BridgeObserver& observer)
    {
        if (!observer.cohort)
            throw std::runtime_error("collector not bound");
        while (observer.cohort->warmRooms() != Rooms &&
               Mono::now() < observer.start)
        {
            requireHealthy(observer);
            io.restart();
            io.run_for(5ms);
        }
        requireHealthy(observer);
        // There is exactly one IO thread and it is paused here,
        // outside run_for. This arm does not move either original
        // deadline when warmup is late.
        observer.armed = observer.cohort->arm(
            observer.start,
            observer.end
        );
        if (!observer.armed)
            throw std::runtime_error(
                "real automatic warmup could not arm before fixed T0"
            );
        sample("armed");
        const auto tailGuard = observer.end + 30s;
        auto nextSample = Mono::now() + 50ms;
        while (Mono::now() < observer.end ||
               !observer.cohort->complete())
        {
            requireHealthy(observer);
            if (Mono::now() >= tailGuard)
                throw std::runtime_error(
                    "cohort incomplete at original30s tail guard"
                );
            io.restart();
            io.run_for(250us);
            offerHot(observer);
            if (Mono::now() >= nextSample)
            {
                sample("auto_cohort");
                nextSample = Mono::now() + 50ms;
            }
        }
        if (Mono::now() > tailGuard)
            throw std::runtime_error(
                "cohort completed beyond original tail guard"
            );
        offerHot(observer);
        requireHealthy(observer);
        std::cout << "HOT_CAPTURE scheduled=" << hotCounts->scheduled
                  << " offered=" << hotCounts->offered
                  << " admitted=" << hotCounts->admitted
                  << " rejected=" << hotCounts->rejected
                  << " driver_missed=" << hotCounts->driverMissed
                  << " pending=" << hotCounts->pending
                  << " retried=0 peak_pending="
                  << hotCounts->peakPending << std::endl;
        std::cout << "COHORT_CAPTURE expected=" << Collector::expected
                  << " seen=" << observer.cohort->seen()
                  << " missing=" << observer.cohort->missing()
                  << " errors=" << observer.cohort->errors()
                  << " callback_total=" << observer.callbacks
                  << " late_selected=" << observer.lateSelected
                  << " end_reached=" << (Mono::now() >= observer.end)
                  << std::endl;
    }
    bool close()
    {
        if (physicallyClosed)
            return true;
        const auto end = Mono::now() + 60s;
        if (!drainOwners(end))
            return false;
        if (a)
            a->stop();
        if (b)
            b->stop();
        auto wait = [&](auto predicate)
        {
            auto remaining = std::chrono::duration_cast<
                std::chrono::milliseconds>(end - Mono::now());
            return remaining > 0ms &&
                   until(predicate, std::min(30000ms, remaining));
        };
        if (!wait(
                [&] {
                    return (!a || a->stats().stopped) &&
                           (!b || b->stats().stopped);
                }
            ))
            return false;
        const auto workerDrained = [](const auto& w)
        {
            return w.stopped && w.journalClosed &&
                   !w.journalPending && !w.activeJobs &&
                   !w.computing && !w.pendingOperations &&
                   !w.pendingBytes && !w.rpcPeers && !w.rpcActive &&
                   !w.completionFailed;
        };
        const auto wa = a ? a->stats()
                          : service::room::RoomWorker::Stats{},
                   wb = b ? b->stats()
                          : service::room::RoomWorker::Stats{};
        const bool physical = (!a || workerDrained(wa)) &&
                              (!b || workerDrained(wb));
        std::cout << "PHYSICAL_BARRIER proven=" << physical
                  << " authority_wal_closed="
                  << finalAuthority.journal.closed
                  << " worker_a_wal_closed=" << wa.journalClosed
                  << " worker_b_wal_closed=" << wb.journalClosed
                  << " worker_a_jobs=" << wa.activeJobs
                  << " worker_b_jobs=" << wb.activeJobs
                  << " worker_a_ops=" << wa.pendingOperations
                  << " worker_b_ops=" << wb.pendingOperations
                  << " worker_a_bytes=" << wa.pendingBytes
                  << " worker_b_bytes=" << wb.pendingBytes
                  << " worker_a_rpc=" << wa.rpcActive
                  << " worker_b_rpc=" << wb.rpcActive
                  << " worker_a_peers=" << wa.rpcPeers
                  << " worker_b_peers=" << wb.rpcPeers << std::endl;
        if (!physical)
            return false;
        sample("physical_closed");
        a.reset();
        b.reset();
        io.restart();
        io.poll();
        physicallyClosed = true;
        return true;
    }
    ~Harness()
    {
        if (!physicallyClosed)
            close();
    }
};
int main(int argc, char** argv)
{
    if (argc != 3 ||
        std::string(argv[2]) != (Formal ? "--formal" : "--smoke"))
        return 64;
    const std::filesystem::path output = argv[1];
    std::filesystem::create_directories(output);
    const auto before = fdCount(), threadsBefore = taskCount();
    BridgeObserver observer;
    bool ran = false, closed = false, restarted = false;
    Authority::Stats finalAuthority;
    std::size_t peakFD = 0, peakRSS = 0;
    std::shared_ptr<Harness::HotCounts> hot;
    std::cout << "SCOPE managed=1 automatic=1 normal_rooms=" << Rooms
              << " signed_players=" << TotalRooms * 2
              << " hot_rooms=" << HotRooms
              << " trusted_component_entry=1 public_gateway_auth=0 "
                 "formal_profile="
              << Formal << " measure_seconds=" << MeasureSeconds
              << " formal_slo=0" << std::endl;
    {
        Harness h(output);
        hot = h.hotCounts;
        try
        {
            h.open();
            h.bootstrap();
            h.restartAutomatic(observer);
            restarted = h.bootstrapOwnersDrained &&
                        h.workerIdentityPreserved;
            h.runCohort(observer);
            ran = true;
        }
        catch (const std::exception& ex)
        {
            std::cout << "BRIDGE_ERROR " << ex.what() << std::endl;
        }
        closed = h.close();
        finalAuthority = h.finalAuthority;
        peakFD = h.peakFD;
        peakRSS = h.peakRSS;
        if (!closed)
        {
            std::cout << "CLOSE_FAILURE graceful=0 physical_closed=0"
                      << std::endl;
            std::_Exit(3);
        }
    }
    const auto after = fdCount(), threadsAfter = taskCount();
    const auto upper = observer.cohort
                           ? observer.cohort->p99UpperBoundNanos(
                                 finalAuthority
                                     .autoAckObservationFailures,
                                 closed
                             )
                           : std::nullopt;
    const bool valid = ran && restarted && closed &&
                       !finalAuthority.failed &&
                       !finalAuthority.autoAckObservationFailures &&
                       !observer.invalid && observer.armed &&
                       observer.cohort &&
                       observer.cohort->complete() &&
                       observer.histogram.sampleCount ==
                           Collector::expected &&
                       observer.callbacks ==
                           finalAuthority.autoApplied &&
                       upper &&
                       (!Formal ||
                        (*upper <= 10000000ULL &&
                         hot->scheduled == HotRate * MeasureSeconds &&
                         hot->offered == hot->scheduled &&
                         !hot->driverMissed && !hot->pending)) &&
                       before == after &&
                       threadsBefore == threadsAfter;
    std::cout << "HOT_FINAL scheduled=" << hot->scheduled
              << " offered=" << hot->offered
              << " admitted=" << hot->admitted
              << " rejected=" << hot->rejected
              << " driver_missed=" << hot->driverMissed
              << " pending=" << hot->pending
              << " unknown_batches=" << hot->unknown << " retried=0"
              << std::endl;
    std::cout << "BRIDGE_RESULT accepted=" << valid
              << " expected=" << Collector::expected << " seen="
              << (observer.cohort ? observer.cohort->seen() : 0)
              << " missing="
              << (observer.cohort ? observer.cohort->missing()
                                  : Collector::expected)
              << " collector_errors="
              << (observer.cohort ? observer.cohort->errors() : 0)
              << " observer_failures="
              << finalAuthority.autoAckObservationFailures
              << " authority_failed=" << finalAuthority.failed
              << " callback_total=" << observer.callbacks
              << " auto_applied=" << finalAuthority.autoApplied
              << " auto_due=" << finalAuthority.autoDue
              << " auto_admitted=" << finalAuthority.autoAdmitted
              << " pending_auto_debt="
              << finalAuthority.pendingAutoDebt
              << " sample_count=" << observer.histogram.sampleCount
              << " late_selected=" << observer.lateSelected
              << " p99_upper_ns="
              << (upper ? std::to_string(*upper) : "unavailable")
              << " physical_closed=" << closed
              << " fd_before=" << before << " fd_after=" << after
              << " threads_before=" << threadsBefore
              << " threads_after=" << threadsAfter
              << " peak_fd=" << peakFD << " peak_rss_kb=" << peakRSS
              << " formal_slo=0" << std::endl;
    return valid ? 0 : 3;
}
