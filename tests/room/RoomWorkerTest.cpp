#include "room/RoomWorker.h"

#include <dlfcn.h>
#include <execinfo.h>
#include <unistd.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <optional>
#include <stdexcept>
#include <thread>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "room/RoomWire.h"

namespace
{
std::atomic<bool> holdSync{false}, syncEntered{false},
    failSync{false};
std::atomic<bool> holdSuccessfulSync{false},
    successfulSyncHeld{false};
std::atomic<unsigned> failScheduling{0}, failedScheduling{0};
std::atomic<std::uint64_t> slowRoom{0};
std::atomic<bool> cpuEntered{false};
// Test-only pause gates real RoomStep calls during lifecycle setups.
std::atomic<std::uint64_t> pausedRoom{0};
std::atomic<bool> pauseEntered{false};
} // namespace
extern "C" void* realNew(std::size_t) asm("__real__Znwm");
extern "C" void* wrappedNew(std::size_t) asm("__wrap__Znwm");
extern "C" void* wrappedNew(std::size_t size)
{
    static thread_local bool probing = false;
    const auto mode = failScheduling.load();
    if (mode && !probing && size >= 64)
    {
        probing = true;
        void* frames[32];
        const auto n = ::backtrace(frames, 32);
        probing = false;
        const auto* needle = mode == 2 ? "prepareCompletion"
                                       : "ThreadPool6submit";
        bool point = false, ring = false;
        for (int i = 0; i < n; ++i)
        {
            Dl_info info{};
            if (!::dladdr(frames[i], &info) || !info.dli_sname)
                continue;
            if (mode == 4)
            {
                point =
                    point ||
                    std::strcmp(
                        info.dli_sname,
                        "_ZN7service4room10RoomWorker5State4pumpEv"
                    ) == 0;
                ring = ring ||
                       (std::strstr(info.dli_sname, "St4pairImm") &&
                        (std::strstr(info.dli_sname, "_Deque_base") ||
                         std::strstr(info.dli_sname, "St5deque")));
            }
            else
                point = point ||
                        std::strstr(info.dli_sname, needle) !=
                            nullptr;
        }
        if (point && (mode != 4 || (ring && size == 512)) &&
            failScheduling.exchange(0))
        {
            ++failedScheduling;
            const char message[] =
                "[TEST-FAULT] targeted allocation rejected\n";
            ::write(2, message, sizeof(message) - 1);
            throw std::bad_alloc{};
        }
    }
    return realNew(size);
}
extern "C" int __real_fdatasync(int);
/** @brief Test-only linker barrier, never a production worker
 * callback. */
extern "C" int __wrap_fdatasync(int descriptor)
{
    char path[64], target[4096];
    const auto length = std::snprintf(
        path,
        sizeof(path),
        "/proc/self/fd/%d",
        descriptor
    );
    const auto size = length > 0 ? ::readlink(
                                       path,
                                       target,
                                       sizeof(target) - 1
                                   )
                                 : -1;
    if (size > 0)
    {
        target[size] = 0;
        if (std::string_view(target, static_cast<std::size_t>(size))
                    .find("room-cache-") != std::string_view::npos &&
            holdSync.load())
        {
            syncEntered.store(true);
            while (holdSync.load())
                ::usleep(500);
        }
        if (std::string_view(target, static_cast<std::size_t>(size))
                    .find("room-cache-") != std::string_view::npos &&
            failSync.exchange(false))
        {
            errno = EIO;
            return -1;
        }
    }
    const auto result = __real_fdatasync(descriptor);
    // Preserve a real successful sync while withholding only its
    // return to the journal worker. Failure injection stays separate.
    if (result == 0 && size > 0 &&
        std::string_view(target, static_cast<std::size_t>(size))
                .find("room-cache-") != std::string_view::npos &&
        holdSuccessfulSync.load())
    {
        successfulSyncHeld.store(true);
        while (holdSuccessfulSync.load())
            ::usleep(500);
    }
    return result;
}

extern "C" std::expected<
    service::room::RuntimeProposal,
    service::room::RuntimeError>
realRoomStep(const service::room::RuntimeImage&, const service::room::RuntimeCutoff&) asm(
    "__real__ZN7service4room11RoomRuntime4stepERKNS0_"
    "12RuntimeImageERKNS0_13RuntimeCutoffE"
);
extern "C" std::expected<
    service::room::RuntimeProposal,
    service::room::RuntimeError>
wrappedRoomStep(const service::room::RuntimeImage&, const service::room::RuntimeCutoff&) asm(
    "__wrap__ZN7service4room11RoomRuntime4stepERKNS0_"
    "12RuntimeImageERKNS0_13RuntimeCutoffE"
);
extern "C" std::expected<
    service::room::RuntimeProposal,
    service::room::RuntimeError>
