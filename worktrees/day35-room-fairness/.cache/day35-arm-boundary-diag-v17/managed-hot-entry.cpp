#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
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
#include "RoomCapacityPlan.h"
#include "auth/JwtTokens.h"
#include "lobby/ReplayArchiver.h"
#include "lobby/RoomCoordinator.h"
#include "room/RoomWire.h"
#include "room/RoomWorker.h"
using namespace std::chrono_literals;
using namespace service::lobby;
using Authority = LobbyAuthority;
using Mono = std::chrono::steady_clock;
// One explicit same-deployment profile drives both real Workers and
// the production Coordinator capacity derivation. It is not Health data.
constexpr std::size_t DeploymentCommands = 1024;
constexpr std::size_t DeploymentDataBytes = std::size_t{1} << 30;
const std::array<RoomClient::WorkerProfile, 2>& deploymentProfiles()
{
    static const std::array<RoomClient::WorkerProfile, 2> profiles{{
        {"room-a", 256, 16, 16 * 1024 * 1024, 65536,
         4, 256 * 1024, 1028, 257},
        {"room-b", 256, 16, 16 * 1024 * 1024, 65536,
         4, 256 * 1024, 1028, 257}}};
    return profiles;
}
service::lobby::detail::CapacityPlan deploymentCapacity()
{
    const auto plan = service::lobby::detail::CapacityPlan::derive(
        deploymentProfiles(), DeploymentCommands, DeploymentDataBytes);
    if (!plan)
        throw std::runtime_error("invalid explicit deployment capacity");
    return *plan;
}
// Compile the explicit smoke or formal profile; neither changes the
// collector.
#ifndef ARENA_FORMAL_ENTRY
#define ARENA_FORMAL_ENTRY 0
#endif
constexpr bool Formal = ARENA_FORMAL_ENTRY != 0;
constexpr std::size_t Rooms = Formal ? 1000 : 2;
constexpr std::size_t HotRooms = 1;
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
    /** @brief Bounds correlation state independently of six million
     * offers. */
    struct HotCounts
    {
        static constexpr std::size_t Slots = 2048;
        enum Phase : unsigned
        {
            Free,
            Submitted,
            AwaitReceipt
        };
        struct Slot
        {
            /// Producer reserves this cell; owner releases it after
            /// outcome.
            std::atomic<unsigned> phase{Free};
            /// Globally unique offered actor sequence, never
            /// rewritten/retried.
            std::uint64_t offeredSequence = 0;
            /// Canonical acceptance cursor assigned only by the owner
            /// mutation.
            std::uint64_t operationSequence = 0;
        };
        std::array<Slot, Slots> slots{};
        /// Owner-only receipt set; producer never reads this storage.
        std::array<std::size_t, Slots> awaiting{};
        std::size_t awaitingCount = 0;
        std::atomic<std::uint64_t> offered{0}, apiAccepted{0},
            apiRejected{0};
        std::atomic<std::uint64_t> confirmedInWindow{0}, boundaryUnknown{0},
            outsideWindow{0}, binBoundaryUnknown{0};
        std::atomic<std::uint64_t> walAdmitted{0}, ingressRejected{0},
            unknown{0};
        std::atomic<std::uint64_t> completionRejected{0},
            unknownReceipts{0};
        /// Single-producer bins contain only submit brackets wholly inside
        /// that 10ms bin. Cross-bin calls are reported separately.
        /// Inspected only after
        /// join.
        std::array<std::uint32_t, MeasureSeconds * 100>
            offersPer10ms{}, apiAcceptedPer10ms{};
        std::atomic<std::uint64_t> callbacksPending{0},
            peakPending{0};
        std::atomic<std::uint64_t> applied{0}, gap{0}, duplicate{0},
            stale{0};
        std::atomic<std::uint64_t> conflict{0}, notMember{0},
            invalid{0};
        std::atomic<std::uint64_t> domainReject{0}, workerOverload{0},
            malformedReceipt{0};
        std::atomic<std::uint64_t> auditOverflow{0}, unresolved{0},
            generatorMissed{0};
        std::atomic<std::uint64_t> lastOfferedMono{0},
            maxOfferLatenessNanos{0};
        /// Error enum indices are fixed by the actual Authority
        /// header.
        std::array<std::atomic<std::uint64_t>, 5> apiErrors{},
            completionErrors{};
        std::atomic<bool> stop{false}, producerDone{false};
    };
    /// Callbacks retain bounded shared state through real Authority
    /// drain.
    std::shared_ptr<HotCounts>
        hotCounts = std::make_shared<HotCounts>();
    /// Sole producer calls only the thread-safe Authority admission
    /// API.
    std::thread hotProducer;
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
    RoomCoordinator::Stats finalCoordinator;
    bool finalCoordinatorObserved = false, finalAuthorityObserved = false;
    std::size_t ownerGeneration = 0;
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
               "poisoned,archive_closed,owner_generation,coordinator_counter_available,"
               "authority_journal_counter_available,coordinator_rejected,"
               "worker_a_dropped,worker_b_dropped,authority_journal_conflicts,"
               "authority_journal_rejected,authority_journal_io_failures,"
               "authority_ingress_qos_rejected,authority_ingress_qos_activated,"
               "coordinator_queued_data_actions,coordinator_queued_control_actions,"
               "coordinator_data_credit_bytes,coordinator_data_credit_peak,"
               "coordinator_data_byte_rejected\n";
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
        const auto observedAuthority = authority ? au :
            (finalAuthorityObserved ? finalAuthority : Authority::Stats{});
        const auto observedCoordinator = coordinator ? co :
            (finalCoordinatorObserved ? finalCoordinator : RoomCoordinator::Stats{});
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
                << st.poisoned << ',' << st.closed << ','
                << ownerGeneration << ','
                << (bool(coordinator) || finalCoordinatorObserved) << ','
                << (bool(authority) || finalAuthorityObserved) << ','
                << observedCoordinator.rejected << ','
                << wa.dropped << ',' << wb.dropped << ','
                << observedAuthority.journal.conflicts << ','
                << observedAuthority.journal.rejected << ','
                << observedAuthority.journal.ioFailures << ','
                << observedAuthority.ingressQosRejected << ','
                << observedAuthority.ingressQosActivated << ','
                << observedCoordinator.queuedDataActions << ','
                << observedCoordinator.queuedControlActions << ','
                << observedCoordinator.dataBytes << ','
                << observedCoordinator.dataBytesPeak << ','
                << observedCoordinator.dataByteRejected << '\n';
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
            auditHot();
        }
        return predicate();
    }

    void
    openOwners(bool automatic, BridgeObserver* observer = nullptr)
    {
        ++ownerGeneration;
        finalCoordinatorObserved = false;
        finalAuthorityObserved = false;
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
        c.directoryLimits.maxCommands = DeploymentCommands;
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
        const auto capacity = deploymentCapacity();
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
        co.client.workerProfiles.assign(
            deploymentProfiles().begin(), deploymentProfiles().end());
        co.maxDataBytes = DeploymentDataBytes;
        // I/R/B are resolved by the actual production constructor from
        // these exact Worker profiles and the actual Authority budget.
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
        std::cout << "CAPACITY_CONFIG owner_generation=" << ownerGeneration
                  << " worker_profile_count=" << deploymentProfiles().size()
                  << " authority_commands=" << DeploymentCommands
                  << " coordinator_inflight_model=" << capacity.inflight
                  << " coordinator_data_model=" << capacity.data
                  << " coordinator_control_model=" << capacity.control
                  << " coordinator_admin_model=" << capacity.admin
                  << " coordinator_rpc_model=" << capacity.transports
                  << " coordinator_batch_model=" << capacity.batch
                  << " coordinator_data_bytes=" << capacity.dataBytes
                  << " data_credit_is_rss=0"
                  << " profiles_are_health_advertisements=0" << std::endl;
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
            const auto& profiles = deploymentProfiles();
            const auto found = std::find_if(
                profiles.begin(), profiles.end(),
                [&](const auto& profile) { return profile.nodeId == node; });
            if (found == profiles.end())
                throw std::runtime_error("missing actual Worker profile");
            c.maxInflight = found->maxInflight;
            c.computeThreads = found->computeThreads;
            c.maxPendingBytes = found->maxPendingBytes;
            c.maxPendingOperations = found->maxPendingOperations;
            c.maxRoomJobs = found->maxRoomJobs;
            c.maxRoomPendingBytes = found->maxRoomPendingBytes;
            c.maxRoomPendingOperations = found->maxRoomPendingOperations;
            c.messageBudget = found->messageBudget;
            std::cout << "CAPACITY_WORKER node=" << c.nodeId
                      << " max_inflight=" << c.maxInflight
                      << " compute_threads=" << c.computeThreads
                      << " pending_bytes=" << c.maxPendingBytes
                      << " pending_operations=" << c.maxPendingOperations
                      << " room_jobs=" << c.maxRoomJobs
                      << " room_bytes=" << c.maxRoomPendingBytes
                      << " room_operations=" << c.maxRoomPendingOperations
                      << " message_budget=" << c.messageBudget << std::endl;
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
    /** @brief Bootstrap-only setup rechecks the actual registry binding.
     * HOT offers use the real submitIngress API. This setup mirrors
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
    /** @brief Audits ACK-published receipts on the sole IO owner.
     * No per-offer log or unbounded collection is retained. Source
     * receipt absence, parse failure and capacity loss remain
     * explicit failures.
     */
    void auditHot()
    {
        auto& counts = *hotCounts;
        if (!authority || !counts.awaitingCount)
            return;
        const auto view = authority->snapshot();
        if (!view)
            return;
        const auto* route = view->directory->find(identities.back());
        for (std::size_t i = 0; i < counts.awaitingCount;)
        {
            const auto index = counts.awaiting[i];
            auto& slot = counts.slots[index];
            bool terminal = false;
            if (!route)
            {
                ++counts.unknown;
                ++counts.unknownReceipts;
                terminal = true;
            }
            else
            {
                const auto receipt = route->receipts.find(
                    std::to_string(slot.operationSequence)
                );
                if (receipt == route->receipts.end())
                {
                    ++counts.unknown;
                    ++counts.unknownReceipts;
                    terminal = true;
                }
                else if (receipt->second.applied)
                {
                    arena::protocol::Envelope reply;
                    if (!reply.ParseFromString(
                            receipt->second.response
                        ))
                        ++counts.malformedReceipt;
                    else if (reply.has_room_input_response())
                    {
                        using namespace arena::protocol;
                        switch (reply.room_input_response().result())
                        {
                        case ROOM_INPUT_APPLIED:
                            ++counts.applied;
                            break;
                        case ROOM_INPUT_GAP:
                            ++counts.gap;
                            break;
                        case ROOM_INPUT_DUPLICATE:
                            ++counts.duplicate;
                            break;
                        case ROOM_INPUT_STALE:
                            ++counts.stale;
                            break;
                        case ROOM_INPUT_CONFLICT:
                            ++counts.conflict;
                            break;
                        case ROOM_INPUT_NOT_MEMBER:
                            ++counts.notMember;
                            break;
                        case ROOM_INPUT_INVALID:
                            ++counts.invalid;
                            break;
                        default:
                            ++counts.malformedReceipt;
                            break;
                        }
                    }
                    else if (reply.has_error())
                    {
                        if (reply.error().code() ==
                            arena::protocol::ERR_UNAVAILABLE)
                            ++counts.workerOverload;
                        else
                            ++counts.domainReject;
                    }
                    else
                        ++counts.malformedReceipt;
                    terminal = true;
                }
            }
            if (!terminal)
            {
                ++i;
                continue;
            }
            counts
                .awaiting[i] = counts
                                   .awaiting[--counts.awaitingCount];
            slot.phase.store(
                HotCounts::Free,
                std::memory_order_release
            );
        }
        counts.unresolved.store(counts.awaitingCount);
    }

    /** @brief Starts a fixed-rate, no-retry input producer before
     * trusted T0. Every actual Authority::submitIngress call offers exactly
     * one input. The sequence is its unique scheduled ordinal, not a
     * sequence invented after overload. Rejected earlier ordinals may
     * therefore cause genuine Actor Gap results; these do not count
     * as valid applied hot load.
     */
    void startHot(const BridgeObserver& observer)
    {
        if (hotProducer.joinable())
            throw std::logic_error("producer already started");
        const auto begin = observer.start, end = observer.end;
        const auto identity = identities.back();
        // Freeze authenticated values from the real durable bootstrap.
        // submitIngress rechecks their authority on every command.
        const auto bootstrap = authority->snapshot();
        const auto image = bootstrap->roomImages.find(identity);
        if (image == bootstrap->roomImages.end() ||
            !image->second->managed ||
            image->second->managed->phase != service::room::RuntimePhase::Playing ||
            image->second->actor.incarnation != identity.incarnation)
            throw std::runtime_error("typed hot bootstrap is not Playing");
        const auto& member = image->second->managed->allocation.members[0];
        const auto entry = std::find_if(
            bootstrap->core.registry.entries.begin(),
            bootstrap->core.registry.entries.end(),
            [&](const auto& value) { return value.snapshot.playerId == member.playerId; });
        if (entry == bootstrap->core.registry.entries.end() ||
            entry->snapshot.presence != Presence::Online || !entry->leaseValid ||
            !entry->snapshot.roomId || entry->snapshot.roomId->value() != identity.room ||
            entry->snapshot.sessionId != member.sessionId ||
            entry->snapshot.roomEpoch != member.epoch ||
            entry->binding.playerId != member.playerId ||
            entry->binding.epoch != entry->snapshot.epoch ||
            entry->binding.connectionId != entry->snapshot.connectionId)
            throw std::runtime_error("typed hot bootstrap registry binding is not current");
        Authority::RoomIngress authenticated;
        authenticated.kind = Authority::RoomIngress::Kind::Input;
        authenticated.player = member.playerId.value();
        authenticated.sessionEpoch = entry->snapshot.epoch;
        authenticated.actorIncarnation = image->second->actor.incarnation;
        authenticated.membershipEpoch = member.epoch;
        // LobbyService::Config's actual default trusted lease policy.
        authenticated.transportLease = 1000ms;
        std::size_t bindings = 0;
        for (const auto& transport : bootstrap->meta.transports())
            if (transport.player_id() == authenticated.player &&
                transport.epoch() == authenticated.sessionEpoch &&
                transport.handle() == entry->binding.connectionId)
            {
                if (transport.token_expires_at_unix() <= wallNow() ||
                    transport.lease_deadline_nanos() <= monoNanos())
                    throw std::runtime_error("typed hot bootstrap transport is expired");
                authenticated.gatewayInstance = transport.gateway_instance();
                authenticated.externalConnection = transport.connection_id();
                ++bindings;
            }
        if (bindings != 1 || authenticated.gatewayInstance.empty() ||
            !authenticated.externalConnection)
            throw std::runtime_error("typed hot bootstrap transport is not unique");
        auto counts = hotCounts;
        Authority* const target = authority.get();
        hotProducer = std::thread(
            [counts, target, identity, authenticated = std::move(authenticated), begin, end]
            {
                constexpr std::uint64_t TotalOffers = HotRate *
                                                      MeasureSeconds;
                std::size_t cursor = 0, index = HotCounts::Slots;
                std::uint64_t activeSequence = 0;
                bool localPending = false;
                auto release = [&]
                {
                    if (index == HotCounts::Slots)
                        return;
                    auto& slot = counts->slots[index];
                    if (slot.offeredSequence != activeSequence)
                    {
                        ++counts->unknown;
                        return;
                    }
                    unsigned expected = HotCounts::Submitted;
                    if (!slot.phase.compare_exchange_strong(
                            expected,
                            HotCounts::Free,
                            std::memory_order_release
                        ))
                        ++counts->unknown;
                };
                try
                {
                    for (std::uint64_t sequence = 1;
                         sequence <= TotalOffers;
                         ++sequence)
                    {
                        activeSequence = sequence;
                        index = HotCounts::Slots;
                        const auto due = begin +
                                         std::chrono::nanoseconds(
                                             (sequence - 1) *
                                             (1000000000ULL / HotRate)
                                         );
                        if (Mono::now() < due)
                            std::this_thread::sleep_until(due);
                        if (counts->stop.load() || Mono::now() >= end)
                            break;
                        for (std::size_t checked = 0;
                             checked < HotCounts::Slots;
                             ++checked)
                        {
                            const auto candidate = cursor++ %
                                                   HotCounts::Slots;
                            unsigned free = HotCounts::Free;
                            if (counts->slots[candidate]
                                    .phase.compare_exchange_strong(
                                        free,
                                        HotCounts::Submitted,
                                        std::memory_order_acquire
                                    ))
                            {
                                index = candidate;
                                break;
                            }
                        }
                        if (index != HotCounts::Slots)
                        {
                            counts->slots[index]
                                .offeredSequence = sequence;
                            counts->slots[index]
                                .operationSequence = 0;
                        }
                        // Construct the bounded callbacks before
                        // counting an API call. A construction
                        // exception never invents an actual offer.
                        auto input = authenticated;
                        input.sequence = sequence;
                        input.dx = sequence % 2 ? 1 : -1;
                        input.dy = 0;
                        Authority::IngressCompletion completion =
                            [counts, index, identity, sequence](auto committed)
                        {
                            --counts->callbacksPending;
                            if (index != HotCounts::Slots &&
                                (counts->slots[index]
                                         .offeredSequence !=
                                     sequence ||
                                 counts->slots[index].phase.load(
                                     std::memory_order_acquire
                                 ) != HotCounts::Submitted))
                            {
                                ++counts->unknown;
                                return;
                            }
                            if (committed && committed->commit.reply)
                            {
                                ++counts->walAdmitted;
                                if (!committed->receipt ||
                                    committed->receipt->room != identity ||
                                    !committed->receipt->sequence)
                                {
                                    ++counts->unknown;
                                    ++counts->unknownReceipts;
                                    if (index != HotCounts::Slots)
                                        counts->slots[index].phase.store(
                                            HotCounts::Free, std::memory_order_release);
                                    return;
                                }
                                if (index != HotCounts::Slots)
                                {
                                    // The selector is published only by the actual WAL-ACK callback.
                                    counts->slots[index].operationSequence = committed->receipt->sequence;
                                    counts->slots[index].phase.store(
                                        HotCounts::AwaitReceipt,
                                        std::memory_order_release
                                    );
                                    counts->awaiting
                                        [counts->awaitingCount++] =
                                        index;
                                    counts->unresolved.store(
                                        counts->awaitingCount
                                    );
                                    return;
                                }
                                ++counts->unknown;
                                ++counts->unknownReceipts;
                            }
                            else if (committed)
                                ++counts->ingressRejected;
                            else
                            {
                                const auto
                                    error = static_cast<std::size_t>(
                                        committed.error()
                                    );
                                if (error <
                                    counts->completionErrors.size())
                                    ++counts->completionErrors[error];
                                if (committed.error() ==
                                    Authority::Error::OutcomeUnknown)
                                    ++counts->unknown;
                                else
                                    ++counts->completionRejected;
                            }
                            if (index != HotCounts::Slots)
                                counts->slots[index].phase.store(
                                    HotCounts::Free,
                                    std::memory_order_release
                                );
                        };
                        // Reserve callback accounting before submit: the owner may
                        // complete concurrently. Construct deadline before the bracket.
                        const auto deadline = Authority::Clock::now() + 1s;
                        const auto pending = ++counts->callbacksPending;
                        localPending = true;
                        auto peak = counts->peakPending.load();
                        while (pending > peak && !counts->peakPending.compare_exchange_weak(peak, pending)) {}
                        const auto submitBefore = Mono::now();
                        if (counts->stop.load() || submitBefore >= end)
                        {
                            --counts->callbacksPending;
                            localPending = false;
                            release();
                            break;
                        }
                        auto admitted = target->submitIngress(
                            std::move(input), deadline, std::move(completion));
                        const auto submitAfter = Mono::now();
                        // Gross actual calls are distinct from calls proven inside
                        // [T0,T1). A preemption spanning T1 invalidates the run.
                        ++counts->offered;
                        if (index == HotCounts::Slots)
                            ++counts->auditOverflow;
                        const bool inWindow = submitBefore >= begin && submitAfter < end;
                        std::size_t bin = counts->offersPer10ms.size();
                        if (inWindow)
                        {
                            ++counts->confirmedInWindow;
                            const auto lower = std::chrono::duration_cast<std::chrono::nanoseconds>(submitBefore - begin).count() / 10000000;
                            const auto upper = std::chrono::duration_cast<std::chrono::nanoseconds>(submitAfter - begin).count() / 10000000;
                            if (lower == upper)
                            {
                                bin = static_cast<std::size_t>(lower);
                                ++counts->offersPer10ms.at(bin);
                            }
                            else
                                ++counts->binBoundaryUnknown;
                        }
                        else if (submitBefore < end && submitAfter >= end)
                            ++counts->boundaryUnknown;
                        else
                            ++counts->outsideWindow;
                        const auto late = static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(submitBefore - due).count());
                        auto peakLate = counts->maxOfferLatenessNanos.load();
                        while (late > peakLate && !counts->maxOfferLatenessNanos.compare_exchange_weak(peakLate, late)) {}
                        counts->lastOfferedMono.store(std::chrono::duration_cast<std::chrono::nanoseconds>(submitBefore.time_since_epoch()).count());
                        localPending = false;
                        if (admitted)
                        {
                            ++counts->apiAccepted;
                            if (bin < counts->apiAcceptedPer10ms.size())
                                ++counts->apiAcceptedPer10ms.at(bin);
                        }
                        else
                        {
                            --counts->callbacksPending;
                            ++counts->apiRejected;
                            const auto
                                error = static_cast<std::size_t>(
                                    admitted.error()
                                );
                            if (error < counts->apiErrors.size())
                                ++counts->apiErrors[error];
                            release();
                        }
                    }
                }
                catch (...)
                {
                    // submit's implementation cannot throw after
                    // transferring a job. No failure fallback
                    // allocates or terminates this producer.
                    if (localPending)
                        --counts->callbacksPending;
                    release();
                    ++counts->unknown;
                    counts->stop.store(true);
                }
                counts->generatorMissed.store(
                    TotalOffers - counts->offered.load()
                );
                counts->producerDone.store(
                    true,
                    std::memory_order_release
                );
            }
        );
    }

    /** @brief Stops and joins the producer before the borrowed
     * Authority dies. */
    void stopHot()
    {
        hotCounts->stop.store(true);
        if (hotProducer.joinable())
            hotProducer.join();
        auditHot();
    }
    /** @brief Reports each layer separately; no domain rejection is
     * success. */
    void hotReport(const char* phase)
    {
        const auto& c = *hotCounts;
        std::cout << phase
                  << " scheduled=" << HotRate * MeasureSeconds
                  << " offered=" << c.offered
                  << " confirmed_in_window=" << c.confirmedInWindow
                  << " boundary_unknown=" << c.boundaryUnknown
                  << " outside_window=" << c.outsideWindow
                  << " bin_boundary_unknown=" << c.binBoundaryUnknown
                  << " api_accepted=" << c.apiAccepted
                  << " api_rejected=" << c.apiRejected
                  << " wal_admitted=" << c.walAdmitted
                  << " ingress_rejected=" << c.ingressRejected
                  << " completion_rejected=" << c.completionRejected
                  << " applied=" << c.applied << " gap=" << c.gap
                  << " duplicate=" << c.duplicate
                  << " stale=" << c.stale
                  << " conflict=" << c.conflict
                  << " not_member=" << c.notMember
                  << " invalid=" << c.invalid
                  << " worker_overload=" << c.workerOverload
                  << " domain_reject=" << c.domainReject
                  << " malformed_receipt=" << c.malformedReceipt
                  << " unknown=" << c.unknown
                  << " unknown_receipts=" << c.unknownReceipts
                  << " unresolved=" << c.unresolved
                  << " pending_callbacks=" << c.callbacksPending
                  << " peak_callbacks=" << c.peakPending
                  << " audit_overflow=" << c.auditOverflow
                  << " generator_missed=" << c.generatorMissed
                  << " max_offer_lateness_ns="
                  << c.maxOfferLatenessNanos
                  << " retried=0 distinct_sequence_per_actual_offer=1"
                  << " input_gap_is_not_valid_applied_load=1"
                  << " audit_slots=" << HotCounts::Slots
                  << " fixed_audit_bytes=" << sizeof(HotCounts)
                  << std::endl;
        if (c.producerDone.load(std::memory_order_acquire))
        {
            std::ofstream bins(output / "hot-offer-bins.csv");
            bins << "bracket_confirmed_elapsed_10ms,offers,api_admitted\n";
            for (std::size_t i = 0; i < c.offersPer10ms.size(); ++i)
                bins << i << ',' << c.offersPer10ms[i] << ','
                     << c.apiAcceptedPer10ms[i] << '\n';
        }
        for (std::size_t i = 0; i != c.apiErrors.size(); ++i)
            std::cout << "HOT_ERROR error_enum=" << i
                      << " synchronous=" << c.apiErrors[i]
                      << " completion=" << c.completionErrors[i]
                      << std::endl;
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
        {
            finalAuthority = au;
            finalAuthorityObserved = true;
        }
        if (coordinator)
        {
            finalCoordinator = co;
            finalCoordinatorObserved = true;
        }
        sample("owners_closed");
        std::cout << "COMPONENT_OWNER_FINAL mono_ns=" << monoNanos()
                  << " owner_generation=" << ownerGeneration
                  << " coordinator_present=" << bool(coordinator)
                  << " coordinator_rejected=" << co.rejected
                  << " queued_data_actions=" << co.queuedDataActions
                  << " queued_control_actions=" << co.queuedControlActions
                  << " data_credit_bytes=" << co.dataBytes
                  << " data_credit_peak=" << co.dataBytesPeak
                  << " data_byte_rejected=" << co.dataByteRejected
                  << " authority_present=" << bool(authority)
                  << " authority_journal_conflicts=" << au.journal.conflicts
                  << " authority_journal_rejected=" << au.journal.rejected
                  << " authority_journal_io_failures=" << au.journal.ioFailures
                  << " authority_ingress_qos_rejected=" << au.ingressQosRejected
                  << " authority_ingress_qos_activated=" << au.ingressQosActivated
                  << " counters_are_hot_business_classifications=0"
                  << std::endl;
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
        {
            // One diagnostic on the existing terminal failure path only.
            // Each stats snapshot is synchronized; hot counters are atomic.
            const auto au = authority ? authority->stats() : Authority::Stats{};
            const auto ar = archiver ? archiver->stats() : ReplayArchiver::Stats{};
            const auto st = archive ? archive->stats() : ReplayArchiveStore::Stats{};
            const auto& hot = *hotCounts;
            std::cout << "RUNTIME_FAILURE mono_ns=" << monoNanos()
                      << " authority_present=" << bool(authority)
                      << " archiver_present=" << bool(archiver)
                      << " archive_present=" << bool(archive)
                      << " authority_failed=" << au.failed
                      << " authority_pending=" << au.pending
                      << " authority_room_pending=" << au.roomPending
                      << " authority_write_inflight=" << au.writeInFlight
                      << " archiver_failed=" << ar.failed
                      << " archiver_rejected=" << ar.rejected
                      << " archiver_retries=" << ar.retries
                      << " archiver_pending=" << ar.pending
                      << " archiver_written_packs=" << ar.writtenPacks
                      << " archiver_published_groups=" << ar.publishedGroups
                      << " store_poisoned=" << st.poisoned
                      << " store_pending=" << st.pending
                      << " observer_invalid=" << observer.invalid
                      << " cohort_present=" << bool(observer.cohort)
                      << " cohort_errors=" << (observer.cohort ? observer.cohort->errors() : 0)
                      << " hot_offered=" << hot.offered
                      << " hot_api_accepted=" << hot.apiAccepted
                      << " hot_api_rejected=" << hot.apiRejected
                      << " hot_pending_callbacks=" << hot.callbacksPending
                      << " hot_completion_rejected=" << hot.completionRejected
                      << " hot_unknown=" << hot.unknown;
            for (std::size_t i = 0; i != hot.apiErrors.size(); ++i)
                std::cout << " hot_api_error_" << i << '=' << hot.apiErrors[i]
                          << " hot_completion_error_" << i << '=' << hot.completionErrors[i];
            std::cout << std::endl;
            throw std::runtime_error(
                "bridge runtime or collector failed"
            );
        }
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
        {
            // [DIAG-V17-ARM] Failure-only snapshots cannot change the arm decision.
            try
            {
                const auto afterArm = Mono::now();
                const auto au = authority ? authority->stats() : Authority::Stats{};
                const auto co = coordinator ? coordinator->stats() : RoomCoordinator::Stats{};
                const auto wa = a ? a->stats() : service::room::RoomWorker::Stats{};
                const auto wb = b ? b->stats() : service::room::RoomWorker::Stats{};
                std::cout << "DIAG-V17-ARM diagnostic_not_slo=1 before_arm_mono_ns=null"
                          << " after_arm_mono_ns="
                          << std::chrono::duration_cast<std::chrono::nanoseconds>(
                                 afterArm.time_since_epoch()).count()
                          << " fixed_start_mono_ns="
                          << std::chrono::duration_cast<std::chrono::nanoseconds>(
                                 observer.start.time_since_epoch()).count()
                          << " fixed_end_mono_ns="
                          << std::chrono::duration_cast<std::chrono::nanoseconds>(
                                 observer.end.time_since_epoch()).count()
                          << " warm_rooms=" << observer.cohort->warmRooms()
                          << " expected_warm_rooms=" << Rooms
                          << " callbacks=" << observer.callbacks
                          << " collector_errors=" << observer.cohort->errors()
                          << " observer_invalid=" << observer.invalid
                          << " histogram_count=" << observer.histogram.sampleCount
                          << " owner_generation=" << ownerGeneration
                          << " authority_available=" << bool(authority)
                          << " authority_pending=" << au.pending
                          << " authority_room_pending=" << au.roomPending
                          << " authority_write=" << au.writeInFlight
                          << " authority_failed=" << au.failed
                          << " auto_due=" << au.autoDue
                          << " auto_admitted=" << au.autoAdmitted
                          << " auto_applied=" << au.autoApplied
                          << " auto_debt=" << au.pendingAutoDebt
                          << " auto_observation_errors=" << au.autoAckObservationFailures
                          << " coordinator_available=" << bool(coordinator)
                          << " coordinator_ready=" << co.ready
                          << " coordinator_jobs=" << co.inflight
                          << " coordinator_rpc=" << co.rpcInflight
                          << " coordinator_wal=" << co.walInflight
                          << " coordinator_rejected=" << co.rejected
                          << " queued_data=" << co.queuedDataActions
                          << " queued_control=" << co.queuedControlActions
                          << " data_credit_bytes=" << co.dataBytes
                          << " data_credit_peak=" << co.dataBytesPeak
                          << " data_byte_rejected=" << co.dataByteRejected
                          << " worker_a_available=" << bool(a)
                          << " worker_a_jobs=" << wa.activeJobs
                          << " worker_a_computing=" << wa.computing
                          << " worker_a_bytes=" << wa.pendingBytes
                          << " worker_a_operations=" << wa.pendingOperations
                          << " worker_a_dropped=" << wa.dropped
                          << " worker_a_rpc=" << wa.rpcActive
                          << " worker_a_peers=" << wa.rpcPeers
                          << " worker_a_journal=" << wa.journalPending
                          << " worker_b_available=" << bool(b)
                          << " worker_b_jobs=" << wb.activeJobs
                          << " worker_b_computing=" << wb.computing
                          << " worker_b_bytes=" << wb.pendingBytes
                          << " worker_b_operations=" << wb.pendingOperations
                          << " worker_b_dropped=" << wb.dropped
                          << " worker_b_rpc=" << wb.rpcActive
                          << " worker_b_peers=" << wb.rpcPeers
                          << " worker_b_journal=" << wb.journalPending
                          << " snapshots_are_sequential=1" << std::endl;
            }
            catch (...)
            {
                // Preserve the original failure even if optional diagnostics cannot allocate.
            }
            throw std::runtime_error(
                "real automatic warmup could not arm before fixed T0"
            );
        }
        sample("armed");
        startHot(observer);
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
            auditHot();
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
        stopHot();
        requireHealthy(observer);
        hotReport("HOT_CAPTURE");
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
        stopHot();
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
        std::cout << "COMPONENT_WORKER_FINAL mono_ns=" << monoNanos()
                  << " owner_generation=" << ownerGeneration
                  << " coordinator_observed=" << finalCoordinatorObserved
                  << " coordinator_rejected="
                  << (finalCoordinatorObserved ? finalCoordinator.rejected : 0)
                  << " queued_data_actions="
                  << (finalCoordinatorObserved ? finalCoordinator.queuedDataActions : 0)
                  << " queued_control_actions="
                  << (finalCoordinatorObserved ? finalCoordinator.queuedControlActions : 0)
                  << " data_credit_observed=" << finalCoordinatorObserved
                  << " data_credit_bytes="
                  << (finalCoordinatorObserved ? finalCoordinator.dataBytes : 0)
                  << " data_credit_peak="
                  << (finalCoordinatorObserved ? finalCoordinator.dataBytesPeak : 0)
                  << " data_byte_rejected="
                  << (finalCoordinatorObserved ? finalCoordinator.dataByteRejected : 0)
                  << " worker_a_present=" << bool(a)
                  << " worker_b_present=" << bool(b)
                  << " worker_a_dropped=" << wa.dropped
                  << " worker_b_dropped=" << wb.dropped
                  << " authority_journal_observed=" << finalAuthorityObserved
                  << " authority_journal_conflicts="
                  << (finalAuthorityObserved ? finalAuthority.journal.conflicts : 0)
                  << " authority_journal_rejected="
                  << (finalAuthorityObserved ? finalAuthority.journal.rejected : 0)
                  << " authority_journal_io_failures="
                  << (finalAuthorityObserved ? finalAuthority.journal.ioFailures : 0)
                  << " authority_ingress_qos_rejected=" << (finalAuthorityObserved ? finalAuthority.ingressQosRejected : 0)
                  << " authority_ingress_qos_activated=" << (finalAuthorityObserved ? finalAuthority.ingressQosActivated : 0)
                  << " counters_are_hot_business_classifications=0"
                  << std::endl;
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
                 "room_ingress_at_tick=1 generic_control_flood=0 "
                 "typed_public_room_ingress=1 hot_transport_lease_ms=1000 "
                 "coordinator_max_batch="
              << deploymentCapacity().batch
              << " historical_v5_max_batch=128 coordinator_max_inflight="
              << deploymentCapacity().inflight
              << " coordinator_data_action_cap=" << 2 * deploymentCapacity().inflight
              << " coordinator_control_action_cap=" << deploymentCapacity().inflight
              << " coordinator_total_action_cap=" << 3 * deploymentCapacity().inflight
              << " historical_shared_action_cap=256 "
                 "production_max_batch_equivalent=1 "
                 "component_counters_are_hot_business_classifications=0 "
                 "worker_journal_conflicts_public_stats_available=0 "
                 "private_journal_instance_trace=0 private_co_attribution=0 "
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
                       upper && hot->producerDone &&
                       hot->offered == HotRate * MeasureSeconds &&
                       !hot->generatorMissed &&
                       hot->confirmedInWindow == HotRate * MeasureSeconds &&
                       !hot->boundaryUnknown && !hot->outsideWindow &&
                       !hot->callbacksPending &&
                       hot->walAdmitted > 0 && hot->applied > 0 &&
                       !hot->unknown && !hot->unresolved &&
                       !hot->auditOverflow && !hot->gap &&
                       !hot->duplicate && !hot->stale &&
                       !hot->conflict && !hot->notMember &&
                       !hot->invalid && !hot->domainReject &&
                       !hot->workerOverload &&
                       !hot->malformedReceipt &&
                       (!Formal || *upper <= 10000000ULL) &&
                       before == after &&
                       threadsBefore == threadsAfter;
    std::cout << "HOT_FINAL offered=" << hot->offered
              << " callbacks_pending=" << hot->callbacksPending
              << " api_accepted=" << hot->apiAccepted
              << " api_rejected=" << hot->apiRejected
              << " ingress_rejected=" << hot->ingressRejected
              << " completion_rejected=" << hot->completionRejected
              << " audit_overflow=" << hot->auditOverflow
              << " unknown_receipts=" << hot->unknownReceipts
              << " duplicate=" << hot->duplicate
              << " stale=" << hot->stale
              << " conflict=" << hot->conflict
              << " not_member=" << hot->notMember
              << " invalid=" << hot->invalid
              << " domain_reject=" << hot->domainReject
              << " worker_overload=" << hot->workerOverload
              << " malformed_receipt=" << hot->malformedReceipt
              << " confirmed_in_window=" << hot->confirmedInWindow
              << " boundary_unknown=" << hot->boundaryUnknown
              << " outside_window=" << hot->outsideWindow
              << " bin_boundary_unknown=" << hot->binBoundaryUnknown
              << " wal_admitted=" << hot->walAdmitted
              << " applied=" << hot->applied << " gap=" << hot->gap
              << " unresolved=" << hot->unresolved
              << " generator_missed=" << hot->generatorMissed
              << " unknown=" << hot->unknown << " retried=0"
              << std::endl;
    for (std::size_t i = 0; i != hot->apiErrors.size(); ++i)
        std::cout << "HOT_FINAL_ERROR error_enum=" << i
                  << " synchronous=" << hot->apiErrors[i]
                  << " completion=" << hot->completionErrors[i]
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
