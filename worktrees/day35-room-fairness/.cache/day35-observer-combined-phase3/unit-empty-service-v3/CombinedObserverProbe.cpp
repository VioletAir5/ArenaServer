/** Cache-only actual empty-Service combined allocation UNIT.
 * C baseline 5a1708fc2e0fabf5c17978d9936fde1c440a97df.
 * Root alone compiles/runs after fresh MD/link/DSO/ABI qualification.
 * No business success, begun/ACK, 2 MiB or SLO acceptance.
 */
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <optional>
#include <stdexcept>

#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observer-allocation-probe-v2/allocation_probe.h"
// Actual definitions, access-only -fno-access-control. No replicas.
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/app/NormalAckOperationsServer.cpp"
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/src/LobbyService.cpp"
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/shared/src/rpc/Server.cpp"

namespace day35_combined
{
using namespace std::chrono_literals;
using Service = ::service::lobby::LobbyService;
using Authority = ::service::lobby::LobbyAuthority;
using Ops = ::service::lobby::app::NormalAckOperationsServer;
using OpsConfig = ::service::lobby::app::NormalAckOperationsConfig;
using Functor = Service::State::HotIngressCompletion;
using Tcp = boost::asio::ip::tcp;
namespace rpc = arena::rpc;
constexpr std::size_t copies = 1539, maxFrame = 17404;
struct Api
{
    decltype(&arena_probe_reset) reset{};
    decltype(&arena_probe_enable) enable{};
    decltype(&arena_probe_tag) tag{};
    decltype(&arena_probe_snapshot) snapshot{};
    decltype(&arena_probe_containing) containing{};
    decltype(&arena_probe_id_live) live{};
} api;
struct Row
{
    const char* name{};
    ArenaProbeSnapshot value{};
};
struct Known
{
    const char* kind{};
    ArenaProbeAllocation value{};
    bool freed{};
};
// Fixed BSS instrumentation excluded explicitly, never hidden heap.
std::array<Authority::IngressCompletion, copies> callbacks;
std::array<Known, copies + 32> known{};
std::array<Row, 32> rows{};
std::array<char, maxFrame + 4> outgoing{}, incoming{}, payload{};
std::size_t knownCount{}, rowCount{}, outgoingBytes{};
unsigned failures{}, exceptionCount{};
std::atomic<bool> deleteWatch{false}, deleteObserved{false},
    deleteBlockLive{false};
std::atomic<std::uint64_t> deleteCredit{UINT64_MAX};
std::uintptr_t deleteBase{};
std::uint64_t deleteId{}, requestSequence{};
const std::atomic<std::uint64_t>* deleteCounter{};

void check(bool value) noexcept
{
    if (!value)
        ++failures;
}
void require(bool value)
{
    if (!value)
        throw std::runtime_error("combined unit condition failed");
}
void sample(const char* name) noexcept
{
    if (rowCount == rows.size())
    {
        ++failures;
        return;
    }
    rows[rowCount].name = name;
    api.snapshot(&rows[rowCount++].value);
}
std::size_t identify(const char* kind, const void* pointer)
{
    require(pointer && knownCount < known.size());
    ArenaProbeAllocation value{};
    require(api.containing(pointer, &value) && value.id);
    for (std::size_t i = 0; i < knownCount; ++i)
        if (known[i].value.id == value.id)
            return i;
    known[knownCount] = {kind, value, false};
    return knownCount++;
}
void release(void* pointer) noexcept
{
    if (deleteWatch.load(std::memory_order_acquire) &&
        reinterpret_cast<std::uintptr_t>(pointer) == deleteBase)
    {
        deleteCredit.store(deleteCounter->load());
        deleteBlockLive.store(api.live(deleteId));
        deleteObserved.store(true, std::memory_order_release);
        deleteWatch.store(false, std::memory_order_release);
    }
    std::free(pointer);
}
bool load() noexcept
{
#define LOAD(member, symbol)                                         \
    api.member = reinterpret_cast<decltype(api.member)>(             \
        ::dlsym(RTLD_DEFAULT, symbol)                                \
    )
    LOAD(reset, "arena_probe_reset");
    LOAD(enable, "arena_probe_enable");
    LOAD(tag, "arena_probe_tag");
    LOAD(snapshot, "arena_probe_snapshot");
    LOAD(containing, "arena_probe_containing");
    LOAD(live, "arena_probe_id_live");
#undef LOAD
    return api.reset && api.enable && api.tag && api.snapshot &&
           api.containing && api.live;
}
void put(
    char* bytes,
    std::size_t offset,
    std::uint64_t value,
    std::size_t width = 8
)
{
    for (std::size_t i = 0; i < width; ++i)
        bytes[offset + i] = static_cast<char>(
            (value >> ((width - i - 1) * 8)) & 255
        );
}
std::uint64_t number(const char* bytes, std::size_t width)
{
    std::uint64_t value = 0;
    for (std::size_t i = 0; i < width; ++i)
        value = (value << 8) | static_cast<unsigned char>(bytes[i]);
    return value;
}
void varint(std::uint64_t value)
{
    do
    {
        require(outgoingBytes < outgoing.size());
        outgoing[outgoingBytes++] = static_cast<char>(
            (value & 127) | (value >= 128 ? 128 : 0)
        );
        value >>= 7;
    } while (value);
}
void scalar(unsigned field, std::uint64_t value)
{
    varint(field * 8);
    varint(value);
}
void text(unsigned field, std::string_view value)
{
    varint(field * 8 + 2);
    varint(value.size());
    require(value.size() <= outgoing.size() - outgoingBytes);
    std::memcpy(
        outgoing.data() + outgoingBytes,
        value.data(),
        value.size()
    );
    outgoingBytes += value.size();
}
void appPayload(const OpsConfig& config, bool arm, bool hot)
{
    payload.fill(0);
    std::memcpy(payload.data(), hot ? "HOTOCTL1" : "NACKCTL1", 8);
    put(payload.data(), 8, 1, 2);
    put(payload.data(), 10, hot || arm ? 1 : 2, 1);
    std::memcpy(payload.data() + 16, config.binding.nonce.data(), 16);
    std::memcpy(
        payload.data() + 32,
        config.binding.sourcePin.data(),
        32
    );
    put(payload.data(), 64, config.binding.pid);
    put(payload.data(), 72, config.binding.birthTicks);
    put(payload.data(), 80, hot ? 6000000 : 1000, 4);
    put(payload.data(), 84, hot ? 100000 : 1200, 4);
    put(payload.data(), 88, hot ? 10000 : 50000000);
    if (arm)
        for (std::size_t i = 0; i < 1001; ++i)
        {
            put(payload.data(), 96 + i * 16, i + 1);
            put(payload.data(), 104 + i * 16, 1);
        }
}
void request(
    const OpsConfig& config,
    bool arm = false,
    bool hot = false,
    bool maximumMetadata = false,
    std::size_t exactBody = 0
)
{
    appPayload(config, arm, hot);
    std::size_t body = arm ? 16112 : 96;
    std::array<char, 256> credential{};
    credential.fill('Q');
    std::array<char, 128> idempotency{};
    idempotency.fill('i');
    std::array<char, 64> correlation{};
    correlation.fill('c');
    const auto varintBytes = [](std::size_t value)
    {
        std::size_t width = 1;
        while (value >= 128)
        {
            value >>= 7;
            ++width;
        }
        return width;
    };
    const auto
        now = std::chrono::duration_cast<std::chrono::milliseconds>(
                  std::chrono::system_clock::now().time_since_epoch()
        )
                  .count();
    require(now >= 0 && (!exactBody || exactBody <= maxFrame));
    const auto deadline = static_cast<std::uint64_t>(now) + 1000;
    for (unsigned attempt = 0; attempt < 2; ++attempt)
    {
        outgoingBytes = 4;
        scalar(1, requestSequence + 1);
        text(
            2,
            maximumMetadata ? std::string_view(
                                  correlation.data(),
                                  correlation.size()
                              )
                            : "combined-unit"
        );
        scalar(3, deadline);
        text(
            4,
            hot   ? "lobby.hot_offer.status"
            : arm ? "lobby.normal_ack.arm"
                  : "lobby.normal_ack.status"
        );
        if (maximumMetadata)
            text(5, {idempotency.data(), idempotency.size()});
        text(6, {payload.data(), body});
        text(7, {credential.data(), credential.size()});
        scalar(8, 1);
        text(9, "operations");
        if (maximumMetadata)
            for (unsigned i = 0; i < 6; ++i)
            {
                std::array<char, 32> path{};
                path.fill('a' + i);
                text(10, {path.data(), path.size()});
            }
        text(10, "operations");
        text(11, "lobby");
        if (!exactBody || outgoingBytes - 4 == exactBody)
            break;
        require(attempt == 0 && outgoingBytes - 4 < exactBody);
        // All metadata is fixed across both encodings. Solve for
        // payload bytes AND their varint length; naive padding can
        // itself grow the length prefix at 128/16384 boundaries.
        const auto fixedBytes = outgoingBytes - 4 - body -
                                varintBytes(body);
        bool found = false;
        for (std::size_t width = 1;
             width <= varintBytes(payload.size());
             ++width)
        {
            if (fixedBytes + width > exactBody)
                continue;
            const auto candidate = exactBody - fixedBytes - width;
            if (candidate >= body && candidate <= payload.size() &&
                varintBytes(candidate) == width)
            {
                body = candidate;
                found = true;
                break;
            }
        }
        require(found);
    }
    require(outgoingBytes - 4 <= maxFrame);
    require(!exactBody || outgoingBytes - 4 == exactBody);
    put(outgoing.data(), 0, outgoingBytes - 4, 4);
    ++requestSequence;
}
struct RawFd
{
    int value{-1};
    ~RawFd()
    {
        close();
    }
    void close() noexcept
    {
        if (value >= 0)
        {
            ::close(value);
            value = -1;
        }
    }
};
struct Harness
{
    boost::asio::io_context privateIo, serviceIo;
    std::array<std::optional<Tcp::acceptor>, 4> dependencies;
    std::shared_ptr<Service> service;
    std::unique_ptr<Ops> server;
    std::weak_ptr<::service::lobby::NormalAckControl> normalWeak;
    std::weak_ptr<::service::lobby::HotOfferControl> hotWeak;
    OpsConfig config;
    bool driveService{true}, shutdownDone{false};