wrappedRoomStep(
    const service::room::RuntimeImage& image,
    const service::room::RuntimeCutoff& cutoff
)
{
    const auto room = image.actor.roomId.value();
    if (pausedRoom.load() == room)
    {
        pauseEntered.store(true);
        pauseEntered.notify_all();
        while (pausedRoom.load() == room)
            pausedRoom.wait(room);
    }
    if (slowRoom.load() == image.actor.roomId.value())
    {
        cpuEntered.store(true);
        const auto until = std::chrono::steady_clock::now() +
                           std::chrono::milliseconds(500);
        while (std::chrono::steady_clock::now() < until)
            std::atomic_signal_fence(std::memory_order_seq_cst);
    }
    return realRoomStep(image, cutoff);
}
namespace
{
using namespace std::chrono_literals;
using namespace service::room;
namespace pb = arena::room;
using Client = arena::internal_rpc::Client;
using Status = arena::rpc::Status;
struct SyncRelease
{
    ~SyncRelease()
    {
        holdSync.store(false);
        holdSuccessfulSync.store(false);
    }
};
RuntimeAuthorization auth(std::uint64_t player = 1)
{
    return {
        {PlayerId{player}, SessionId{player + 10}, player + 20},
        player + 30,
        player + 40,
        true};
}
RuntimeCutoff cutoff(const RuntimeImage& current)
{
    return {
        {auth()},
        {auth()},
        {},
        static_cast<std::int64_t>(current.logicalCutoff + 1) *
            50000000,
        100 + current.logicalCutoff};
}
template <class T> T unwrap(std::expected<T, wire::CodecError> value)
{
    if (!value)
        throw std::runtime_error("wire fixture encoding failed");
    return std::move(*value);
}
struct Harness
{
    boost::asio::io_context io;
    std::filesystem::path directory;
    std::unique_ptr<RoomWorker> worker;
    std::unique_ptr<Client> client;
    std::string node;
    explicit Harness(
        std::string name = "node-a",
        std::size_t maxInflight = 8,
        std::size_t maxRooms = 16
    )
        : node(std::move(name))
    {
        std::string pattern = (std::filesystem::temp_directory_path(
                               ) /
                               "arena-room-worker-XXXXXX")
                                  .string();
        std::vector<char> text(pattern.begin(), pattern.end());
        text.push_back(0);
        auto* created = ::mkdtemp(text.data());
        if (!created)
            throw std::runtime_error(
                "private test directory unavailable"
            );
        directory = created;
        start(maxInflight, maxRooms);
    }
    void start(
        std::size_t maxInflight = 8,
        std::size_t maxRooms = 16,
        bool waitReady = true,
        std::function<void(RoomWorker::Config&)> configure = {}
    )
    {
        RoomWorker::Config config;
        config.nodeId = node;
        config.token = std::string(48, 'R');
        config.directory = directory;
        config.maxInflight = maxInflight;
        config.maxRooms = maxRooms;
        config.maxStages = 16;
        if (configure)
            configure(config);
        worker = std::make_unique<RoomWorker>(
            io.get_executor(),
            std::move(config)
        );
        client = std::make_unique<Client>(
            io.get_executor(),
            boost::asio::ip::tcp::endpoint{
                boost::asio::ip::address_v4::loopback(),
                worker->port()},
            32
        );
        if (waitReady)
        {
            EXPECT_TRUE(until([&] { return worker->stats().ready; }));
        }
    }
    template <class Predicate>
    bool
    until(Predicate predicate, std::chrono::milliseconds budget = 3s)
    {
        const auto deadline = std::chrono::steady_clock::now() +
                              budget;
        while (!predicate() &&
               std::chrono::steady_clock::now() < deadline)
        {
            io.restart();
            io.run_for(1ms);
            std::this_thread::sleep_for(1ms);
        }
        return predicate();
    }
    void close()
    {
        holdSync.store(false);
        holdSuccessfulSync.store(false);
        if (client)
            client->stop();
        if (worker)
            worker->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return (!client || !client->inflight()) &&
                       (!worker || worker->stats().stopped);
            },
            5s
        ));
        if (worker)
        {
            auto stats = worker->stats();
            EXPECT_EQ(stats.activeJobs, 0);
            EXPECT_EQ(stats.journalPending, 0);
            EXPECT_EQ(stats.rpcActive, 0);
            EXPECT_EQ(stats.rpcPeers, 0);
            EXPECT_TRUE(stats.journalClosed);
        }
        client.reset();
        worker.reset();
        io.restart();
        io.poll();
    }
    ~Harness()
    {
        close();
        std::error_code ignored;
        std::filesystem::remove_all(directory, ignored);
    }
    arena::rpc::Request request(
        std::string method,
        std::string payload,
        std::string caller = "lobby"
    ) const
    {
        arena::rpc::Request r;
        r.set_method(std::move(method));
        r.set_payload(std::move(payload));
        r.set_service_token(std::string(48, 'R'));
        r.set_protocol_version(1);
        r.set_caller_service(caller);
        r.set_target_service("room");
        r.add_service_path(caller);
        r.set_correlation_id("room-worker-contract");
        return r;
    }
    arena::rpc::Response callRequest(arena::rpc::Request request)
    {
        auto result = std::make_shared<
            std::optional<arena::rpc::Response>>();
        auto accepted = client->call(
            std::move(request),
            {},
            [result](auto value) { *result = std::move(value); }
        );
        if (!accepted)
        {
            arena::rpc::Response r;
            r.set_status(accepted.error());
            return r;
        }
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error("real Room RPC fixture timed out"
            );
        return std::move(**result);
    }
    arena::rpc::Response call(
        std::string method,
        std::string payload,
        std::string caller = "lobby"
    )
    {
        return callRequest(request(
            std::move(method),
            std::move(payload),
            std::move(caller)
        ));
    }
    template <class Message>
    arena::rpc::Response
    call(std::string method, const Message& message)
    {
        return call(
            std::move(method),
            unwrap(wire::serializeMessage(message))
        );
    }
    template <class Message>
    Message reply(const arena::rpc::Response& response)
    {
        EXPECT_EQ(response.status(), arena::rpc::OK);
        Message message;
        if (!wire::parseMessage(response.payload(), message))
            throw std::runtime_error("typed Room reply invalid");
        return message;
    }
    pb::Image
    create(std::uint64_t room = 7, std::uint64_t incarnation = 9)
    {
        pb::CreateRequest r;
        r.set_version(1);
        r.set_worker_id(worker->stats().workerId);
        r.set_room_id(room);
        r.set_incarnation(incarnation);
        *r.mutable_policy() = unwrap(wire::packPolicy(RuntimePolicy{})
        );
        return reply<pb::CreateReply>(call("room.create", r)).image();
    }
    pb::ActivateRequest activation(
        const pb::Image& image,
        std::uint64_t epoch = 1,
        std::uint64_t revision = 1,
        std::string transfer = {}
    ) const
    {
        pb::ActivateRequest r;
        r.set_version(1);
        r.set_worker_id(worker->stats().workerId);
        r.set_owner_epoch(epoch);
        r.set_directory_revision(revision);
        *r.mutable_image() = image;
        r.set_transfer_id(std::move(transfer));
        return r;
    }
    pb::StageRequest staging(
        const pb::Image& image,
        std::uint64_t epoch = 2,
        std::string transfer = "transfer-1"
    ) const
    {
        pb::StageRequest r;
        r.set_version(1);
        r.set_worker_id(worker->stats().workerId);
        r.set_owner_epoch(epoch);
        r.set_transfer_id(std::move(transfer));
        *r.mutable_image() = image;
        return r;
    }
    pb::ExecuteRequest execution(
        const pb::Image& image,
        std::uint64_t epoch = 1,
        std::vector<RuntimeCommand> commands = {}
    ) const
    {
        auto current = unwrap(wire::unpackImage(image));
        auto cut = cutoff(current);
        pb::ExecuteRequest r;
        r.set_version(1);
        r.set_worker_id(worker->stats().workerId);
        r.set_owner_epoch(epoch);
        *r.mutable_base() = image;
        auto cursor = image.cursor();
        for (const auto& command : commands)
        {
            auto& op = *r.add_operations();
            op.set_cursor(++cursor);
            op.set_logical_tick(0);
            op.set_kind(pb::OP_COMMAND);
            op.set_payload(unwrap(wire::encodeCommand(command)));
        }
        auto& op = *r.add_operations();
        op.set_cursor(++cursor);
        op.set_logical_tick(image.logical_tick() + 1);
        op.set_kind(pb::OP_TICK);
        op.set_payload(unwrap(wire::encodeCutoff(cut)));
        return r;
    }
};
RuntimeCommand input(std::uint64_t sequence)
{
    RuntimeCommand c;
    c.kind = RuntimeCommandKind::Input;
    c.caller = auth();
    c.incarnation = 9;
    c.sequence = sequence;
    c.dx = 1;
    return c;
}
std::size_t descriptors()
{
    std::size_t result = 0;
    for (const auto& entry :
         std::filesystem::directory_iterator("/proc/self/fd"))
    {
        (void)entry;
        ++result;
    }
    return result;
}
TEST(
    RoomWorker,
    RealRpcCreateExecuteAndForwardCacheHaveOneCanonicalImage
)
{
    Harness h;
    auto image = h.create();
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    auto request = h.execution(image);
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::CONFLICT
    );
    auto active = h.activation(image);
    ASSERT_EQ(
        h.call("room.activate", active).status(),
        arena::rpc::OK
    );
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().journalPending == 0; })
    );
    const auto disk = h.worker->stats().journalFileBytes;
    auto executed = h.reply<pb::ExecuteReply>(
        h.call("room.execute", h.execution(image, 1, {input(1)}))
    );
    ASSERT_EQ(executed.results_size(), 1);
    ASSERT_TRUE(executed.results(0).has_input());
    EXPECT_EQ(executed.results(0).input(), pb::APPLIED);
    EXPECT_EQ(executed.image().physical_tick(), 1);
    EXPECT_EQ(executed.image().cursor(), 2);
    EXPECT_EQ(executed.image().logical_tick(), 1);
    ASSERT_TRUE(executed.has_replay());
    auto tick = wire::decodeTick(executed.replay());
    ASSERT_TRUE(tick);
    EXPECT_EQ(tick->checksum, executed.image().checksum());
    EXPECT_EQ(
        h.worker->stats().journalFileBytes,
        disk
    ); // execute is an isolated proposal.
    auto next = h.activation(executed.image(), 1, 2);
    ASSERT_EQ(h.call("room.activate", next).status(), arena::rpc::OK);
    EXPECT_EQ(
        h.worker->stats().journalFileBytes,
        disk
    ); // same-epoch install is process-local.
    EXPECT_EQ(
        h.call("room.activate", active).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.execute", h.execution(image)).status(),
        arena::rpc::CONFLICT
    );
    auto duplicate = h.reply<pb::ExecuteReply>(h.call(
        "room.execute",
        h.execution(executed.image(), 1, {input(1)})
    ));
    ASSERT_EQ(duplicate.results_size(), 1);
    EXPECT_EQ(duplicate.results(0).input(), pb::DUPLICATE);
}
TEST(
    RoomWorker,
    StageIsDurableInactiveIdempotentAndRequiresExactTransferActivation
)
{
    Harness source("source"), target("target");
    auto image = source.create();
    auto stage = target.staging(image);
    auto receipt = target.reply<pb::StageReceipt>(
        target.call("room.stage", stage)
    );
    EXPECT_EQ(receipt.fingerprint(), image.fingerprint());
    EXPECT_EQ(target.worker->stats().stages, 1);
    EXPECT_EQ(target.worker->stats().activeRoutes, 0);
    EXPECT_GT(target.worker->stats().journalFileBytes, 0);
    auto first = target.worker->stats().journalFileBytes;
    EXPECT_EQ(
        target.call("room.stage", stage).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(target.worker->stats().journalFileBytes, first);
    auto conflicting = stage;
    conflicting.set_transfer_id("other");
    EXPECT_EQ(
        target.call("room.stage", conflicting).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        target.call("room.execute", target.execution(image, 2))
            .status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        target
            .call(
                "room.activate",
                target.activation(image, 2, 9, "wrong")
            )
            .status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        target
            .call(
                "room.activate",
                target.activation(image, 2, 9, "transfer-1")
            )
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(target.worker->stats().stages, 0);
    EXPECT_EQ(target.worker->stats().activeRoutes, 1);
    auto future = target.reply<pb::ExecuteReply>(target.call(
        "room.execute",
        target.execution(image, 2, {input(1)})
    ));
    EXPECT_EQ(future.image().incarnation(), image.incarnation());
    EXPECT_EQ(future.image().physical_tick(), 1);
    const auto durableBytes = target.worker->stats().journalFileBytes;
    EXPECT_EQ(
        target
            .call(
                "room.activate",
                target.activation(future.image(), 2, 10, "transfer-1")
            )
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(target.worker->stats().journalFileBytes, durableBytes);
}
TEST(
    RoomWorker,
    RestartNeverAuthorizesOldInstanceAndNewEpochResumesCurrentImage
)
{
    Harness h;
    auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    auto proposal = h.reply<pb::ExecuteReply>(
        h.call("room.execute", h.execution(image, 1, {input(1)}))
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(proposal.image(), 1, 2))
            .status(),
        arena::rpc::OK
    );
    const auto old = h.worker->stats().workerId;
    h.close();
    h.start();
    ASSERT_NE(h.worker->stats().workerId, old);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_EQ(
        h.call("room.execute", h.execution(proposal.image()))
            .status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(proposal.image(), 1, 2))
            .status(),
        arena::rpc::CONFLICT
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(proposal.image(), 2, 3))
            .status(),
        arena::rpc::OK
    );
    auto next = h.reply<pb::ExecuteReply>(h.call(
        "room.execute",
        h.execution(proposal.image(), 2, {input(2)})
    ));
    auto resumed = wire::unpackImage(next.image());
    ASSERT_TRUE(resumed);
    ASSERT_EQ(resumed->actor.players.size(), 1);
    EXPECT_EQ(resumed->actor.players.front().sequence, 2);
    EXPECT_EQ(resumed->actor.tick, 2);
    EXPECT_EQ(resumed->actor.players.front().x, 2);
}
TEST(RoomWorker, WrongRoleWorkerEpochAndMalformedKernelAreRejected)
{
    Harness h;
    auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    auto request = h.execution(image);
    auto bytes = unwrap(wire::serializeMessage(request));
    EXPECT_EQ(
        h.call("room.execute", bytes, "gateway").status(),
        arena::rpc::UNAUTHENTICATED
    );
    auto legacy = h.request("room.execute", bytes);
    legacy.set_protocol_version(0);
    legacy.clear_caller_service();
    legacy.clear_target_service();
    legacy.clear_service_path();
    EXPECT_EQ(
        h.callRequest(std::move(legacy)).status(),
        arena::rpc::INCOMPATIBLE_VERSION
    );
    request.set_worker_id("node-a:00000000000000000000000000000000");
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::CONFLICT
    );
    request = h.execution(image, 2);
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::CONFLICT
    );
    auto invalid = unwrap(wire::unpackImage(image));
    ++invalid.actor.checksum;
    auto packed = unwrap(wire::packImage(invalid, 0));
    EXPECT_EQ(
        h.call("room.stage", h.staging(packed)).status(),
        arena::rpc::INVALID_ARGUMENT
    );
    request = h.execution(image, 1, {input(1)});
    request.mutable_operations(0)->set_logical_tick(
        image.logical_tick() + 1
    );
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::INVALID_ARGUMENT
    );
    request = h.execution(image);
    request.mutable_operations(0)->set_cursor(100);
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::INVALID_ARGUMENT
    );
    request = h.execution(image);
    request.mutable_operations(0)->set_kind(pb::OP_COMMAND);
    EXPECT_EQ(
        h.call("room.execute", request).status(),
        arena::rpc::INVALID_ARGUMENT
    );
    pb::CreateRequest old;
    old.set_version(2);
    old.set_worker_id(h.worker->stats().workerId);
    EXPECT_EQ(
        h.call("room.create", old).status(),
        arena::rpc::INCOMPATIBLE_VERSION
    );
}
TEST(
    RoomWorker,
    FreezeAndRetireKeepEpochFencesAndCannotPublishProposals
)
{
    Harness h;
    auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 4, 10)).status(),
        arena::rpc::OK
    );
    pb::HintRequest hint;
    hint.set_version(1);
    hint.set_worker_id(h.worker->stats().workerId);
    hint.set_owner_epoch(4);
    hint.set_directory_revision(11);
    hint.set_room_id(7);
    hint.set_incarnation(9);
    EXPECT_EQ(h.call("room.freeze", hint).status(), arena::rpc::OK);
    EXPECT_EQ(
        h.call("room.execute", h.execution(image, 4)).status(),
        arena::rpc::CONFLICT
    );
    hint.set_directory_revision(12);
    EXPECT_EQ(h.call("room.retire", hint).status(), arena::rpc::OK);
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 4, 13)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.stage", h.staging(image, 3)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 5, 13)).status(),
        arena::rpc::OK
    );
}
TEST(
    RoomWorker,
    OptionalLegacyReplayIsActuallyValidatedAgainstCompleteCurrentSnapshot
)
{
    Harness h;
    auto initial = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(initial)).status(),
        arena::rpc::OK
    );
    auto next = h.reply<pb::ExecuteReply>(
        h.call("room.execute", h.execution(initial, 1, {input(1)}))
    );
    auto initialValue = unwrap(wire::unpackImage(initial));
    ReplayLog log{
        initialValue.policy.actor,
        initialValue.actor,
        {unwrap(wire::decodeTick(next.replay()))}};
    auto stage = h.staging(next.image(), 2);
    stage.set_legacy_replay(unwrap(wire::encodeReplayLog(log)));
    EXPECT_EQ(h.call("room.stage", stage).status(), arena::rpc::OK);
    ++log.ticks.front().checksum;
    stage.set_owner_epoch(3);
    stage.set_transfer_id("bad-replay");
    stage.set_legacy_replay(unwrap(wire::encodeReplayLog(log)));
    EXPECT_EQ(
        h.call("room.stage", stage).status(),
        arena::rpc::INVALID_ARGUMENT
    );
}
TEST(
    RoomWorker,
    CancelledDurableJobKeepsPhysicalAdmissionUntilActualSyncAndStop
)
{
    Harness h("node-a", 1);
    auto image = h.create();
    holdSync.store(true);
    syncEntered.store(false);
    SyncRelease release;
    auto result = std::make_shared<
        std::optional<arena::rpc::Response>>();
    auto stage = h.staging(image);
    auto call = h.client->call(
        h.request(
            "room.stage",
            unwrap(wire::serializeMessage(stage))
        ),
        {},
        [result](auto r) { *result = std::move(r); }
    );
    ASSERT_TRUE(call);
    ASSERT_TRUE(h.until([&] { return syncEntered.load(); }));
    EXPECT_EQ(h.worker->stats().activeJobs, 1);
    EXPECT_EQ(h.worker->stats().journalPending, 1);
    EXPECT_EQ(h.worker->stats().stages, 0);
    EXPECT_EQ(
        h.call("room.create", pb::CreateRequest{}).status(),
        arena::rpc::OVERLOADED
    );
    call->cancel();
    ASSERT_TRUE(h.until([&] { return result->has_value(); }));
    EXPECT_EQ((**result).status(), arena::rpc::CANCELLED);
    h.worker->stop();
    EXPECT_EQ(h.worker->stats().activeJobs, 1);
    EXPECT_FALSE(h.worker->stats().stopped);
    holdSync.store(false);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
    EXPECT_EQ(h.worker->stats().journalPending, 0);
    EXPECT_EQ(h.worker->stats().stages, 1);
}
TEST(
    RoomWorker,
    CancelledQueuedControlReturnsAdmissionBeforeHeldDurableAck
)
{
    Harness h("node-a", 4);
    const auto image = h.create();
    const auto stage = h.staging(image);
    holdSync.store(true);
    syncEntered.store(false);
    SyncRelease release;
    auto results = std::make_shared<
        std::array<std::optional<arena::rpc::Response>, 3>>();
    auto callbacks = std::make_shared<std::array<unsigned, 3>>();
    const auto submit = [&](std::size_t index)
    {
        arena::internal_rpc::Options options;
        options.timeout = 10s;
        return h.client->call(
            h.request(
                "room.stage",
                unwrap(wire::serializeMessage(stage))
            ),
            std::move(options),
            [results, callbacks, index](auto response)
            {
                ++(*callbacks)[index];
                (*results)[index] = std::move(response);
            }
        );
    };
    auto active = submit(0);
    ASSERT_TRUE(active);
    ASSERT_TRUE(h.until([] { return syncEntered.load(); }));
    auto queued = submit(1);
    ASSERT_TRUE(queued);
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().activeJobs == 2; })
    );
    EXPECT_EQ(
        h.call("room.create", pb::CreateRequest{}).status(),
        arena::rpc::OVERLOADED
    );
    const auto dropped = h.worker->stats().dropped;
    queued->cancel();
    queued->cancel();
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return (*results)[1] && stats.activeJobs == 1 &&
                   stats.rpcActive == 1;
        }
    ));
    EXPECT_EQ((*results)[1]->status(), arena::rpc::CANCELLED);
    EXPECT_EQ((*callbacks)[1], 1u);
    EXPECT_TRUE(holdSync.load());
    EXPECT_EQ(h.worker->stats().journalPending, 1);
    EXPECT_EQ(h.worker->stats().stages, 0);
    auto replacement = submit(2);
    ASSERT_TRUE(replacement);
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().activeJobs == 2; })
    );
    EXPECT_EQ(h.worker->stats().dropped, dropped);
    EXPECT_FALSE((*results)[2]);
    replacement->cancel();
    active->cancel();
    ASSERT_TRUE(h.until(
        [&]
        {
            return (*results)[0] && (*results)[2] &&
                   h.worker->stats().activeJobs == 1;
        }
    ));
    EXPECT_EQ((*results)[0]->status(), arena::rpc::CANCELLED);
    EXPECT_EQ((*results)[2]->status(), arena::rpc::CANCELLED);
    h.worker->stop();
    EXPECT_EQ(h.worker->stats().activeJobs, 1);
    EXPECT_EQ(h.worker->stats().journalPending, 1);
    EXPECT_FALSE(h.worker->stats().stopped);
    holdSync.store(false);
    ASSERT_TRUE(h.until(
        [&]
        { return h.worker->stats().stopped && !h.client->inflight(); }
    ));
    const auto final = h.worker->stats();
    EXPECT_EQ(final.activeJobs, 0);
    EXPECT_EQ(final.journalPending, 0);
    EXPECT_EQ(final.rpcActive, 0);
    EXPECT_EQ(final.rpcPeers, 0);
    EXPECT_TRUE(final.journalClosed);
    EXPECT_EQ(final.stages, 1);
    for (const auto count : *callbacks)
        EXPECT_EQ(count, 1u);
}
TEST(
    RoomWorker, HealthRpcExposesPhysicalQueueAndDropsWhileCpuIsPaused
)
{
    Harness h;
    h.close();
    h.start(8, 16, true, [](auto& c) { c.maxRoomJobs = 2; });
    const auto image = h.create(7);
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    struct PauseRelease
    {
        ~PauseRelease()
        {
            pausedRoom.store(0);
            pausedRoom.notify_all();
        }
    } release;
    pauseEntered = false;
    pausedRoom = 7;
    auto replies = std::make_shared<
        std::array<std::optional<arena::rpc::Response>, 3>>();
    const auto submit = [&](std::size_t index)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(h.execution(image)))
            ),
            {},
            [replies, index](auto value)
            { (*replies)[index] = std::move(value); }
        );
    };
    auto first = submit(0);
    ASSERT_TRUE(first);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }));
    auto second = submit(1);
    ASSERT_TRUE(second);
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().activeJobs == 2; })
    );
    auto third = submit(2);
    ASSERT_TRUE(third);
    ASSERT_TRUE(h.until([&] { return (*replies)[2].has_value(); }));
    ASSERT_EQ((*replies)[2]->status(), arena::rpc::OVERLOADED);
    const auto health = h.reply<pb::HealthReply>(
        h.call("health.ready", std::string{})
    );
    const auto stats = h.worker->stats();
    EXPECT_TRUE(health.ready());
    EXPECT_EQ(health.stats().pending_operations(), 2);
    EXPECT_EQ(health.stats().pending_bytes(), stats.pendingBytes);
    EXPECT_GT(health.stats().pending_bytes(), 0);
    EXPECT_EQ(health.stats().computing(), 1);
    EXPECT_EQ(health.stats().dropped(), stats.dropped);
    EXPECT_EQ(health.stats().dropped(), 1);
    EXPECT_EQ(health.stats().max_round_operations(), 1);
    EXPECT_FALSE(health.stats().completion_failed());
    EXPECT_FALSE((*replies)[0]);
    EXPECT_FALSE((*replies)[1]);
    pausedRoom = 0;
    pausedRoom.notify_all();
    ASSERT_TRUE(h.until([&] { return (*replies)[0] && (*replies)[1]; }
    ));
    EXPECT_EQ((*replies)[0]->status(), arena::rpc::OK);
    EXPECT_EQ((*replies)[1]->status(), arena::rpc::OK);
    const auto drained = h.reply<pb::HealthReply>(
        h.call("health.ready", std::string{})
    );
    EXPECT_EQ(drained.stats().pending_operations(), 0);
    EXPECT_EQ(drained.stats().pending_bytes(), 0);
    EXPECT_EQ(drained.stats().computing(), 0);
    EXPECT_EQ(drained.stats().dropped(), 1);
    EXPECT_EQ(drained.stats().max_round_operations(), 1);
}
TEST(RoomWorker, HealthReportsRealCacheAndStopReleasesDescriptors)
{
    const auto baseline = descriptors();
    {
        Harness h;
        auto image = h.create();
        ASSERT_EQ(
            h.call("room.stage", h.staging(image)).status(),
            arena::rpc::OK
        );
        auto response = h.call("health.ready", std::string{});
        auto health = h.reply<pb::HealthReply>(response);
        EXPECT_TRUE(health.ready());
        EXPECT_EQ(health.worker_id(), h.worker->stats().workerId);
        EXPECT_EQ(health.stats().inactive_stages(), 1);
        EXPECT_GT(health.stats().physical_descriptors(), baseline);
        EXPECT_GT(health.stats().cache_bytes(), 0);
        h.close();
    }
    EXPECT_EQ(descriptors(), baseline);
}
TEST(
    RoomWorker,
    RoomCapacityIsBoundedAndRejectedActivationHasNoPartialCache
)
{
    Harness h("node-a", 8, 1);
    auto first = h.create(7), second = h.create(8);
    ASSERT_EQ(
        h.call("room.activate", h.activation(first)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(second)).status(),
        arena::rpc::OVERLOADED
    );
    EXPECT_EQ(h.worker->stats().activeRoutes, 1);
    EXPECT_EQ(
        h.call("room.execute", h.execution(second)).status(),
        arena::rpc::CONFLICT
    );
}
TEST(
    RoomWorker,
    IdenticalInactiveInitialProofCanBeRevalidatedAfterPreCreateCrash
)
{
    Harness h;
    const auto image = h.create();
    auto initial = h.staging(image, 1, "initial-7-9");
    ASSERT_EQ(h.call("room.stage", initial).status(), arena::rpc::OK);
    const auto old = h.worker->stats().workerId;
    h.close();
    h.start();
    ASSERT_NE(h.worker->stats().workerId, old);
    auto conflict = h.staging(image, 1, "initial-wrong");
    EXPECT_EQ(
        h.call("room.stage", conflict).status(),
        arena::rpc::CONFLICT
    );
    auto replacement = h.staging(image, 1, "initial-7-9");
    ASSERT_EQ(
        h.call("room.stage", replacement).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 1, 1)).status(),
        arena::rpc::OK
    );
    h.close();
    h.start();
    EXPECT_EQ(
        h.call("room.stage", h.staging(image, 1, "initial-7-9"))
            .status(),
        arena::rpc::CONFLICT
    );
}
TEST(
    RoomWorker,
    NewIncarnationStartsAtEpochOneWithoutWeakeningOldLifetimeFence
)
{
    Harness h;
    auto first = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(first, 4, 1)).status(),
        arena::rpc::OK
    );
    arena::room::HintRequest retired;
    retired.set_version(1);
    retired.set_worker_id(h.worker->stats().workerId);
    retired.set_owner_epoch(4);
    retired.set_directory_revision(2);
    retired.set_room_id(7);
    retired.set_incarnation(9);
    ASSERT_EQ(
        h.call("room.retire", retired).status(),
        arena::rpc::OK
    );
    const auto next = h.create(7, 10);
    ASSERT_EQ(
        h.call("room.stage", h.staging(next, 1, "initial-7-10"))
            .status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call(
             "room.activate",
             h.activation(next, 1, 3, "initial-7-10")
        )
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call("room.execute", h.execution(first, 4)).status(),
        arena::rpc::CONFLICT
    );
    auto proposal = h.reply<arena::room::ExecuteReply>(
        h.call("room.execute", h.execution(next, 1))
    );
    EXPECT_EQ(proposal.image().incarnation(), 10);
    EXPECT_EQ(proposal.image().physical_tick(), 1);
    EXPECT_EQ(h.worker->stats().activeRoutes, 1);
}
TEST(
    RoomWorker,
    StageOnlyRetirementPersistsFenceAndCannotReactivateSameEpoch
)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.stage", h.staging(image, 2, "migration-7-9-1"))
            .status(),
        arena::rpc::OK
    );
    pb::HintRequest hint;
    hint.set_version(1);
    hint.set_worker_id(h.worker->stats().workerId);
    hint.set_owner_epoch(2);
    hint.set_directory_revision(10);
    hint.set_room_id(7);
    hint.set_incarnation(9);
    ASSERT_EQ(h.call("room.retire", hint).status(), arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages, 0);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_EQ(
        h.call("room.stage", h.staging(image, 2, "migration-7-9-1"))
            .status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call(
             "room.activate",
             h.activation(image, 2, 11, "migration-7-9-1")
        )
            .status(),
        arena::rpc::CONFLICT
    );
    h.close();
    h.start();
    EXPECT_EQ(
        h.call("room.stage", h.staging(image, 2, "migration-7-9-1"))
            .status(),
        arena::rpc::CONFLICT
    );
    ASSERT_EQ(
        h.call("room.stage", h.staging(image, 4, "migration-7-9-3"))
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call(
             "room.activate",
             h.activation(image, 4, 12, "migration-7-9-3")
        )
            .status(),
        arena::rpc::OK
    );
}
TEST(RoomWorker, OldFreezeAndRetireKeepHigherEpochStageProof)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 1, 1)).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.stage", h.staging(image, 3, "migration-7-9-2"))
            .status(),
        arena::rpc::OK
    );
    pb::HintRequest hint;
    hint.set_version(1);
    hint.set_worker_id(h.worker->stats().workerId);
    hint.set_owner_epoch(1);
    hint.set_directory_revision(2);
    hint.set_room_id(7);
    hint.set_incarnation(9);
    const auto beforeFreeze = h.worker->stats().cacheBytes;
    ASSERT_EQ(h.call("room.freeze", hint).status(), arena::rpc::OK);
    EXPECT_LT(h.worker->stats().cacheBytes, beforeFreeze);
    EXPECT_EQ(h.worker->stats().stages, 1);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 1, 3)).status(),
        arena::rpc::CONFLICT
    );
    hint.set_directory_revision(3);
    ASSERT_EQ(h.call("room.retire", hint).status(), arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages, 1);
    ASSERT_EQ(
        h.call(
             "room.activate",
             h.activation(image, 3, 4, "migration-7-9-2")
        )
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call("room.freeze", hint).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(h.worker->stats().activeRoutes, 1);
}
TEST(
    RoomWorker,
    RestartReleasesDeadInstanceImagesAndPreservesEpochFences
)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 2, 4)).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.stage", h.staging(image, 3, "migration-next"))
            .status(),
        arena::rpc::OK
    );
    const auto oldRequest = h.execution(image, 2);
    const auto retained = h.worker->stats().cacheBytes;
    h.close();
    h.start();
    EXPECT_LT(h.worker->stats().cacheBytes, retained);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_EQ(h.worker->stats().stages, 1);
    EXPECT_EQ(
        h.call("room.execute", oldRequest).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 2, 4)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.stage", h.staging(image, 3, "migration-next"))
            .status(),
        arena::rpc::CONFLICT
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 4, 5)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(h.worker->stats().stages, 0);
    EXPECT_EQ(
        h.call("room.execute", h.execution(image, 4)).status(),
        arena::rpc::OK
    );
}
TEST(
    RoomWorker,
    StartupFenceCleanupWaitsForRealSyncAndStopDrainsItsLoan
)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    SyncRelease release;
    syncEntered.store(false);
    h.start(8, 16, false);
    holdSync.store(true);
    ASSERT_TRUE(h.until([] { return syncEntered.load(); }, 1s));
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_GT(h.worker->stats().journalPending, 0);
    EXPECT_EQ(
        h.call(
             "room.create",
             [&]
             {
                 pb::CreateRequest request;
                 request.set_version(1);
                 request.set_worker_id(h.worker->stats().workerId);
                 request.set_room_id(8);
                 request.set_incarnation(10);
                 *request.mutable_policy(
                 ) = unwrap(wire::packPolicy(RuntimePolicy{}));
                 return request;
             }()
        )
            .status(),
        arena::rpc::UNAVAILABLE
    );
    h.worker->stop();
    EXPECT_FALSE(h.worker->stats().stopped);
    holdSync.store(false);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_FALSE(h.worker->stats().ready);
    h.close();
    h.start();
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 1, 2)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 2, 3)).status(),
        arena::rpc::OK
    );
}
TEST(RoomWorker, StartupSyncFailureStaysUnreadyAndReopenRetainsFences)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 16, false);
    failSync.store(true);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_FALSE(failSync.load());
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_TRUE(h.worker->stats().journalClosed);
    EXPECT_EQ(h.worker->stats().journalPending, 0);
    h.close();
    h.start();
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 1, 2)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 2, 3)).status(),
        arena::rpc::OK
    );
}
TEST(RoomWorker, StartupCleansMultipleBatchesBeforeReadiness)
{
    Harness h("node-a", 8, 512);
    for (std::uint64_t id = 1; id <= 300; ++id)
    {
        const auto image = h.create(id, id);
        ASSERT_EQ(
            h.call("room.activate", h.activation(image, 1, id))
                .status(),
            arena::rpc::OK
        );
    }
    const auto before = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 512);
    EXPECT_TRUE(h.worker->stats().ready);
    EXPECT_EQ(h.worker->stats().activeRoutes, 0);
    EXPECT_LT(h.worker->stats().cacheBytes, before);
    const auto retained = h.worker->stats().cacheBytes;
    h.close();
    h.start(8, 512);
    EXPECT_EQ(h.worker->stats().cacheBytes, retained);
    const auto image = h.create(300, 300);
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 1, 301)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(image, 2, 302)).status(),
        arena::rpc::OK
    );
}
} // namespace
TEST(
    RoomWorker,
    UnrelatedCreateDoesNotWaitForSuccessfulControlJournalAck
)
{
    Harness h;
    const auto first = h.create(7), second = h.create(8);
    const auto initial = h.worker->stats();
    auto firstResult = std::make_shared<
        std::optional<arena::rpc::Response>>();
    auto secondResult = std::make_shared<
        std::optional<arena::rpc::Response>>();
    auto createResult = std::make_shared<
        std::optional<arena::rpc::Response>>();
    const auto submit =
        [&](std::string method, const auto& request, auto result)
    {
        return h.client->call(
            h.request(
                std::move(method),
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [result](auto reply) { *result = std::move(reply); }
        );
    };
    SyncRelease release;
    successfulSyncHeld.store(false);
    holdSuccessfulSync.store(true);
    const auto firstCall = submit(
        "room.activate",
        h.activation(first),
        firstResult
    );
    ASSERT_TRUE(firstCall);
    ASSERT_TRUE(h.until([] { return successfulSyncHeld.load(); }));
    ASSERT_FALSE(firstResult->has_value());
    ASSERT_EQ(h.worker->stats().journalPending, 1u);
    const auto secondCall = submit(
        "room.activate",
        h.activation(second),
        secondResult
    );
    ASSERT_TRUE(secondCall);
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().activeJobs == 2; })
    );
    pb::CreateRequest request;
    request.set_version(1);
    request.set_worker_id(h.worker->stats().workerId);
    request.set_room_id(9);
    request.set_incarnation(11);
    *request.mutable_policy(
    ) = unwrap(wire::packPolicy(RuntimePolicy{}));
    const auto createCall = submit(
        "room.create",
        request,
        createResult
    );
    ASSERT_TRUE(createCall);
    ASSERT_TRUE(
        h.until([&] { return createResult->has_value(); }, 500ms)
    );
    ASSERT_EQ(createResult->value().status(), arena::rpc::OK);
    const auto created = h.reply<pb::CreateReply>(createResult->value(
    ));
    EXPECT_EQ(created.image().room_id(), 9u);
    EXPECT_EQ(created.image().incarnation(), 11u);
    EXPECT_EQ(created.worker_id(), initial.workerId);
    EXPECT_FALSE(firstResult->has_value());
    EXPECT_FALSE(secondResult->has_value());
    const auto held = h.worker->stats();
    // Finishing Create must not clear the first Control's busy flag:
    // the second valid Activate still has no journal job of its own.
    EXPECT_EQ(held.journalPending, 1u);
    EXPECT_EQ(held.activeJobs, 2u);
    EXPECT_EQ(held.activeRoutes, 0u);
    EXPECT_EQ(held.journalFileBytes, initial.journalFileBytes);
    EXPECT_EQ(held.dropped, initial.dropped);
    holdSuccessfulSync.store(false);
    ASSERT_TRUE(h.until(
        [&]
        {
            return firstResult->has_value() &&
                   secondResult->has_value() &&
                   !h.worker->stats().journalPending &&
                   !h.worker->stats().activeJobs;
        }
    ));
    EXPECT_EQ(firstResult->value().status(), arena::rpc::OK);
    EXPECT_EQ(secondResult->value().status(), arena::rpc::OK);
    const auto completed = h.worker->stats();
    EXPECT_EQ(completed.activeRoutes, 2u);
    EXPECT_GT(completed.journalFileBytes, initial.journalFileBytes);
    EXPECT_EQ(completed.dropped, initial.dropped);
}

