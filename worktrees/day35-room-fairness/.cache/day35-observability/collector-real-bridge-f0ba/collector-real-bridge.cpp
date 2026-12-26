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
#include "lobby/ReplayArchiver.h"
#include "lobby/RoomCoordinator.h"
#include "room/RoomWorker.h"
using namespace std::chrono_literals;
using namespace service::lobby;
using Authority = LobbyAuthority;
using Mono = std::chrono::steady_clock;
constexpr std::size_t Rooms = 2;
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

using Collector = arena::benchmark::DueCohortCollector<Rooms, 20>;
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
        Mono::time_point now
    )
    {
        if (cohort)
            throw std::logic_error(
                "bridge cannot rebind its observed Authority"
            );
        instance = authority;
        warmStart = now;
        start = warmStart + 10s;
        end = start + 1s;
        cohort.emplace(authority, ids, bitmap, histogram, warmStart);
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
        c.registry.maxPlayers = 1024;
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
            observer
                ->bind(authority.get(), {id(0), id(1)}, warmStart);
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
    static RoomIdentity id(std::size_t i)
    {
        return {1000 + i, 1 + i};
    }
    void bootstrap()
    {
        for (std::size_t start = 0; start < Rooms; start += 32)
        {
            const auto stop = std::min(Rooms, start + 32);
            transact(
                [start, stop](auto& work, auto cb)
                {
                    for (auto i = start; i < stop; ++i)
                    {
                        const auto identity = id(i);
                        auto* p = work.meta.add_pending_rooms();
                        p->set_room_id(identity.room);
                        p->set_incarnation(identity.incarnation);
                        p->set_created_unix_ms(
                            static_cast<std::uint64_t>(work.wallNow) *
                            1000
                        );
                        p->set_deadline_nanos(
                            std::chrono::duration_cast<
                                std::chrono::nanoseconds>(
                                (work.now + 10s).time_since_epoch()
                            )
                                .count()
                        );
                        work.meta.set_incarnation_high_water(
                            identity.incarnation
                        );
                    }
                    capture(std::move(cb));
                }
            );
            coordinator->wake();
            if (!until(
                    [&]
                    {
                        auto view = authority->snapshot();
                        for (auto i = start; i < stop; ++i)
                            if (!view->directory->find(id(i)))
                                return false;
                        return true;
                    },
                    9s
                ))
                throw std::runtime_error("real worker create replies "
                                         "were not canonical ACKed");
            transact(
                [start, stop](auto& work, auto cb)
                {
                    for (auto i = start; i < stop; ++i)
                    {
                        auto identity = id(i);
                        auto player = i + 1;
                        auto epoch = work.meta.reserved_epoch() + 1;
                        work.meta.set_reserved_epoch(epoch);
                        auto handle = work.meta.transport_high_water(
                                      ) +
                                      1;
                        work.meta.set_transport_high_water(handle);
                        service::auth::IssuedToken verified{
                            "synthetic-trusted-fixture",
                            {arena::domain::PlayerId{player},
                             epoch,
                             static_cast<std::uint64_t>(
                                 work.wallNow + 3600
                             )}};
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
                        if (!installed ||
                            !work.online->joinRoom(
                                binding,
                                arena::domain::RoomId{identity.room}
                            ))
                            throw std::runtime_error(
                                "trusted registry join failed"
                            );
                        auto* t = work.meta.add_transports();
                        t->set_gateway_instance(
                            "native-component-fixture"
                        );
                        t->set_connection_id(handle + 100);
                        t->set_handle(handle);
                        t->set_player_id(player);
                        t->set_epoch(epoch);
                        t->set_token_expires_at_unix(
                            work.wallNow + 3600
                        );
                        t->set_lease_deadline_nanos(
                            std::chrono::duration_cast<
                                std::chrono::nanoseconds>(
                                (work.now + 1h).time_since_epoch()
                            )
                                .count()
                        );
                        auto* pending = work.meta
                                            .mutable_pending_rooms();
                        for (int j = pending->size(); j-- > 0;)
                            if (pending->Get(j).room_id() ==
                                identity.room)
                                pending->DeleteSubrange(j, 1);
                    }
                    capture(std::move(cb));
                }
            );
            sample("bootstrap");
            std::cout << "BOOTSTRAP " << stop
                      << " mono_ns=" << monoNanos() << std::endl;
        }
        auto view = authority->snapshot();
        if (view->roomImages.size() != Rooms ||
            view->core.registry.entries.size() != Rooms ||
            view->meta.pending_rooms_size() != 0)
            throw std::runtime_error(
                "not exact bridge durable joined rooms"
            );
        for (const auto& [identity, image] : view->roomImages)
            if (image->logicalCutoff || image->actor.tick)
                throw std::runtime_error(
                    "tick ran before both bridge rooms created and "
                    "joined"
                );
        std::cout << "BOOTSTRAP_COMPLETE rooms=" << Rooms
                  << " revision=" << view->revision << std::endl;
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
            io.run_for(5ms);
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
        requireHealthy(observer);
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
    if (argc != 2)
        return 64;
    const std::filesystem::path output = argv[1];
    std::filesystem::create_directories(output);
    const auto before = fdCount(), threadsBefore = taskCount();
    BridgeObserver observer;
    bool ran = false, closed = false, restarted = false;
    Authority::Stats finalAuthority;
    std::size_t peakFD = 0, peakRSS = 0;
    std::cout << "SCOPE plumbing_only=1 automatic=1 normal_rooms=2 "
                 "trusted_unmanaged_players_per_room=1 hot_rooms=0 "
                 "formal_slo=0"
              << std::endl;
    {
        Harness h(output);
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
                       upper && before == after &&
                       threadsBefore == threadsAfter;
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