    // Separate start keeps a fully constructed RAII owner alive even
    // if a later setup assertion/allocation fails.
    void start(const char* root, const char* sourcePin)
    {
        require(
            std::strlen(root) < config.reportDirectory.size() &&
            std::strlen(sourcePin) == 64
        );
        std::memcpy(
            config.reportDirectory.data(),
            root,
            std::strlen(root)
        );
        config.directoryLength = static_cast<std::uint16_t>(
            std::strlen(root)
        );
        for (std::size_t i = 0; i < 16; ++i)
            config.binding.nonce[i] = std::byte(i + 1);
        for (std::size_t i = 0; i < 32; ++i)
        {
            unsigned value = 0;
            for (unsigned half = 0; half < 2; ++half)
            {
                const char c = sourcePin[i * 2 + half];
                require(
                    (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')
                );
                value = value * 16 +
                        (c <= '9' ? c - '0' : c - 'a' + 10);
            }
            config.binding.sourcePin[i] = std::byte(value);
        }
        config.binding.pid = static_cast<std::uint64_t>(::getpid());
        config.binding.birthTicks = ::service::lobby::app::selfBirth(
        );
        for (auto& listener : dependencies)
            listener.emplace(
                serviceIo,
                Tcp::endpoint(
                    boost::asio::ip::address_v4::loopback(),
                    0
                )
            );
        Service::Config settings;
        settings
            .normalAckObservation = settings
                                        .hotOfferObservation = true;
        settings.maxJobs = 1024;
        settings.coordinatorDataBytes = 268435456;
        settings.authority.journal.directory = std::filesystem::path(
                                                   root
                                               ) /
                                               "lobby";
        settings.authority.bootId = "combined-empty-unit";
        settings.authority.wallNow = []
        {
            return std::chrono::duration_cast<std::chrono::seconds>(
                       std::chrono::system_clock::now()
                           .time_since_epoch()
            )
                .count();
        };
        settings.authority.rooms
            .externalTicks = settings.authority.rooms
                                 .externalSettlement = true;
        settings.authority.directoryLimits.maxCommands = 512;
        settings.authority.registry.maxPlayers = 2048;
        settings.authority.registry.maxRooms = 1024;
        settings.authority.registry.grace = 30000ms;
        settings.authority.rooms.maxRooms = 1024;
        settings.authority.rooms.battleDurationTicks = 100000;
        settings.authority.rooms.readyTimeoutTicks = 600;
        settings.archive.emplace();
        settings.auth.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies[0]->local_endpoint().port()};
        settings.auth.token = std::string(48, 'A');
        settings.storage.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            dependencies[1]->local_endpoint().port()};
        settings.storage.token = std::string(48, 'S');
        settings.rooms.token = std::string(48, 'R');
        settings.rooms.maxInflight = 64;
        settings.rooms.cache.maxIdleConnections = 1;
        settings.rooms.cache.idleTimeout = 100ms;
        for (unsigned i = 0; i < 2; ++i)
        {
            const std::string name = i ? "room-b" : "room-a";
            settings.rooms.nodes.push_back(
                {name,
                 {boost::asio::ip::address_v4::loopback(),
                  dependencies[i + 2]->local_endpoint().port()}}
            );
            ::service::lobby::RoomClient::WorkerProfile profile;
            profile.nodeId = name;
            profile.maxInflight = 64;
            settings.rooms.workerProfiles.push_back(profile);
        }
        require(
            settings.auth.maxInflight == 128 &&
            settings.storage.maxInflight == 128
        );
        service = std::make_shared<Service>(
            serviceIo.get_executor(),
            std::move(settings)
        );
        require(until(
            [&]
            {
                auto value = service->stats();
                return value.failed ||
                       (value.initialized && value.authority.ready);
            }
        ));
        require(
            !service->stats().failed &&
            service->stats().archiveEnabled
        );
        auto* state = service->m_state.get();
        require(state->normalAck && state->hotOffers);
        require(
            state->authority.snapshot()->core.registry.entries.empty()
        );
        require(state->authority.snapshot()->directory->size() == 0);
        identify("actual-Service-State", state);
        identify("actual-Normal-Control", state->normalAck.get());
        identify("actual-Hot-Control", state->hotOffers.get());
        normalWeak = state->normalAck;
        hotWeak = state->hotOffers;
        server = std::make_unique<Ops>(
            privateIo.get_executor(),
            config,
            service,
            std::string(256, 'Q')
        );
        identify("actual-Ops-Gate", server->m_gate.get());
        identify(
            "actual-Native-State",
            server->m_server->m_state.get()
        );
        const auto& actual = server->m_server->m_state->config;
        require(
            actual.maxPeers == 1 && actual.maxActive == 1 &&
            actual.maxFrame == maxFrame && actual.strictRequestWire
        );
        sample("actual-empty-Service-controls-private-started");
    }
    void pump()
    {
        privateIo.restart();
        privateIo.poll();
        if (driveService)
        {
            serviceIo.restart();
            serviceIo.poll();
        }
    }
    template <class Predicate>
    bool
    until(Predicate predicate, std::chrono::milliseconds budget = 4s)
    {
        const auto end = std::chrono::steady_clock::now() + budget;
        for (;;)
        {
            if (predicate())
                return true;
            if (std::chrono::steady_clock::now() >= end)
                return false;
            pump();
            std::this_thread::sleep_for(1ms);
        }
    }
    void connect(RawFd& fd)
    {
        fd.value = ::socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
        require(fd.value >= 0);
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        address.sin_port = htons(server->port());
        require(
            ::connect(
                fd.value,
                reinterpret_cast<sockaddr*>(&address),
                sizeof(address)
            ) == 0
        );
        require(::fcntl(fd.value, F_SETFL, O_NONBLOCK) == 0);
    }
    void send(RawFd& fd, std::size_t offset, std::size_t count)
    {
        std::size_t sent = 0;
        require(until(
            [&]
            {
                const auto amount = ::send(
                    fd.value,
                    outgoing.data() + offset + sent,
                    count - sent,
                    MSG_NOSIGNAL
                );
                if (amount > 0)
                    sent += static_cast<std::size_t>(amount);
                else if (amount < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
                    throw std::runtime_error("unit send failed");
                return sent == count;
            }
        ));
    }
    void exchange(
        bool arm,
        bool hot,
        rpc::Status expected,
        std::size_t payloadBytes
    )
    {
        request(config, arm, hot, arm);
        require(arena::internal_rpc::validRequestWire(
            {outgoing.data() + 4, outgoingBytes - 4}
        ));
        RawFd fd;
        connect(fd);
        send(fd, 0, outgoingBytes);
        std::size_t used = 0, wanted = 4;
        require(until(
            [&]
            {
                const auto count = ::recv(
                    fd.value,
                    incoming.data() + used,
                    wanted - used,
                    0
                );
                if (count > 0)
                    used += static_cast<std::size_t>(count);
                else if (!count)
                    throw std::runtime_error("short unit reply");
                else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
                    throw std::runtime_error("unit recv failed");
                if (used == 4 && wanted == 4)
                {
                    wanted += number(incoming.data(), 4);
                    require(wanted <= incoming.size());
                }
                return used == wanted;
            }
        ));
        // Generated client-side Response costs are included, never
        // subtracted as a supposed observer baseline.
        rpc::Response response;
        require(response.ParseFromArray(
            incoming.data() + 4,
            static_cast<int>(wanted - 4)
        ));
        require(
            response.request_id() == requestSequence &&
            response.status() == expected &&
            response.payload().size() == payloadBytes
        );
        if (expected == rpc::OK)
        {
            const auto* bytes = response.payload().data();
            require(!(number(bytes + 96, 4) & 2)
            ); // Actual empty observer never began.
            require(
                std::memcmp(
                    bytes + 16,
                    config.binding.nonce.data(),
                    16
                ) == 0 &&
                std::memcmp(
                    bytes + 32,
                    config.binding.sourcePin.data(),
                    32
                ) == 0 &&
                number(bytes + 64, 8) == config.binding.pid &&
                number(bytes + 72, 8) == config.binding.birthTicks
            );
        }
        if (expected == rpc::OK)
            require(
                std::string_view(response.payload()).substr(0, 8) ==
                (hot ? "HOTOSTA1" : "NACKCTL1")
            );
        fd.close();
        require(until(
            [&]
            {
                return !server->commandPending() &&
                       !server->stats().physicalPeers &&
                       !server->stats().physicalJobs;
            }
        ));
        require(
            !service->finalNormalAckReport() &&
            !service->finalHotOfferReport()
        );
    }
    void materialize()
    {
        auto control = service->m_state->hotOffers;
        api.tag(4);
        for (std::size_t i = 0; i < copies; ++i)
        {
            callbacks[i] = Functor{
                ::service::lobby::HotCaptureLease{control},
                {},
                {},
                {}};
            const auto* actual = callbacks[i].target<Functor>();
            require(actual && !actual->self && !actual->job);
            const auto index = identify(
                "actual-HotFunctor-materialization-only",
                actual
            );
            require(known[index].value.requested == sizeof(Functor));
        }
        require(control->physicalCaptures.load() == copies);
        sample("1539-actual-Hot-functor-backings-live-never-invoked");
        api.tag(1);
    }
    void releaseCallbacks() noexcept
    {
        if (!service || !callbacks[0])
            return;
        const auto* actual = callbacks[0].target<Functor>();
        ArenaProbeAllocation value{};
        if (!actual || !api.containing(actual, &value))
        {
            ++failures;
            return;
        }
        deleteBase = value.base;
        deleteId = value.id;
        deleteCounter = &service->m_state->hotOffers
                             ->physicalCaptures;
        for (std::size_t i = copies; i-- > 1;)
            callbacks[i] = {};
        deleteWatch.store(true, std::memory_order_release);
        callbacks[0] = {};
        check(
            deleteObserved.load() && deleteBlockLive.load() &&
            deleteCredit.load() == 0
        );
        check(
            service->m_state->hotOffers->physicalCaptures.load() == 0
        );
    }
    void negatives()
    {
        for (unsigned kind = 0; kind < 4; ++kind)
        {
            request(config);
            if (kind == 0)
            {
                varint(13 * 8);
                varint(0);
            }
            if (kind == 1)
                scalar(1, 99);
            if (kind == 2)
            {
                outgoingBytes = 4;
                varint(1 * 8 + 3);
            }
            if (kind == 3)
            {
                outgoingBytes = 4;
                varint(1 * 8);
                for (unsigned i = 0; i < 9; ++i)
                    outgoing[outgoingBytes++] = static_cast<char>(255
                    );
                outgoing[outgoingBytes++] = 2;
            }
            put(outgoing.data(), 0, outgoingBytes - 4, 4);
            require(!arena::internal_rpc::validRequestWire(
                {outgoing.data() + 4, outgoingBytes - 4}
            ));
            const auto accepted = server->stats().accepted,
                       rejected = server->stats().rejected;
            RawFd fd;
            connect(fd);
            send(fd, 0, outgoingBytes);
            require(until(
                [&]
                {
                    return server->stats().rejected > rejected &&
                           !server->stats().physicalPeers;
                }
            ));
            require(
                server->stats().accepted == accepted &&
                !server->commandPending() &&
                !server->stats().physicalJobs
            );
        }
        sample("four-invalid-flat-wire-rejections-no-job");
    }
    void pausedCancel(bool hot, bool finishServer)
    {
        driveService = false;
        request(config, false, hot);
        RawFd old;
        connect(old);
        send(old, 0, outgoingBytes);
        require(until([&] { return server->commandPending(); }));
        require(
            service->m_state->normalAck->pending.load() &&
            server->stats().physicalJobs == 1
        );
        auto* native = server->m_server->m_state.get();
        require(native->jobs.size() == 1);
        identify(
            hot ? "actual-held-Hot-status-NativeJob"
                : "actual-held-Normal-status-NativeJob",
            native->jobs.begin()->second.get()
        );
        const auto cancelled = server->stats().cancelled;
        old.close();
        require(until(
            [&]
            {
                return server->stats().cancelled > cancelled &&
                       !server->stats().physicalPeers;
            }
        ));
        require(
            server->commandPending() &&
            server->stats().physicalJobs == 1
        );
        if (!finishServer)
        {
            request(config, true, false, true, maxFrame);
            require(arena::internal_rpc::validRequestWire(
                {outgoing.data() + 4, maxFrame}
            ));
            RawFd next;
            connect(next);
            send(next, 0, 5);
            require(until(
                [&]
                {
                    return native->peers.size() == 1 &&
                           native->peers.begin()->second->input.size(
                           ) == maxFrame;
                }
            ));
            const auto& peer = native->peers.begin()->second;
            identify("actual-new-Peer-over-old-Job", peer.get());
            identify(
                "actual-new-Peer-17404-byte-input",
                peer->input.data()
            );
            require(
                server->stats().physicalPeers == 1 &&
                server->stats().physicalJobs == 1
            );
            require(
                service->m_state->hotOffers->physicalCaptures.load(
                ) == copies
            );
            sample("old-real-command-job-plus-new-peer-17404-raw-and-"
                   "1539-functors");
            const auto accepted = server->stats().accepted;
            send(next, 5, outgoingBytes - 5);
            require(
                until([&] { return !server->stats().physicalPeers; })
            );
            require(
                server->stats().accepted == accepted &&
                server->stats().physicalJobs == 1 &&
                server->commandPending()
            );
        }
        if (finishServer)
        {
            server->stop();
            require(
                !server->stats().stopped && server->commandPending()
            );
            sample(
                "Hot-owner-paused-after-real-cancel-and-server-stop"
            );
        }
        driveService = true;
        require(until(
            [&]
            {
                return !server->commandPending() &&
                       !server->stats().physicalJobs &&
                       (!finishServer || server->stats().stopped);
            }
        ));
        require(
            !service->m_state->normalAck->pending.load() &&
            !service->stats().stopping
        );
    }
    void shutdown() noexcept
    {
        if (shutdownDone)
            return;
        driveService = true;
        try
        {
            releaseCallbacks();
            if (server)
            {
                server->stop();
                check(until(
                    [&] {
                        return server->stats().stopped &&
                               !server->commandPending();
                    }
                ));
            }
            if (service)
            {
                service->stop();
                check(until([&] { return service->stats().stopped; })
                );
                const auto value = service->stats();
                check(
                    value.authority.journal.closed &&
                    !value.authority.journal.pending &&
                    value.archive.closed && !value.archive.pending &&
                    value.archiver.stopped
                );
            }
            sample("real-private-Service-AH-Journal-Archive-"
                   "physically-drained");
            server.reset();
            service.reset();
            for (auto& listener : dependencies)
                listener.reset();
            pump();
            check(until(
                [&]
                { return normalWeak.expired() && hotWeak.expired(); }
            ));
            for (std::size_t i = 0; i < knownCount; ++i)
                if (std::strcmp(
                        known[i].kind,
                        "actual-Normal-Control"
                    ) == 0 ||
                    std::strcmp(
                        known[i].kind,
                        "actual-Hot-Control"
                    ) == 0)
                    check(api.live(known[i].value.id));
            sample("controls-last-weak-blocks-before-release");
            normalWeak.reset();
            hotWeak.reset();
        }
        catch (...)
        {
            ++failures;
            ++exceptionCount;
        }
        shutdownDone = true;
    }
    ~Harness()
    {
        shutdown();
    }
};
void output()
{
    Dl_info tracer{}, protobuf{};
    const auto symbol = ::dlsym(
        RTLD_DEFAULT,
        "_ZN6google8protobuf23ShutdownProtobufLibraryEv"
    );
    check(
        ::dladdr(reinterpret_cast<void*>(api.reset), &tracer) &&
        tracer.dli_fname
    );
    check(
        symbol && ::dladdr(symbol, &protobuf) && protobuf.dli_fname
    );
    std::printf(
        "{\"scope\":\"one-generation actual empty-Service combined "
        "UNIT\",\"source_commit\":"
        "\"5a1708fc2e0fabf5c17978d9936fde1c440a97df\",\"failures\":%"
        "u,\"exceptions\":%u,\"combined_2MiB_verdict\":null,\"SLO_"
        "verdict\":null,\"actual_C1539_multiplicity_proved\":false,"
        "\"tracer_dso\":\"%s\",\"protobuf_dso\":\"%s\"}\n",
        failures,
        exceptionCount,
        tracer.dli_fname ? tracer.dli_fname : "MISSING",
        protobuf.dli_fname ? protobuf.dli_fname : "MISSING"
    );
    std::printf(
        "{\"geometry\":\"current-5a-actual-compiled-layout\","
        "\"AtomicJournalConfig\":%zu,\"twoOwnedKeyArray\":%zu,"
        "\"LobbyServiceConfig\":%zu,\"LobbyServiceState\":%zu,"
        "\"HotIngressCompletion\":%zu}\n",
        sizeof(arena::persistence::AtomicJournal::Config),
        sizeof(std::array<std::string, 2>),
        sizeof(Service::Config),
        sizeof(Service::State),
        sizeof(Functor)
    );
    std::printf(
        "{\"delete_witness\":\"last-actual-HotFunctor-after-"
        "destructor-before-free\",\"observed\":%s,\"block_live\":%s,"
        "\"capture_credit\":%llu,\"primary_BSS_storage_bytes\":%zu}"
        "\n",
        deleteObserved.load() ? "true" : "false",
        deleteBlockLive.load() ? "true" : "false",
        static_cast<unsigned long long>(deleteCredit.load()),
        sizeof(callbacks) + sizeof(known) + sizeof(rows) +
            sizeof(outgoing) + sizeof(incoming) + sizeof(payload)
    );
    for (std::size_t i = 0; i < rowCount; ++i)
    {
        const auto& value = rows[i].value;
        std::printf(
            "{\"phase\":\"%s\",\"flags\":%llu,\"requested_live\":%"
            "llu,\"usable_live\":%llu,\"requested_peak\":%llu,"
            "\"usable_peak\":%llu,\"realloc_requested_overlap\":%llu,"
            "\"realloc_usable_overlap\":%llu,\"live_allocations\":%"
            "llu,\"unclassified_allocation_cost\":\"included in "
            "totals; never assumed zero\"}\n",
            rows[i].name,
            static_cast<unsigned long long>(value.flags),
            static_cast<unsigned long long>(value.total.requested_live
            ),
            static_cast<unsigned long long>(value.total.usable_live),
            static_cast<unsigned long long>(value.total.requested_peak
            ),
            static_cast<unsigned long long>(value.total.usable_peak),
            static_cast<unsigned long long>(
                value.total.realloc_requested_overlap
            ),
            static_cast<unsigned long long>(
                value.total.realloc_usable_overlap
            ),
            static_cast<unsigned long long>(value.total.count_live)
        );
    }
    for (std::size_t i = 0; i < knownCount; ++i)
        std::printf(
            "{\"known\":\"%s\",\"id\":%llu,\"requested\":%llu,"
            "\"usable\":%llu,\"freed_after_full_tail\":%s}\n",
            known[i].kind,
            static_cast<unsigned long long>(known[i].value.id),
            static_cast<unsigned long long>(known[i].value.requested),
            static_cast<unsigned long long>(known[i].value.usable),
            known[i].freed ? "true" : "false"
        );
}
} // namespace day35_combined
void operator delete(void* pointer) noexcept
{
    day35_combined::release(pointer);
}
void operator delete(void* pointer, std::size_t) noexcept
{
    day35_combined::release(pointer);
}
int main(int argc, char** argv)
{
    using namespace day35_combined;
    if (argc != 3 || !load())
        return 2;
    ArenaProbeSnapshot initial{};
    api.snapshot(&initial);
    if (initial.version != 1 || initial.enabled || initial.flags ||
        initial.registry_capacity != ARENA_PROBE_RECORDS ||
        !api.reset())
        return 2;
    api.tag(1);
    api.enable(1);
    try
    {
        {
            Harness harness;
            harness.start(argv[1], argv[2]);
            harness.materialize();
            harness.exchange(false, false, rpc::OK, 208);
            harness.exchange(false, true, rpc::OK, 640);
            harness.exchange(true, false, rpc::INVALID_ARGUMENT, 0);
            sample("real-Normal-Hot-status-and-complete-but-"
                   "nonexistent-ARM-rejected");
            harness.negatives();
            harness.pausedCancel(false, false);
            harness.pausedCancel(true, true);
            harness.shutdown();
        } // Context/reactor caches and final handlers die here.
        sample("contexts-destroyed-final-known-and-UNKNOWN-tail");
        for (std::size_t i = 0; i < knownCount; ++i)
        {
            known[i].freed = !api.live(known[i].value.id);
            check(known[i].freed);
        }
    }
    catch (...)
    {
        ++failures;
        ++exceptionCount;
        sample("failed-preserved-no-acceptance");
    }
    api.enable(0);
    for (std::size_t i = 0; i < rowCount; ++i)
        check(!rows[i].value.flags);
    output();
    return failures ? 1 : 0;
}