TEST(RoomWorker, UnrelatedExecuteDoesNotWaitForControlJournalAck)
{
    Harness h;
    const auto a = h.create(7), b = h.create(8), c = h.create(9);
    ASSERT_EQ(
        h.call("room.activate", h.activation(b)).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(c)).status(),
        arena::rpc::OK
    );
    holdSync.store(true);
    syncEntered.store(false);
    SyncRelease release;
    std::optional<arena::rpc::Response> ar, br, cr;
    auto submit =
        [&](std::string method, const auto& request, auto& result)
    {
        return h.client->call(
            h.request(
                method,
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [&result](auto response) { result = std::move(response); }
        );
    };
    auto ac = submit("room.activate", h.activation(a), ar);
    ASSERT_TRUE(ac);
    ASSERT_TRUE(h.until([] { return syncEntered.load(); }));
    auto bc = submit("room.execute", h.execution(b), br);
    auto cc = submit("room.execute", h.execution(c), cr);
    ASSERT_TRUE(bc);
    ASSERT_TRUE(cc);
    EXPECT_TRUE(h.until([&] { return br && cr; }, 100ms));
    EXPECT_FALSE(ar.has_value());
    EXPECT_EQ(h.worker->stats().journalPending, 1);
    holdSync.store(false);
    ASSERT_TRUE(h.until([&] { return ar && br && cr; }));
    EXPECT_EQ(ar->status(), arena::rpc::OK);
    EXPECT_EQ(br->status(), arena::rpc::OK);
    EXPECT_EQ(cr->status(), arena::rpc::OK);
}

TEST(RoomWorker, SlowRoomCannotOccupyOwnerOrAnotherRoomCpuSlot)
{
    Harness h;
    const auto a = h.create(7), b = h.create(8);
    ASSERT_EQ(
        h.call("room.activate", h.activation(a)).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(b)).status(),
        arena::rpc::OK
    );
    slowRoom.store(7);
    cpuEntered.store(false);
    struct Reset
    {
        ~Reset()
        {
            slowRoom.store(0);
        }
    } reset;
    std::optional<arena::rpc::Response> ar, br;
    auto ac = h.client->call(
        h.request(
            "room.execute",
            unwrap(wire::serializeMessage(h.execution(a)))
        ),
        {},
        [&](auto r) { ar = std::move(r); }
    );
    ASSERT_TRUE(ac);
    ASSERT_TRUE(h.until([] { return cpuEntered.load(); }, 100ms));
    auto bc = h.client->call(
        h.request(
            "room.execute",
            unwrap(wire::serializeMessage(h.execution(b)))
        ),
        {},
        [&](auto r) { br = std::move(r); }
    );
    ASSERT_TRUE(bc);
    ASSERT_TRUE(h.until([&] { return br.has_value(); }, 100ms));
    EXPECT_EQ(br->status(), arena::rpc::OK);
    EXPECT_FALSE(ar.has_value());
    EXPECT_GE(h.worker->stats().activeJobs, 1);
    ac->cancel();
    ASSERT_TRUE(h.until([&] { return ar.has_value(); }, 100ms));
    EXPECT_EQ(ar->status(), arena::rpc::CANCELLED);
    EXPECT_GE(h.worker->stats().activeJobs, 1);
    h.worker->stop();
    EXPECT_FALSE(h.worker->stats().stopped);
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
}

TEST(
    RoomWorker, RoomPhysicalLimitRejectsFloodWhileAnotherRoomAdvances
)
{
    Harness h;
    h.close();
    h.start(8, 16, true, [](auto& c) { c.maxRoomJobs = 2; });
    const auto a = h.create(7), b = h.create(8);
    ASSERT_EQ(
        h.call("room.activate", h.activation(a)).status(),
        arena::rpc::OK
    );
    ASSERT_EQ(
        h.call("room.activate", h.activation(b)).status(),
        arena::rpc::OK
    );
    slowRoom.store(7);
    cpuEntered.store(false);
    struct Reset
    {
        ~Reset()
        {
            slowRoom.store(0);
        }
    } reset;
    std::optional<arena::rpc::Response> first, second, third;
    auto submit = [&](auto& result)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(h.execution(a)))
            ),
            {},
            [&result](auto r) { result = std::move(r); }
        );
    };
    auto one = submit(first);
    ASSERT_TRUE(one);
    ASSERT_TRUE(h.until([] { return cpuEntered.load(); }, 100ms));
    auto two = submit(second);
    ASSERT_TRUE(two);
    ASSERT_TRUE(h.until(
        [&] { return h.worker->stats().activeJobs == 2; },
        100ms
    ));
    auto three = submit(third);
    ASSERT_TRUE(three);
    ASSERT_TRUE(h.until([&] { return third.has_value(); }, 100ms));
    EXPECT_EQ(third->status(), arena::rpc::OVERLOADED);
    EXPECT_FALSE(first.has_value());
    EXPECT_FALSE(second.has_value());
    EXPECT_EQ(h.worker->stats().pendingOperations, 2);
    EXPECT_EQ(h.worker->stats().computing, 1);
    EXPECT_GT(h.worker->stats().pendingBytes, 0);
    EXPECT_GT(h.worker->stats().dropped, 0);
    EXPECT_EQ(
        h.call("room.execute", h.execution(b)).status(),
        arena::rpc::OK
    );
    EXPECT_FALSE(first.has_value());
    EXPECT_FALSE(second.has_value());
    slowRoom.store(0);
    ASSERT_TRUE(h.until([&] { return first && second; }));
    EXPECT_EQ(first->status(), arena::rpc::OK);
    EXPECT_EQ(second->status(), arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
    EXPECT_EQ(h.worker->stats().maxRoundOperations, 1);
}
TEST(
    RoomWorker,
    EncodedByteBoundsAndActualOperationBudgetRejectBeforeCpu
)
{
    for (int gate = 0; gate < 5; ++gate)
    {
        Harness h;
        h.close();
        h.start(
            8,
            16,
            true,
            [&](auto& c)
            {
                if (gate == 0)
                    c.maxRoomPendingBytes = 1;
                if (gate == 1)
                    c.maxPendingBytes = 1;
                if (gate == 2)
                    c.maxRoomPendingOperations = 1;
                if (gate == 4)
                    c.maxPendingOperations = 1;
                c.messageBudget = 2;
            }
        );
        const auto image = h.create();
        ASSERT_EQ(
            h.call("room.activate", h.activation(image)).status(),
            arena::rpc::OK
        );
        const auto rejected = h.execution(
            image,
            1,
            gate == 3
                ? std::vector<RuntimeCommand>{input(1), input(2)}
                : std::vector<RuntimeCommand>{input(1)}
        );
        EXPECT_EQ(
            h.call("room.execute", rejected).status(),
            arena::rpc::OVERLOADED
        );
        EXPECT_EQ(h.worker->stats().computing, 0);
        EXPECT_EQ(h.worker->stats().pendingBytes, 0);
        EXPECT_EQ(h.worker->stats().pendingOperations, 0);
        EXPECT_EQ(h.worker->stats().maxRoundOperations, 0);
        if (gate == 3)
        {
            EXPECT_EQ(
                h.call(
                     "room.execute",
                     h.execution(image, 1, {input(1)})
                )
                    .status(),
                arena::rpc::OK
            );
            EXPECT_EQ(h.worker->stats().maxRoundOperations, 2);
        }
    }
}
TEST(RoomWorker, NewEpochDuringCpuFencesOldReplyBeforeDelivery)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    slowRoom.store(7);
    cpuEntered.store(false);
    struct Reset
    {
        ~Reset()
        {
            slowRoom.store(0);
        }
    } reset;
    std::optional<arena::rpc::Response> result;
    auto call = h.client->call(
        h.request(
            "room.execute",
            unwrap(wire::serializeMessage(h.execution(image)))
        ),
        {},
        [&](auto r) { result = std::move(r); }
    );
    ASSERT_TRUE(call);
    ASSERT_TRUE(h.until([] { return cpuEntered.load(); }, 100ms));
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 2, 2)).status(),
        arena::rpc::OK
    );
    EXPECT_FALSE(result.has_value());
    slowRoom.store(0);
    ASSERT_TRUE(h.until([&] { return result.has_value(); }));
    EXPECT_EQ(result->status(), arena::rpc::CONFLICT);
    EXPECT_EQ(
        h.call("room.execute", h.execution(image, 2)).status(),
        arena::rpc::OK
    );
}

TEST(RoomWorker, DestroyWithQueuedAndComputingJobsJoinsRealThreads)
{
    const auto threadCount = []
    {
        std::size_t n = 0;
        for (const auto& entry :
             std::filesystem::directory_iterator("/proc/self/task"))
        {
            (void)entry;
            ++n;
        }
        return n;
    };
    // Initialize any process runtime's first-thread helpers before
    // measuring every actual kernel task; no thread is filtered from
    // the baseline.
    std::atomic<int> joinedHelperTid{0};
    std::thread([&] { joinedHelperTid.store(::gettid()); }).join();
    ASSERT_GT(joinedHelperTid.load(), 0);
    // join() can return before Linux removes the helper's task entry.
    // Establish the full baseline only after that known task retires.
    const auto joinedTask = std::filesystem::path("/proc/self/task") /
                            std::to_string(joinedHelperTid.load());
    const auto helperDeadline = std::chrono::steady_clock::now() +
                                100ms;
    while (std::filesystem::exists(joinedTask) &&
           std::chrono::steady_clock::now() < helperDeadline)
        std::this_thread::yield();
    ASSERT_FALSE(std::filesystem::exists(joinedTask));
    const auto threads = threadCount(), fds = descriptors();
    {
        Harness h;
        const auto image = h.create();
        ASSERT_EQ(
            h.call("room.activate", h.activation(image)).status(),
            arena::rpc::OK
        );
        slowRoom.store(7);
        cpuEntered.store(false);
        struct Reset
        {
            ~Reset()
            {
                slowRoom.store(0);
            }
        } reset;
        std::optional<arena::rpc::Response> first, second;
        auto one = h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(h.execution(image)))
            ),
            {},
            [&](auto r) { first = std::move(r); }
        );
        ASSERT_TRUE(one);
        ASSERT_TRUE(h.until([] { return cpuEntered.load(); }, 100ms));
        auto two = h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(h.execution(image)))
            ),
            {},
            [&](auto r) { second = std::move(r); }
        );
        ASSERT_TRUE(two);
        ASSERT_TRUE(h.until(
            [&] { return h.worker->stats().activeJobs == 2; },
            100ms
        ));
        h.worker.reset();
        EXPECT_GT(threadCount(), threads);
        ASSERT_TRUE(h.until(
            [&]
            { return first && second && threadCount() == threads; },
            2s
        ));
        EXPECT_NE(first->status(), arena::rpc::OK);
        EXPECT_NE(second->status(), arena::rpc::OK);
    }
    EXPECT_EQ(threadCount(), threads);
    EXPECT_EQ(descriptors(), fds);
}

TEST(RoomWorker, PoisonedJournalRejectsAlreadyActivatedRoomExecute)
{
    Harness h;
    const auto image = h.create(8);
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    const auto other = h.create(7);
    failSync.store(true);
    ASSERT_EQ(
        h.call("room.stage", h.staging(other)).status(),
        arena::rpc::OUTCOME_UNKNOWN
    );
    EXPECT_FALSE(h.worker->stats().ready);
    EXPECT_EQ(
        h.call("room.execute", h.execution(image)).status(),
        arena::rpc::UNAVAILABLE
    );
}

TEST(
    RoomWorker,
    CompletionPreparationAndSubmitFailureReleaseExactlyOneLoan
)
{
    for (unsigned mode : {2u, 3u})
    {
        Harness h;
        const auto image = h.create();
        ASSERT_EQ(
            h.call("room.activate", h.activation(image)).status(),
            arena::rpc::OK
        );
        failedScheduling.store(0);
        failScheduling.store(mode);
        struct Reset
        {
            ~Reset()
            {
                failScheduling.store(0);
            }
        } reset;
        EXPECT_EQ(
            h.call("room.execute", h.execution(image)).status(),
            arena::rpc::OVERLOADED
        );
        EXPECT_EQ(failedScheduling.load(), 1);
        EXPECT_EQ(failScheduling.load(), 0);
        EXPECT_EQ(h.worker->stats().activeJobs, 0);
        EXPECT_EQ(h.worker->stats().pendingBytes, 0);
        EXPECT_EQ(h.worker->stats().pendingOperations, 0);
        EXPECT_EQ(h.worker->stats().computing, 0);
        EXPECT_EQ(
            h.call("room.execute", h.execution(image)).status(),
            arena::rpc::OK
        );
        h.close();
    }
}
TEST(RoomWorker, JournalPoisonDuringCpuRejectsTheCompletedProposal)
{
    Harness h;
    const auto image = h.create(8), other = h.create(7);
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    slowRoom.store(8);
    cpuEntered.store(false);
    struct Reset
    {
        ~Reset()
        {
            slowRoom.store(0);
        }
    } reset;
    std::optional<arena::rpc::Response> result;
    auto call = h.client->call(
        h.request(
            "room.execute",
            unwrap(wire::serializeMessage(h.execution(image)))
        ),
        {},
        [&](auto r) { result = std::move(r); }
    );
    ASSERT_TRUE(call);
    ASSERT_TRUE(h.until([] { return cpuEntered.load(); }, 100ms));
    failSync.store(true);
    ASSERT_EQ(
        h.call("room.stage", h.staging(other)).status(),
        arena::rpc::OUTCOME_UNKNOWN
    );
    EXPECT_FALSE(result.has_value());
    ASSERT_TRUE(h.until([&] { return result.has_value(); }));
    EXPECT_EQ(result->status(), arena::rpc::UNAVAILABLE);
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
}

TEST(
    RoomWorker,
    FailedReadyRingAllocationStillFinishesQuiescentShutdown
)
{
    Harness h;
    h.close();
    h.start(
        256,
        16,
        true,
        [](auto& config)
        {
            config.maxRoomJobs = 128;
            config.maxRoomPendingBytes = 1024 * 1024;
            config.maxPendingBytes = 4 * 1024 * 1024;
            config.maxRoomPendingOperations = 128;
        }
    );
    h.client = std::make_unique<Client>(
        h.io.get_executor(),
        boost::asio::ip::tcp::endpoint{
            boost::asio::ip::address_v4::loopback(),
            h.worker->port()},
        256
    );
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    pausedRoom.store(7);
    pauseEntered.store(false);
    failedScheduling.store(0);
    struct Reset
    {
        ~Reset()
        {
            pausedRoom.store(0);
            pausedRoom.notify_all();
            failScheduling.store(0);
        }
    } reset;
    auto replies = std::make_shared<
        std::vector<std::optional<arena::rpc::Response>>>(97);
    auto submit = [&](std::size_t i)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(h.execution(image)))
            ),
            {},
            [replies, i](auto r) { (*replies)[i] = std::move(r); }
        );
    };
    auto first = submit(0);
    ASSERT_TRUE(first);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }, 100ms));
    for (std::size_t i = 1; i < replies->size(); ++i)
        ASSERT_TRUE(submit(i));
    // Real admission is an event condition under the existing finite
    // fixture guard, independent of consumer pause duration and the
    // tick-lag SLO.
    ASSERT_TRUE(
        h.until([&] { return h.worker->stats().activeJobs == 97; })
    );
    ASSERT_EQ(h.worker->stats().pendingOperations, 97);
    ASSERT_EQ(h.worker->stats().computing, 1);
    ASSERT_EQ(h.worker->stats().dropped, 0);
    for (const auto& reply : *replies)
        ASSERT_FALSE(reply.has_value());
    pb::HintRequest frozen;
    frozen.set_version(1);
    frozen.set_worker_id(h.worker->stats().workerId);
    frozen.set_owner_epoch(1);
    frozen.set_directory_revision(2);
    frozen.set_room_id(7);
    frozen.set_incarnation(9);
    ASSERT_EQ(h.call("room.freeze", frozen).status(), arena::rpc::OK);
    ASSERT_EQ(h.worker->stats().journalPending, 0);
    ASSERT_EQ(h.worker->stats().activeRoutes, 0);
    ASSERT_EQ(h.worker->stats().activeJobs, 97);
    failScheduling.store(4);
    pausedRoom.store(0);
    pausedRoom.notify_all();
    ASSERT_TRUE(
        h.until([] { return failedScheduling.load() == 1; }, 1s)
    );
    EXPECT_EQ(failScheduling.load(), 0);
    EXPECT_TRUE(h.worker->stats().stopping);
    EXPECT_TRUE(
        h.until([&] { return h.worker->stats().stopped; }, 1500ms)
    );
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
    EXPECT_EQ(h.worker->stats().computing, 0);
    EXPECT_TRUE(h.worker->stats().journalClosed);
}

namespace
{
/** @brief Releases the existing CPU pause on every assertion exit. */
struct MailboxCpuPause
{
    explicit MailboxCpuPause(std::uint64_t room)
    {
        pauseEntered.store(false);
        pausedRoom.store(room);
    }
    ~MailboxCpuPause()
    {
        release();
    }
    void release()
    {
        pausedRoom.store(0);
        pausedRoom.notify_all();
    }
};
} // namespace

TEST(RoomWorker, MailboxPressureSeparatesRoomsAndIncarnations)
{
    Harness h;
    const auto hot = h.create(7, 9), other = h.create(8, 9),
               nextLifetime = h.create(7, 10);
    for (const auto* image : {&hot, &other, &nextLifetime})
        ASSERT_EQ(
            h.call("room.activate", h.activation(*image)).status(),
            arena::rpc::OK
        );
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).jobs, 0);
    EXPECT_EQ(h.worker->mailboxPressure(999, 9).jobs, 0);
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
    auto replies = std::make_shared<
        std::array<std::optional<arena::rpc::Response>, 3>>();
    const auto first = h.execution(hot);
    const auto queued = h.execution(hot, 1, {input(1)});
    const auto hotOperations = static_cast<std::size_t>(
        first.operations_size() + queued.operations_size()
    );
    MailboxCpuPause paused(7);
    auto submit = [&](const auto& request, std::size_t index)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [replies, index](auto response)
            { (*replies)[index] = std::move(response); }
        );
    };
    auto a = submit(first, 0);
    ASSERT_TRUE(a);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }));
    auto b = submit(queued, 1);
    ASSERT_TRUE(b);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 2 &&
                   stats.pendingOperations == hotOperations &&
                   stats.computing == 1;
        }
    ));
    const auto hotPressure = h.worker->mailboxPressure(7, 9);
    RecordProperty(
        "global_hot_jobs",
        static_cast<int>(h.worker->stats().activeJobs)
    );
    RecordProperty(
        "reported_hot_jobs",
        static_cast<int>(hotPressure.jobs)
    );
    EXPECT_EQ(hotPressure.jobs, 2);
    EXPECT_EQ(
        hotPressure.operations,
        static_cast<std::size_t>(
            first.operations_size() + queued.operations_size()
        )
    );
    EXPECT_GT(hotPressure.bytes, 0);
    EXPECT_EQ(h.worker->stats().computing, 1);
    EXPECT_EQ(h.worker->mailboxPressure(8, 9).jobs, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 10).jobs, 0);
    ASSERT_EQ(
        h.call("room.execute", h.execution(other)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(h.worker->mailboxPressure(8, 9).jobs, 0);
    auto c = submit(h.execution(nextLifetime), 2);
    ASSERT_TRUE(c);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 3 &&
                   stats.pendingOperations == hotOperations + 1 &&
                   stats.computing == 2;
        }
    ));
    const auto nextPressure = h.worker->mailboxPressure(7, 10);
    RecordProperty(
        "global_jobs_after_new_incarnation",
        static_cast<int>(h.worker->stats().activeJobs)
    );
    RecordProperty(
        "reported_new_incarnation_jobs",
        static_cast<int>(nextPressure.jobs)
    );
    EXPECT_EQ(nextPressure.jobs, 1);
    EXPECT_EQ(nextPressure.operations, 1);
    EXPECT_GT(nextPressure.bytes, 0);
    for (const auto& [room, incarnation] :
         {std::pair{0ULL, 0ULL},
          std::pair{7ULL, 11ULL},
          std::pair{999ULL, 9ULL}})
    {
        const auto unknown = h.worker->mailboxPressure(
            room,
            incarnation
        );
        EXPECT_EQ(unknown.jobs, 0);
        EXPECT_EQ(unknown.operations, 0);
        EXPECT_EQ(unknown.bytes, 0);
    }
    const auto stillHot = h.worker->mailboxPressure(7, 9);
    EXPECT_EQ(stillHot.jobs, hotPressure.jobs);
    EXPECT_EQ(stillHot.operations, hotPressure.operations);
    EXPECT_EQ(stillHot.bytes, hotPressure.bytes);
    EXPECT_EQ(h.worker->mailboxPressure(7, 10).jobs, 1);
    EXPECT_EQ(h.worker->stats().activeRoutes, 3);
    paused.release();
    ASSERT_TRUE(h.until(
        [&]
        { return (*replies)[0] && (*replies)[1] && (*replies)[2]; }
    ));
    for (const auto& response : *replies)
        EXPECT_EQ(response->status(), arena::rpc::OK);
    for (const auto* image : {&hot, &other, &nextLifetime})
    {
        const auto empty = h.worker->mailboxPressure(
            image->room_id(),
            image->incarnation()
        );
        EXPECT_EQ(empty.jobs, 0);
        EXPECT_EQ(empty.operations, 0);
        EXPECT_EQ(empty.bytes, 0);
    }
}

TEST(
    RoomWorker,
    CancelledMailboxPressureStaysUntilPhysicalCpuCompletion
)
{
    Harness h;
    const auto image = h.create();
    ASSERT_EQ(
        h.call("room.activate", h.activation(image)).status(),
        arena::rpc::OK
    );
    auto replies = std::make_shared<
        std::array<std::optional<arena::rpc::Response>, 2>>();
    const auto first = h.execution(image);
    const auto queued = h.execution(image, 1, {input(1)});
    const auto hotOperations = static_cast<std::size_t>(
        first.operations_size() + queued.operations_size()
    );
    MailboxCpuPause paused(7);
    auto submit = [&](const auto& request, std::size_t index)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [replies, index](auto response)
            { (*replies)[index] = std::move(response); }
        );
    };
    auto a = submit(first, 0);
    ASSERT_TRUE(a);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }));
    auto b = submit(queued, 1);
    ASSERT_TRUE(b);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 2 &&
                   stats.pendingOperations == hotOperations &&
                   stats.computing == 1;
        }
    ));
    const auto beforeCancel = h.worker->mailboxPressure(7, 9);
    RecordProperty(
        "global_hot_jobs",
        static_cast<int>(h.worker->stats().activeJobs)
    );
    RecordProperty(
        "reported_hot_jobs",
        static_cast<int>(beforeCancel.jobs)
    );
    EXPECT_EQ(beforeCancel.jobs, 2);
    EXPECT_EQ(beforeCancel.operations, 3);
    EXPECT_GT(beforeCancel.bytes, 0);
    a->cancel();
    b->cancel();
    ASSERT_TRUE(h.until([&] { return (*replies)[0] && (*replies)[1]; }
    ));
    EXPECT_EQ((*replies)[0]->status(), arena::rpc::CANCELLED);
    EXPECT_EQ((*replies)[1]->status(), arena::rpc::CANCELLED);
    auto retained = h.worker->mailboxPressure(7, 9);
    EXPECT_EQ(retained.jobs, beforeCancel.jobs);
    EXPECT_EQ(retained.operations, beforeCancel.operations);
    EXPECT_EQ(retained.bytes, beforeCancel.bytes);
    // A new epoch does not erase the old CPU and queued physical
    // loans.
    ASSERT_EQ(
        h.call("room.activate", h.activation(image, 2, 2)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).jobs, 2);
    h.worker->stop();
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 1 &&
                   stats.pendingOperations == 1 &&
                   stats.computing == 1;
        }
    ));
    retained = h.worker->mailboxPressure(7, 9);
    RecordProperty(
        "global_jobs_after_stop",
        static_cast<int>(h.worker->stats().activeJobs)
    );
    RecordProperty(
        "reported_jobs_after_stop",
        static_cast<int>(retained.jobs)
    );
    EXPECT_EQ(retained.jobs, 1);
    EXPECT_EQ(retained.operations, 1);
    EXPECT_GT(retained.bytes, 0);
    EXPECT_LT(retained.bytes, beforeCancel.bytes);
    EXPECT_FALSE(h.worker->stats().stopped);
    EXPECT_EQ(h.worker->mailboxPressure(7, 10).jobs, 0);
    paused.release();
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    const auto finished = h.worker->mailboxPressure(7, 9);
    EXPECT_EQ(finished.jobs, 0);
    EXPECT_EQ(finished.operations, 0);
    EXPECT_EQ(finished.bytes, 0);
    EXPECT_EQ(h.worker->mailboxPressure(999, 9).jobs, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
}

TEST(
    RoomWorker,
    NoBackoffOverloadStormRetainsCreditsWhileAnotherRoomAdvances
)
{
    Harness h;
    h.close();
    h.start(8, 16, true, [](auto& c) { c.maxRoomJobs = 2; });
    const auto hot = h.create(7), other = h.create(8);
    for (const auto* image : {&hot, &other})
        ASSERT_EQ(
            h.call("room.activate", h.activation(*image)).status(),
            arena::rpc::OK
        );
    struct Replies
    {
        std::array<std::optional<arena::rpc::Response>, 2> hot;
        std::array<unsigned, 2> hotCalls{};
        std::optional<arena::rpc::Response> other;
        unsigned otherCalls{0};
        std::array<std::optional<arena::rpc::Response>, 128> retries;
        std::array<unsigned, 128> retryCalls{};
    };
    auto replies = std::make_shared<Replies>();
    const auto first = h.execution(hot);
    const auto queued = h.execution(hot, 1, {input(1)});
    MailboxCpuPause paused(7);
    auto submitHot = [&](const auto& request, std::size_t index)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [replies, index](auto response)
            {
                ++replies->hotCalls[index];
                replies->hot[index] = std::move(response);
            }
        );
    };
    auto a = submitHot(first, 0);
    ASSERT_TRUE(a);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }));
    auto b = submitHot(queued, 1);
    ASSERT_TRUE(b);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 2 && stats.computing == 1 &&
                   stats.pendingOperations == 3;
        }
    ));
    const auto pressure = h.worker->mailboxPressure(7, 9);
    ASSERT_EQ(pressure.jobs, 2);
    ASSERT_EQ(pressure.operations, 3);
    ASSERT_GT(pressure.bytes, 0);
    const auto dropped = h.worker->stats().dropped;
    // All retry attempts have exactly the same immutable Execute.
    // Only an explicit remote OVERLOADED permits the next attempt;
    // an unknown outcome, cancellation, or local rejection fails.
    const auto request = h.request(
        "room.execute",
        unwrap(wire::serializeMessage(first))
    );
    const auto started = std::chrono::steady_clock::now();
    const auto deadline = started + 3s;
    std::optional<arena::internal_rpc::Call> otherCall;
    for (std::size_t i = 0; i < replies->retries.size(); ++i)
    {
        auto retry = h.client->call(
            request,
            {},
            [replies, i](auto response)
            {
                ++replies->retryCalls[i];
                replies->retries[i] = std::move(response);
            }
        );
        ASSERT_TRUE(retry);
        // Pump transport immediately. There is no retry timer, sleep,
        // recursive callback, or unbounded producer/result queue.
        while (!replies->retries[i] &&
               std::chrono::steady_clock::now() < deadline)
        {
            h.io.restart();
            h.io.run_for(1ms);
        }
        ASSERT_TRUE(replies->retries[i]);
        ASSERT_EQ(
            replies->retries[i]->status(),
            arena::rpc::OVERLOADED
        );
        EXPECT_EQ(replies->retryCalls[i], 1U);
        const auto retained = h.worker->mailboxPressure(7, 9);
        EXPECT_EQ(retained.jobs, pressure.jobs);
        EXPECT_EQ(retained.operations, pressure.operations);
        EXPECT_EQ(retained.bytes, pressure.bytes);
        EXPECT_EQ(h.worker->stats().dropped, dropped + i + 1);
        EXPECT_FALSE(replies->hot[0]);
        EXPECT_FALSE(replies->hot[1]);
        if (i == 15)
        {
            auto call = h.client->call(
                h.request(
                    "room.execute",
                    unwrap(wire::serializeMessage(h.execution(other)))
                ),
                {},
                [replies](auto response)
                {
                    ++replies->otherCalls;
                    replies->other = std::move(response);
                }
            );
            ASSERT_TRUE(call);
            otherCall.emplace(std::move(*call));
        }
    }
    // The other room must finish during the retry sequence, before
    // any post-storm pumping or release of the hot CPU.
    ASSERT_TRUE(replies->other);
    EXPECT_EQ(replies->other->status(), arena::rpc::OK);
    EXPECT_EQ(replies->otherCalls, 1U);
    EXPECT_EQ(h.worker->stats().computing, 1);
    EXPECT_EQ(h.worker->stats().activeJobs, 2);
    EXPECT_EQ(h.worker->stats().maxRoundOperations, 1);
    RecordProperty("no_backoff_remote_rejections", 128);
    RecordProperty(
        "no_backoff_elapsed_ns",
        std::to_string(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now() - started
            )
                .count()
        )
    );
    paused.release();
    ASSERT_TRUE(
        h.until([&] { return replies->hot[0] && replies->hot[1]; })
    );
    for (std::size_t i = 0; i < replies->hot.size(); ++i)
    {
        EXPECT_EQ(replies->hot[i]->status(), arena::rpc::OK);
        EXPECT_EQ(replies->hotCalls[i], 1U);
    }
    for (const auto calls : replies->retryCalls)
        EXPECT_EQ(calls, 1U);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).jobs, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).operations, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).bytes, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
    EXPECT_EQ(h.worker->stats().computing, 0);
    EXPECT_EQ(h.worker->stats().maxRoundOperations, 2);
    EXPECT_EQ(h.worker->stats().dropped, dropped + 128);
    h.worker->stop();
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_EQ(replies->otherCalls, 1U);
    for (const auto calls : replies->hotCalls)
        EXPECT_EQ(calls, 1U);
    for (const auto calls : replies->retryCalls)
        EXPECT_EQ(calls, 1U);
}

TEST(
    RoomWorker, RetireWithPausedCpuAndQueuedExecuteFencesOnlyThatRoom
)
{
    Harness h;
    const auto hot = h.create(7), other = h.create(8);
    for (const auto* image : {&hot, &other})
        ASSERT_EQ(
            h.call("room.activate", h.activation(*image)).status(),
            arena::rpc::OK
        );
    struct Replies
    {
        std::array<std::optional<arena::rpc::Response>, 2> values;
        std::array<unsigned, 2> calls{};
    };
    auto replies = std::make_shared<Replies>();
    MailboxCpuPause paused(7);
    auto submit = [&](const auto& request, std::size_t index)
    {
        return h.client->call(
            h.request(
                "room.execute",
                unwrap(wire::serializeMessage(request))
            ),
            {},
            [replies, index](auto response)
            {
                ++replies->calls[index];
                replies->values[index] = std::move(response);
            }
        );
    };
    auto first = submit(h.execution(hot), 0);
    ASSERT_TRUE(first);
    ASSERT_TRUE(h.until([] { return pauseEntered.load(); }));
    auto queued = submit(h.execution(hot, 1, {input(1)}), 1);
    ASSERT_TRUE(queued);
    ASSERT_TRUE(h.until(
        [&]
        {
            const auto stats = h.worker->stats();
            return stats.activeJobs == 2 && stats.computing == 1 &&
                   stats.pendingOperations == 3;
        }
    ));
    const auto pressure = h.worker->mailboxPressure(7, 9);
    ASSERT_EQ(pressure.jobs, 2);
    ASSERT_EQ(pressure.operations, 3);
    ASSERT_GT(pressure.bytes, 0);
    const auto journalBytes = h.worker->stats().journalFileBytes;
    pb::HintRequest retire;
    retire.set_version(1);
    retire.set_worker_id(h.worker->stats().workerId);
    retire.set_owner_epoch(1);
    retire.set_directory_revision(2);
    retire.set_room_id(7);
    retire.set_incarnation(9);
    // This retires a single cache route, not the worker. The real
    // control WAL ACK must fence both the old CPU and its FIFO tail.
    ASSERT_EQ(h.call("room.retire", retire).status(), arena::rpc::OK);
    EXPECT_GT(h.worker->stats().journalFileBytes, journalBytes);
    EXPECT_EQ(h.worker->stats().activeRoutes, 1);
    EXPECT_FALSE(h.worker->stats().stopping);
    const auto retained = h.worker->mailboxPressure(7, 9);
    EXPECT_EQ(retained.jobs, pressure.jobs);
    EXPECT_EQ(retained.operations, pressure.operations);
    EXPECT_EQ(retained.bytes, pressure.bytes);
    EXPECT_EQ(h.worker->stats().computing, 1);
    EXPECT_FALSE(replies->values[0]);
    EXPECT_FALSE(replies->values[1]);
    ASSERT_EQ(
        h.call("room.execute", h.execution(other)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(h.worker->mailboxPressure(8, 9).jobs, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).jobs, 2);
    paused.release();
    ASSERT_TRUE(h.until(
        [&] { return replies->values[0] && replies->values[1]; }
    ));
    for (std::size_t i = 0; i < replies->values.size(); ++i)
    {
        EXPECT_EQ(replies->values[i]->status(), arena::rpc::CONFLICT);
        EXPECT_EQ(replies->calls[i], 1U);
    }
    // The queued two-operation cutoff never reaches RoomRuntime.
    EXPECT_EQ(h.worker->stats().maxRoundOperations, 1);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).jobs, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).operations, 0);
    EXPECT_EQ(h.worker->mailboxPressure(7, 9).bytes, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
    EXPECT_EQ(h.worker->stats().computing, 0);
    EXPECT_EQ(
        h.call("room.execute", h.execution(hot)).status(),
        arena::rpc::CONFLICT
    );
    EXPECT_EQ(
        h.call("room.activate", h.activation(hot, 1, 3)).status(),
        arena::rpc::CONFLICT
    );
    const auto replacement = h.create(7, 10);
    ASSERT_EQ(
        h.call("room.activate", h.activation(replacement, 1, 3))
            .status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call("room.execute", h.execution(replacement)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(
        h.call("room.execute", h.execution(other)).status(),
        arena::rpc::OK
    );
    EXPECT_EQ(h.worker->stats().activeRoutes, 2);
    EXPECT_EQ(h.worker->stats().maxRoundOperations, 1);
    h.worker->stop();
    ASSERT_TRUE(h.until([&] { return h.worker->stats().stopped; }));
    EXPECT_TRUE(h.worker->stats().journalClosed);
    EXPECT_EQ(h.worker->stats().activeJobs, 0);
    EXPECT_EQ(h.worker->stats().pendingOperations, 0);
    EXPECT_EQ(h.worker->stats().pendingBytes, 0);
    for (const auto calls : replies->calls)
        EXPECT_EQ(calls, 1U);
}

#include <utility>

TEST(
    RoomWorker,
    InvalidDirectCapacityConfigurationLeavesNoWorkerResources
)
{
    std::string pattern = "/tmp/arena-worker-capacity-reject-XXXXXX";
    std::vector<char> text(pattern.begin(), pattern.end());
    text.push_back(0);
    const auto* created = ::mkdtemp(text.data());
    ASSERT_NE(created, nullptr);
    const std::filesystem::path directory = created;
    struct RemoveDirectory
    {
        std::filesystem::path directory;
        ~RemoveDirectory()
        {
            std::error_code error;
            std::filesystem::remove_all(directory, error);
        }
    } cleanup{directory};
    const auto threads = []
    {
        std::size_t count = 0;
        for (const auto& task :
             std::filesystem::directory_iterator("/proc/self/task"))
        {
            (void)task;
            ++count;
        }
        return count;
    };
    using Change = std::
        pair<std::size_t RoomWorker::Config::*, std::size_t>;
    const std::array invalid{
        Change{&RoomWorker::Config::maxInflight, 0},
        Change{&RoomWorker::Config::maxInflight, 257},
        Change{&RoomWorker::Config::computeThreads, 1},
        Change{&RoomWorker::Config::computeThreads, 33},
        Change{&RoomWorker::Config::maxPendingBytes, 0},
        Change{
            &RoomWorker::Config::maxPendingBytes,
            16 * 1024 * 1024 + 1},
        Change{&RoomWorker::Config::maxPendingOperations, 0},
        Change{&RoomWorker::Config::maxPendingOperations, 65537},
        Change{&RoomWorker::Config::maxRoomJobs, 0},
        Change{&RoomWorker::Config::maxRoomJobs, 257},
        Change{&RoomWorker::Config::maxRoomPendingBytes, 0},
        Change{
            &RoomWorker::Config::maxRoomPendingBytes,
            16 * 1024 * 1024 + 1},
        Change{&RoomWorker::Config::maxRoomPendingOperations, 0},
        Change{&RoomWorker::Config::maxRoomPendingOperations, 65537}};
    for (std::size_t i = 0; i != invalid.size(); ++i)
    {
        SCOPED_TRACE(i);
        const auto fdsBefore = descriptors(),
                   threadsBefore = threads();
        {
            boost::asio::io_context io;
            RoomWorker::Config config;
            config.nodeId = "bound-worker";
            config.token = std::string(48, 'R');
            config.directory = directory;
            config.*invalid[i].first = invalid[i].second;
            EXPECT_THROW(
                RoomWorker(io.get_executor(), config),
                std::invalid_argument
            );
        }
        EXPECT_EQ(descriptors(), fdsBefore);
        EXPECT_EQ(threads(), threadsBefore);
        EXPECT_TRUE(std::filesystem::is_empty(directory));
    }
    // These are post-unwind leak checks; source qualification
    // establishes that direct capacity validation occurs before State
    // resources exist.
}

TEST(
    RoomWorker,
    SequentialRpcReuseRequiresExplicitWorkerOptInAndDrainsIdleOwners
)
{
    EXPECT_FALSE(RoomWorker::Config{}.allowRpcConnectionReuse);
    for (const bool enabled : {false, true})
    {
        Harness h;
        h.close();
        h.start(
            8,
            16,
            true,
            [enabled](auto& config)
            { config.allowRpcConnectionReuse = enabled; }
        );
        h.client->stop();
        ASSERT_TRUE(h.until([&] { return h.client->stats().stopped; })
        );
        h.client = std::make_unique<Client>(
            h.io.get_executor(),
            boost::asio::ip::tcp::endpoint{
                boost::asio::ip::address_v4::loopback(),
                h.worker->port()},
            8,
            nullptr,
            Client::Config{1, 100ms}
        );
        for (unsigned index = 0; index != 2; ++index)
        {
            const auto response = h.call(
                "health.ready",
                std::string{}
            );
            ASSERT_EQ(response.status(), arena::rpc::OK);
            EXPECT_EQ(response.keep_alive(), enabled);
            arena::room::HealthReply health;
            ASSERT_TRUE(health.ParseFromString(response.payload()));
            EXPECT_EQ(health.worker_id(), h.worker->stats().workerId);
            ASSERT_TRUE(h.until(
                [&] { return h.client->stats().physicalCalls == 0; }
            ));
        }
        const auto used = h.client->stats();
        EXPECT_EQ(used.opened, enabled ? 1u : 2u);
        EXPECT_EQ(used.reused, enabled ? 1u : 0u);
        EXPECT_EQ(used.idleConnections, enabled ? 1u : 0u);
        h.client->stop();
        ASSERT_TRUE(h.until([&] { return h.client->stats().stopped; })
        );
        EXPECT_EQ(h.client->stats().physicalCalls, 0u);
        EXPECT_EQ(h.client->stats().physicalConnections, 0u);
        EXPECT_EQ(h.client->stats().pendingIdleHandlers, 0u);
        h.close();
    }
}
