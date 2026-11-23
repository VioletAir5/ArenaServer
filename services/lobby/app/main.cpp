/** @file
 * @brief Starts the independent durable Lobby process and its
 * role-bound RPC.
 */
#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>
#include <boost/asio/signal_set.hpp>
#include <boost/asio/steady_timer.hpp>
#include <google/protobuf/struct.pb.h>
#include <google/protobuf/util/json_util.h>

#include "../src/RoomCapacityPlan.h"
#include "runtime/TimerCancellation.h"
#include "HotOfferOperations.h"
#include "NormalAckOperationsServer.h"
#include "RoomInputMultiplexListener.h"
#include "lobby/ActivityAdmin.h"
#include "lobby/LobbyRpcHandlers.h"
#include "lobby/LobbyService.h"
#include "lobby/RoomInputMuxLimits.h"
#include "logging/ProcessStructuredLog.h"
#include "metrics/ProcessMetrics.h"
#include "room/RoomWire.h"
#include "rpc/Server.h"
#include "runtime/RuntimeControl.h"
#include "security/SecureErase.h"
#include "tracing/Tracer.h"

namespace
{
using namespace std::chrono_literals;
using Service = service::lobby::LobbyService;
using Server = arena::internal_rpc::Server;

/** @brief Writes a fixed histogram as nanoseconds and per-bucket
 * counts. */
void writeDuration(
    std::ostream& output,
    const arena::persistence::DurationStats& timing
)
{
    output << "{\"count\":" << timing.count
           << ",\"max_ns\":" << timing.maxNanos << ",\"buckets\":[";
    const char* separator = "";
    for (const auto count : timing.buckets)
    {
        output << separator << count;
        separator = ",";
    }
    output << "]}";
}

/** @brief Reports bounded build, WAL and business callback
 * observations after the service drains. It does not modify the
 * NORMAL ACK artifact.
 */
void writeFormationTiming(
    std::ostream& output, const Service::Stats& stats
)
{
    output << "{\"service\":\"lobby\",\"event\":\"formation_timing\","
              "\"inclusive_upper_ms\":[";
    const char* separator = "";
    for (const auto bound :
         arena::persistence::DurationStats::upperMillis)
    {
        output << separator << bound;
        separator = ",";
    }
    output << "],\"data_bytes\":" << stats.roomDataBytes
           << ",\"data_bytes_peak\":" << stats.roomDataBytesPeak
           << ",\"data_byte_rejected\":" << stats.roomDataByteRejected
           << ",\"ready_dispatch_advances\":"
           << stats.readyDispatchAdvances
           << ",\"first_roster_dispatch_advances\":"
           << stats.firstRosterDispatchAdvances
           << ",\"room_queries_on_publication\":"
           << stats.roomQueriesOnPublication
           << ",\"match_statuses_on_publication\":"
           << stats.matchStatusesOnPublication
           << ",\"room_inputs_on_publication\":"
           << stats.roomInputsOnPublication;
    const auto field =
        [&](std::string_view name,
            const arena::persistence::DurationStats& timing)
    {
        output << ",\"" << name << "\":";
        writeDuration(output, timing);
    };
    field("ready_wait_completed", stats.readyWaitCompleted);
    field("ready_wait_abandoned", stats.readyWaitAbandoned);
    const auto& authority = stats.authority.timing;
    output << ",\"heartbeat_lease_batches\":"
           << authority.heartbeatLeaseBatches
           << ",\"heartbeat_fallback_batches\":"
           << authority.heartbeatFallbackBatches;
    using Authority = service::lobby::LobbyAuthority;
    static constexpr std::array<
        std::string_view,
        static_cast<std::size_t>(Authority::TimingJob::Count)>
        jobNames{"ready", "match_status", "match_join"};
    output << ",\"authority_jobs\":{";
    separator = "";
    for (std::size_t index = 0; index < jobNames.size(); ++index)
    {
        const auto& job = authority.jobs[index];
        output << separator << "\"" << jobNames[index]
               << "\":{\"cancelled_or_expired\":"
               << job.cancelledOrExpired;
        field("queued_to_selected", job.queuedToSelected);
        output << "}";
        separator = ",";
    }
    static constexpr std::array<
        std::string_view,
        static_cast<std::size_t>(Authority::TimingBatch::Count)>
        batchNames{
            "room_ingress",
            "room_builder",
            "match_status",
            "generic",
            "maintenance",
            "match_control"};
    output << "},\"authority_batches\":{";
    separator = "";
    for (std::size_t index = 0; index < batchNames.size(); ++index)
    {
        const auto& batch = authority.batches[index];
        output << separator << "\"" << batchNames[index]
               << "\":{\"with_applies\":" << batch.withApplies
               << ",\"with_cutoffs\":" << batch.withCutoffs
               << ",\"with_maintenance\":" << batch.withMaintenance
               << ",\"committed_jobs\":" << batch.committedJobs
               << ",\"mixed_match_control\":"
               << batch.mixedMatchControl << ",\"build\":";
        writeDuration(output, batch.build);
        field("journal_round_trip", batch.journalRoundTrip);
        field("publication", batch.publication);
        field("callbacks", batch.callbacks);
        output << "}";
        separator = ",";
    }
    const auto& journal = stats.authority.journal.timing;
    output << "},\"journal\":{\"committed\":"
           << stats.authority.journal.committed << ",\"compactions\":"
           << stats.authority.journal.compactions;
    field("worker_queue", journal.workerQueue);
    field("writer_preparation", journal.writerPreparation);
    field("append_write", journal.appendWrite);
    field("append_sync", journal.appendSync);
    field("checkpoint", journal.checkpoint);
    field("owner_delivery", journal.ownerDelivery);
    output << "}}" << std::endl;
}

/** @brief Parses bounded unsigned startup settings before opening
 * listeners. */
unsigned
setting(const char* name, unsigned fallback, unsigned maximum)
{
    const auto* configured = std::getenv(name);
    if (!configured)
        return fallback;
    std::string_view text(configured);
    unsigned value = 0;
    const auto result = std::from_chars(
        text.data(),
        text.data() + text.size(),
        value
    );
    if (text.empty() || result.ec != std::errc{} ||
        result.ptr != text.data() + text.size() || value > maximum)
        throw std::invalid_argument("invalid Lobby numeric setting");
    return value;
}

/** @brief Validates startup bounds without echoing configured values.
 */
unsigned startupSetting(
    const char* name,
    unsigned fallback,
    unsigned maximum,
    unsigned minimum = 1
)
{
    try
    {
        const auto value = setting(name, fallback, maximum);
        if (value < minimum)
            throw std::invalid_argument("numeric range");
        return value;
    }
    catch (const std::invalid_argument&)
    {
        std::cerr << "Invalid " << name << '\n';
        throw std::invalid_argument(std::string("invalid ") + name);
    }
}

/** @brief Requires explicit credentials and state paths without
 * generated fallbacks. */
std::string required(const char* name, bool secret = false)
{
    const auto* configured = std::getenv(name);
    if (!configured)
        throw std::invalid_argument("missing Lobby setting");
    std::string value(configured);
    if (value.empty() || value.size() > (secret ? 256u : 4096u) ||
        (secret && value.size() < 32))
        throw std::invalid_argument("invalid Lobby setting");
    return value;
}

/** @brief Parses exact bounded Room routes before admitting any
 * business work. */
std::vector<service::lobby::RoomClient::Node> roomNodes()
{
    const auto text = required("ARENA_ROOM_NODES");
    google::protobuf::ListValue values;
    if (text.size() > 4096 ||
        !google::protobuf::util::JsonStringToMessage(text, &values)
             .ok() ||
        values.values_size() < 1 || values.values_size() > 16)
        throw std::invalid_argument("invalid Room node list");
    std::vector<service::lobby::RoomClient::Node> result;
    std::set<std::string> names;
    std::set<unsigned> ports;
    for (const auto& value : values.values())
    {
        if (value.kind_case() !=
            google::protobuf::Value::kStructValue)
            throw std::invalid_argument("invalid Room node");
        const auto& fields = value.struct_value().fields();
        if (fields.size() != 3 || !fields.contains("nodeId") ||
            !fields.contains("host") || !fields.contains("port") ||
            fields.at("nodeId").kind_case() !=
                google::protobuf::Value::kStringValue ||
            fields.at("host").kind_case() !=
                google::protobuf::Value::kStringValue ||
            fields.at("port").kind_case() !=
                google::protobuf::Value::kNumberValue)
            throw std::invalid_argument("invalid Room node fields");
        const auto& id = fields.at("nodeId").string_value();
        const auto number = fields.at("port").number_value();
        if (id.empty() || id.size() > 64 ||
            !names.insert(id).second ||
            fields.at("host").string_value() != "127.0.0.1" ||
            !(number >= 1 && number <= 65535))
            throw std::invalid_argument("invalid Room route");
        const auto port = static_cast<unsigned>(number);
        if (number != port || !ports.insert(port).second)
            throw std::invalid_argument("duplicate Room route");
        result.push_back(
            {id,
             {boost::asio::ip::address_v4::loopback(),
              static_cast<std::uint16_t>(port)}}
        );
    }
    return result;
}

/** @brief Parses an explicit same-deployment Worker resource profile.
 * Profiles are operator assertions, not inferred from utilization or
 * Health.
 */
std::vector<service::lobby::RoomClient::WorkerProfile>
workerProfiles()
{
    const auto* configured = std::getenv("ARENA_ROOM_WORKER_PROFILES"
    );
    if (!configured)
        return {};
    const std::string_view text(configured);
    google::protobuf::ListValue values;
    if (text.empty() || text.size() > 65536 ||
        !google::protobuf::util::JsonStringToMessage(
             std::string(text),
             &values
        )
             .ok() ||
        values.values_size() < 1 || values.values_size() > 128)
        throw std::invalid_argument("invalid Worker capacity profiles"
        );
    std::vector<service::lobby::RoomClient::WorkerProfile> result;
    result.reserve(static_cast<std::size_t>(values.values_size()));
    for (const auto& value : values.values())
    {
        if (value.kind_case() !=
            google::protobuf::Value::kStructValue)
            throw std::invalid_argument("invalid Worker capacity row"
            );
        const auto& fields = value.struct_value().fields();
        if (fields.size() != 9 || !fields.contains("nodeId") ||
            fields.at("nodeId").kind_case() !=
                google::protobuf::Value::kStringValue)
            throw std::invalid_argument(
                "invalid Worker capacity fields"
            );
        service::lobby::RoomClient::WorkerProfile profile;
        profile.nodeId = fields.at("nodeId").string_value();
        const auto number = [&](const char* key, std::size_t limit)
        {
            const auto found = fields.find(key);
            if (found == fields.end() ||
                found->second.kind_case() !=
                    google::protobuf::Value::kNumberValue)
                throw std::invalid_argument(
                    "invalid Worker capacity value"
                );
            const auto value = found->second.number_value();
            if (!(value >= 1 && value <= static_cast<double>(limit)))
                throw std::invalid_argument(
                    "invalid Worker capacity bound"
                );
            const auto integer = static_cast<std::size_t>(value);
            if (value != static_cast<double>(integer))
                throw std::invalid_argument(
                    "fractional Worker capacity"
                );
            return integer;
        };
        profile.maxInflight = number("maxInflight", 256);
        profile.computeThreads = number("computeThreads", 32);
        profile.maxPendingBytes = number(
            "maxPendingBytes",
            16 * 1024 * 1024
        );
        profile.maxPendingOperations = number(
            "maxPendingOperations",
            65536
        );
        profile.maxRoomJobs = number("maxRoomJobs", 256);
        profile.maxRoomPendingBytes = number(
            "maxRoomPendingBytes",
            16 * 1024 * 1024
        );
        profile.maxRoomPendingOperations = number(
            "maxRoomPendingOperations",
            65536
        );
        profile.messageBudget = number("messageBudget", 257);
        result.push_back(std::move(profile));
    }
    return result;
}

/** @brief Fences absolute steady deadlines to the Linux boot that
 * created them. */
std::string bootIdentity()
{
    std::ifstream input("/proc/sys/kernel/random/boot_id");
    std::string value;
    std::getline(input, value);
    if (!input || value.empty() || value.size() > 64)
        throw std::runtime_error("Linux boot identity unavailable");
    return value;
}

/** @brief Joins real workers on every normal and exceptional listener
 * exit. */
struct ServiceLifetime
{
    boost::asio::io_context& io;
    std::shared_ptr<Service> service;
    ~ServiceLifetime()
    {
        service->stop();
        while (!service->stats().stopped)
        {
            if (io.stopped())
                io.restart();
            io.run_for(5ms);
        }
    }
};
/** @brief Runs a private I/O context until its owners have drained.
 * Declare each worker before its consumers and their drain guards.
 */
class IoWorker final
{
public:
    IoWorker()
        : m_work(boost::asio::make_work_guard(m_io))
        , m_worker([this] { m_io.run(); })
    {
    }

    ~IoWorker()
    {
        m_work.reset();
        m_worker.join();
    }

    boost::asio::io_context::executor_type executor() noexcept
    {
        return m_io.get_executor();
    }

private:
    /// Outlives all operations accepted by the consumer.
    boost::asio::io_context m_io{1};
    /// Prevents an exit before the consumer posts startup.
    boost::asio::executor_work_guard<
        boost::asio::io_context::executor_type>
        m_work;
    /// Runs the single-threaded private context.
    std::thread m_worker;
};
/** @brief Drains both inbound listeners before the earlier Service
 * guard. Stack declaration order keeps every referenced owner alive
 * on exception.
 */
struct InboundLifetime
{
    boost::asio::io_context& io;
    Server& business;
    std::unique_ptr<service::lobby::app::NormalAckOperationsServer>&
        operations;
    std::unique_ptr<service::lobby::app::RoomInputMultiplexListener>&
        inputMux;
    std::unique_ptr<service::lobby::ActivityAdminServer>&
        activityAdmin;
    Service& service;
    boost::asio::signal_set& signals;
    boost::asio::steady_timer& poll;
    bool& stopping;
    bool stopped() const noexcept
    {
        return business.stats().stopped &&
               (!operations || (operations->stats().stopped &&
                                !operations->commandPending())) &&
               (!inputMux || inputMux->stats().stopped) &&
               (!activityAdmin || activityAdmin->stopped());
    }
    ~InboundLifetime()
    {
        stopping = true;
        boost::system::error_code ignored;
        signals.cancel(ignored);
        arena::runtime::cancelTimer(poll, ignored);
        business.stop();
        if (operations)
            operations->stop();
        if (inputMux)
            inputMux->stop();
        if (activityAdmin)
            activityAdmin->stop();
        while (!stopped())
        {
            if (io.stopped())
                io.restart();
            if (io.run_for(5ms) == 0 && inputMux)
                std::this_thread::sleep_for(5ms);
        }
        service.stop();
        while (!service.stats().stopped)
        {
            if (io.stopped())
                io.restart();
            io.run_for(5ms);
        }
        // A ready waitStopped callback may have rearmed the poll
        // timer during drain. Fence it again before its stack owners
        // retire.
        signals.cancel(ignored);
        arena::runtime::cancelTimer(poll, ignored);
        // Retire canceled main-loop handlers while their referenced
        // signal, timer and std::function owners still exist.
        if (io.stopped())
            io.restart();
        io.poll();
    }
};
} // namespace

int main()
try
{
    const auto rpcMaxPeers = []
    {
        try
        {
            const auto count = setting(
                "ARENA_LOBBY_MAX_PEERS",
                64,
                4096
            );
            if (!count)
                throw std::invalid_argument("zero Lobby RPC peers");
            return count;
        }
        catch (const std::invalid_argument&)
        {
            // Report the setting name without echoing untrusted
            // environment values.
            std::cerr << "Invalid ARENA_LOBBY_MAX_PEERS\n";
            throw;
        }
    }();
    const auto rpcReuse = startupSetting(
                              "ARENA_LOBBY_RPC_CONNECTION_REUSE",
                              0,
                              1,
                              0
                          ) != 0;
    const auto maxJobs = startupSetting(
        "ARENA_LOBBY_MAX_INFLIGHT",
        128,
        1024
    );
    const auto inputMuxPort = []() -> std::optional<unsigned>
    {
        if (!std::getenv("ARENA_LOBBY_INPUT_MUX_PORT"))
        {
            if (std::getenv("ARENA_LOBBY_INPUT_MUX_WINDOW") ||
                std::getenv("ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"))
                throw std::invalid_argument(
                    "private RoomInput windows require "
                    "ARENA_LOBBY_INPUT_MUX_PORT"
                );
            return std::nullopt;
        }
        return startupSetting("ARENA_LOBBY_INPUT_MUX_PORT", 0, 65535);
    }();
    const auto inputMuxWindow =
        inputMuxPort ? startupSetting(
                           "ARENA_LOBBY_INPUT_MUX_WINDOW",
                           16,
                           service::lobby::roomInputMux::maxWindow
                       )
                     : 0;
    const auto inputMuxResultWindow =
        std::getenv("ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW")
            ? startupSetting(
                  "ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW",
                  0,
                  service::lobby::roomInputMux::maxResultWindow
              )
            : 0;
    if (inputMuxResultWindow &&
        (inputMuxResultWindow >= inputMuxWindow ||
         inputMuxWindow >= maxJobs))
        throw std::invalid_argument(
            "invalid ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"
        );
    if (inputMuxPort &&
        (rpcMaxPeers < 2 || inputMuxWindow >= maxJobs + 1))
        throw std::invalid_argument(
            "private RoomInput capacity must fit original RPC limits"
        );
    const auto normalAckConfig = []
    {
        try
        {
            return service::lobby::app::normalAckOperationsConfig();
        }
        catch (const std::invalid_argument& error)
        {
            std::cerr << error.what() << '\n';
            throw;
        }
    }();
    service::lobby::RoomClient::Config roomStartup;
    roomStartup.cache.maxIdleConnections = startupSetting(
        "ARENA_ROOM_RPC_IDLE_CONNECTIONS",
        0,
        4096,
        0
    );
    roomStartup.cache.idleTimeout = std::chrono::milliseconds(
        startupSetting("ARENA_ROOM_RPC_IDLE_TIMEOUT_MS", 100, 1000)
    );
    roomStartup.nodes = roomNodes();
    roomStartup.workerProfiles = workerProfiles();
    for (const auto& node : roomStartup.nodes)
        if (!service::lobby::RoomClient::nodeOf(
                node.id + ":" + std::string(32, 'a')
            ))
            throw std::invalid_argument("invalid ARENA_ROOM_NODES");
    auto transports = roomStartup.maxInflight;
    if (!roomStartup.workerProfiles.empty())
    {
        using Capacity = service::lobby::detail::CapacityPlan;
        const auto capacity = Capacity::derive(
            roomStartup.workerProfiles,
            1,
            Capacity::maxDataBytes
        );
        if (!capacity || !Capacity::matches(
                             roomStartup.workerProfiles,
                             roomStartup.nodes
                         ))
            throw std::invalid_argument(
                "invalid ARENA_ROOM_WORKER_PROFILES"
            );
        transports = capacity->transports;
    }
    if (roomStartup.cache.maxIdleConnections > transports)
    {
        std::cerr << "Invalid ARENA_ROOM_RPC_IDLE_CONNECTIONS\n";
        throw std::invalid_argument(
            "invalid ARENA_ROOM_RPC_IDLE_CONNECTIONS"
        );
    }
    arena::logging::ProcessStructuredLog structuredLog(
        arena::logging::Service::Lobby
    );
    const auto metrics = arena::metrics::processMetrics(
        arena::metrics::Service::Lobby
    );
    boost::asio::io_context io;
    const auto port = setting("ARENA_LOBBY_PORT", 7102, 65535);
    const auto healthPort = setting("ARENA_HEALTH_PORT", 0, 65535);
    const auto authPort = setting("ARENA_AUTH_PORT", 7101, 65535);
    const auto storagePort = setting(
        "ARENA_STORAGE_PORT",
        7105,
        65535
    );
    if (normalAckConfig && normalAckConfig->port &&
        (normalAckConfig->port == port ||
         normalAckConfig->port == healthPort))
        throw std::invalid_argument(
            "invalid ARENA_NORMAL_ACK_OPERATIONS_PORT"
        );
    if (!authPort || !storagePort || (port && port == healthPort))
        throw std::invalid_argument(
            "invalid Lobby listener/dependency port"
        );
    std::string path;
    std::shared_ptr<arena::runtime::ConfigStore> store;
    if (const auto* configured = std::getenv("ARENA_RUNTIME_CONFIG"))
    {
        path = configured;
        auto loaded = arena::runtime::ConfigSnapshot::read(path);
        if (!loaded)
            throw std::invalid_argument(
                "invalid Lobby runtime configuration"
            );
        store = std::make_shared<arena::runtime::ConfigStore>(*loaded
        );
    }
    const std::string nodeId = std::getenv("ARENA_NODE_ID")
                                   ? std::getenv("ARENA_NODE_ID")
                                   : "lobby";
    Service::Config config;
    if (structuredLog.logger() && structuredLog.playerHasher())
    {
        using namespace arena::logging;
        auto& traces = processTraceSource();
        config.chatAudit =
            [logger = structuredLog.logger(),
             hasher = structuredLog.playerHasher(),
             &traces](const service::lobby::ChatAudit& event)
        {
            const auto trace = traces.next();
            const auto actor = hasher->hash(event.actor);
            if (!trace || !actor)
                return false;
            TypedEvent record;
            record.kind = Kind::ChatAudit;
            record.operation = Operation::Connection;
            record.trace = *trace;
            record.requestId = trace->requestId();
            record.playerHash = *actor;
            record.timestampUnixMs =
                std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch(
                    )
                )
                    .count();
            auto& audit = record.chatAudit.emplace();
            audit.eventId = event.event;
            audit.direct = event.scope ==
                           service::lobby::ChatScope::Direct;
            audit.outcome = static_cast<std::uint8_t>(event.status) +
                            1;
            if (!audit.direct)
                audit.room = event.target;
            else if (event.target)
            {
                const auto recipient = hasher->hash(event.target);
                if (!recipient)
                    return false;
                audit.recipient = *recipient;
            }
            return logger->emit(record) == EmitResult::Queued;
        };
    }
    config.normalAckObservation = normalAckConfig.has_value();
    config.hotOfferObservation = normalAckConfig.has_value();
    config.authority.journal.directory = required(
        "ARENA_LOBBY_STATE_DIR"
    );
    config.archive.emplace();
    config.archive->store
        .directory = config.authority.journal.directory / "archives";
    config.authority.bootId = bootIdentity();
    config.authority.wallNow = []
    {
        return std::chrono::duration_cast<std::chrono::seconds>(
                   std::chrono::system_clock::now().time_since_epoch()
        )
            .count();
    };
    config.authority.registry.maxPlayers = setting(
        "ARENA_LOBBY_MAX_PLAYERS",
        4096,
        100000
    );
    config.authority.registry
        .maxRooms = setting("ARENA_MAX_ROOMS", 128, 10000);
    config.authority.registry.grace = std::chrono::milliseconds(
        setting("ARENA_DISCONNECT_GRACE_MS", 30000, 3600000)
    );
    config.authority.rooms.maxRooms = config.authority.registry
                                          .maxRooms;
    config.authority.runtime = store;
    config.authority.roomRollout.movementPercent = startupSetting(
        "ARENA_ROOM_MOVEMENT_PERCENT",
        0,
        100,
        0
    );
    config.authority.roomRollout.dashPercent = startupSetting(
        "ARENA_ROOM_DASH_PERCENT",
        0,
        100,
        0
    );
    config.authority.rooms.battleDurationTicks = setting(
        "ARENA_BATTLE_TICKS",
        100,
        1000000
    );
    config.authority.rooms.readyTimeoutTicks = setting(
        "ARENA_READY_TIMEOUT_TICKS",
        600,
        1000000
    );
    config.maxJobs = maxJobs;
    if (inputMuxResultWindow)
        config.reservedRoomInputJobs = inputMuxWindow;
    config.transportLease = std::chrono::milliseconds(
        setting("ARENA_TRANSPORT_LEASE_MS", 1000, 30000)
    );
    config.auth.diagnostics = structuredLog.logger();
    config.auth.metrics = metrics;
    config.auth.endpoint = {
        boost::asio::ip::address_v4::loopback(),
        static_cast<std::uint16_t>(authPort)};
    config.auth.token = required("ARENA_AUTH_TOKEN", true);
    config.auth.runtime = store;
    config.storage.diagnostics = structuredLog.logger();
    config.storage.metrics = metrics;
    config.storage.endpoint = {
        boost::asio::ip::address_v4::loopback(),
        static_cast<std::uint16_t>(storagePort)};
    config.storage.token = required(
        "ARENA_STORAGE_LOBBY_TOKEN",
        true
    );
    config.storage.runtime = store;
    config.rooms = std::move(roomStartup);
    config.rooms.diagnostics = structuredLog.logger();
    config.rooms.metrics = metrics;
    config.coordinatorDataBytes = setting(
        "ARENA_LOBBY_COORDINATOR_DATA_BYTES",
        512 * 1024 * 1024,
        1024 * 1024 * 1024
    );
    config.coordinatorBatch = setting(
        "ARENA_LOBBY_COORDINATOR_BATCH",
        0,
        service::lobby::detail::CapacityPlan::maxBatch
    );
    config.authority.directoryLimits.maxCommands = setting(
        "ARENA_LOBBY_ROOM_COMMANDS",
        128,
        65536
    );
    config.rooms.token = required("ARENA_ROOM_TOKEN", true);
    config.rooms.runtime = store;
    auto gatewayToken = required("ARENA_LOBBY_TOKEN", true);
    std::string operationsToken;
    if (std::getenv("ARENA_OPERATIONS_TOKEN"))
        operationsToken = required("ARENA_OPERATIONS_TOKEN", true);
    std::set<std::string> distinct{
        config.auth.token,
        config.storage.token,
        config.rooms.token,
        gatewayToken};
    if (distinct.size() != 4 || (!operationsToken.empty() &&
                                 distinct.contains(operationsToken)))
        throw std::invalid_argument(
            "service credentials must be role-specific"
        );
    std::optional<service::lobby::ActivityAdminServer::Config>
        gmConfig;
    if (std::getenv("ARENA_LOBBY_GM_PORT"))
    {
        gmConfig.emplace();
        gmConfig->diagnostics = structuredLog.logger();
        gmConfig->port = static_cast<std::uint16_t>(
            setting("ARENA_LOBBY_GM_PORT", 0, 65535)
        );
        gmConfig->directory = config.authority.journal.directory /
                              "activity-admin";
        gmConfig->operatorToken = required(
            "ARENA_LOBBY_GM_OPERATOR_TOKEN",
            true
        );
        gmConfig->approverToken = required(
            "ARENA_LOBBY_GM_APPROVER_TOKEN",
            true
        );
        if (gmConfig->operatorToken == gmConfig->approverToken ||
            distinct.contains(gmConfig->operatorToken) ||
            distinct.contains(gmConfig->approverToken) ||
            operationsToken == gmConfig->operatorToken ||
            operationsToken == gmConfig->approverToken)
            throw std::invalid_argument(
                "Lobby GM credentials must be role-specific"
            );
    }
    else if (std::getenv("ARENA_LOBBY_GM_OPERATOR_TOKEN") || std::getenv("ARENA_LOBBY_GM_APPROVER_TOKEN"))
        throw std::invalid_argument(
            "Lobby GM credentials require the private listener"
        );
    while (!distinct.empty())
    {
        auto node = distinct.extract(distinct.begin());
        arena::security::eraseSecret(node.value());
    }
    const auto roomInputSignals =
        metrics ? std::make_shared<service::lobby::RoomInputSignals>()
                : nullptr;
    config.roomInputSignals = roomInputSignals;
    if (metrics)
    {
        metrics->setGauge(
            arena::metrics::Gauge::QueueCapacity,
            config.authority.maxPending +
                config.authority.maxRoomPending
        );
        config.authority.onAutoAck =
            [metrics](const auto& ack) noexcept
        {
            if (ack.acknowledged >= ack.due)
                metrics->recordTickAck(static_cast<std::uint64_t>(
                    std::chrono::duration_cast<
                        std::chrono::nanoseconds>(
                        ack.acknowledged - ack.due
                    )
                        .count()
                ));
        };
    }
    IoWorker roomCoordinatorExecutor;
    auto service = std::make_shared<Service>(
        io.get_executor(),
        std::move(config),
        roomCoordinatorExecutor.executor()
    );
    ServiceLifetime lifetime{io, service};
    while (!service->stats().initialized && !service->stats().failed)
    {
        if (io.stopped())
            io.restart();
        io.run_for(5ms);
    }
    if (service->stats().failed)
        throw std::runtime_error("Lobby durable recovery failed");
    auto listenerReady = std::make_shared<std::atomic<bool>>(false);
    auto inputMuxReady = inputMuxPort
                             ? std::make_shared<std::atomic<bool>>(
                                   false
                               )
                             : nullptr;
    auto weakService = std::weak_ptr<Service>(service);
    arena::runtime::RuntimeControl::Config controlConfig;
    controlConfig.service = "lobby";
    controlConfig.nodeId = nodeId;
    controlConfig.store = store;
    controlConfig.configFile = path;
    controlConfig.healthPort = static_cast<std::uint16_t>(healthPort);
    controlConfig.dependencyReady =
        [weakService, listenerReady, inputMuxReady]
    {
        auto owner = weakService.lock();
        return listenerReady->load() &&
               (!inputMuxReady || inputMuxReady->load()) && owner &&
               owner->stats().ready;
    };
    controlConfig.inflight = [weakService]
    {
        auto owner = weakService.lock();
        return owner ? owner->stats().active : 0;
    };
    if (metrics)
        controlConfig.prometheus =
            [metrics, weakService, roomInputSignals]
        {
            if (const auto owner = weakService.lock())
            {
                using arena::metrics::Gauge;
                const auto work = owner->queueMetrics();
                metrics->setGauge(
                    Gauge::RpcActive,
                    work.activeRequests
                );
                metrics->setGauge(
                    Gauge::QueueDepth,
                    work.authorityPending
                );
                metrics->setGauge(
                    Gauge::DataQueueDepth,
                    work.queuedDataActions
                );
                metrics->setGauge(
                    Gauge::ControlQueueDepth,
                    work.queuedControlActions
                );
            }
            return metrics->expose() + roomInputSignals->expose();
        };
    auto control = std::make_shared<arena::runtime::RuntimeControl>(
        std::move(controlConfig)
    );
    auto weakControl = std::weak_ptr<arena::runtime::RuntimeControl>(
        control
    );
    if (port && port == control->port())
        throw std::invalid_argument("Lobby listeners overlap");
    Server::Config rpcConfig;
    rpcConfig.diagnostics = structuredLog.logger();
    rpcConfig.metrics = metrics;
    rpcConfig.tracer = arena::tracing::configuredTracer(
        arena::tracing::Service::Lobby
    );
    rpcConfig.service = "lobby";
    rpcConfig.allowConnectionReuse = rpcReuse;
    rpcConfig.maxPeers = rpcMaxPeers;
    rpcConfig.endpoint = {
        boost::asio::ip::address_v4::loopback(),
        static_cast<std::uint16_t>(port)};
    rpcConfig.callerTokens.emplace(
        "gateway",
        std::move(gatewayToken)
    );
    if (!operationsToken.empty())
    {
        if (normalAckConfig)
            rpcConfig.callerTokens.emplace(
                "operations",
                operationsToken
            );
        else
            rpcConfig.callerTokens.emplace(
                "operations",
                std::move(operationsToken)
            );
    }
    rpcConfig.maxActive = maxJobs + 1;
    rpcConfig.admission =
        [weakControl, weakService](const auto& request)
    {
        auto owner = weakControl.lock();
        const auto serviceOwner = weakService.lock();
        return owner &&
               (request.method() == "health.ready" ||
                (!owner->draining() &&
                 (request.method().starts_with("room.migration.")
                      ? (serviceOwner &&
                         serviceOwner->stats().initialized)
                      : owner->configuredReady())));
    };
    Server::Handlers handlers;
    handlers.emplace(
        "health.ready",
        [weakControl](auto, auto, auto complete)
        {
            arena::rpc::Response reply;
            auto owner = weakControl.lock();
            if (!owner || !owner->ready())
                reply.set_status(arena::rpc::UNAVAILABLE);
            complete(std::move(reply));
            return Server::Cancellation{};
        }
    );

    handlers.emplace(
        "lobby.execute",
        service::lobby::makeLobbyExecuteHandler(
            weakService,
            structuredLog.playerHasher()
        )
    );

    handlers.emplace(
        "lobby.detach",
        [weakService](auto request, auto context, auto complete)
        {
            if (request.caller_service() != "gateway")
            {
                arena::security::eraseSecret(*request.mutable_payload(
                ));
                arena::rpc::Response denied;
                denied.set_status(arena::rpc::UNAUTHENTICATED);
                complete(std::move(denied));
                return Server::Cancellation{};
            }
            arena::lobby::DetachRequest typed;
            const bool decoded = typed.ParseFromString(
                request.payload()
            );
            arena::security::eraseSecret(*request.mutable_payload());
            auto owner = weakService.lock();
            if (!decoded || !owner)
            {

                arena::rpc::Response result;
                result.set_status(
                    decoded ? arena::rpc::UNAVAILABLE
                            : arena::rpc::INVALID_ARGUMENT
                );
                complete(std::move(result));
                return Server::Cancellation{};
            }
            auto accepted = owner->detach(
                std::move(typed),
                std::move(context),
                [complete](auto result)
                {
                    arena::rpc::Response response;
                    if (!result)
                        response.set_status(result.error());
                    else
                    {
                        arena::lobby::DetachReply reply;
                        reply = std::move(*result);
                        auto* payload = response.mutable_payload();
                        payload->resize(reply.ByteSizeLong());
                        if (payload->size() > arena::internal_rpc::
                                                  Client::maxFrame ||
                            !reply.SerializeToArray(
                                payload->data(),
                                static_cast<int>(payload->size())
                            ))
                        {
                            arena::security::eraseSecret(*payload);
                            response.set_status(arena::rpc::INTERNAL);
                        }
                    }
                    complete(std::move(response));
                }
            );
            if (accepted)
                return std::move(*accepted);
            arena::rpc::Response result;
            result.set_status(accepted.error());
            complete(std::move(result));
            return Server::Cancellation{};
        }
    );

    handlers.emplace(
        "lobby.heartbeat",
        [weakService](auto request, auto context, auto complete)
        {
            if (request.caller_service() != "gateway")
            {
                arena::security::eraseSecret(*request.mutable_payload(
                ));
                arena::rpc::Response denied;
                denied.set_status(arena::rpc::UNAUTHENTICATED);
                complete(std::move(denied));
                return Server::Cancellation{};
            }
            arena::lobby::HeartbeatRequest typed;
            const bool decoded = typed.ParseFromString(
                request.payload()
            );
            arena::security::eraseSecret(*request.mutable_payload());
            auto owner = weakService.lock();
            if (!decoded || !owner)
            {

                arena::rpc::Response result;
                result.set_status(
                    decoded ? arena::rpc::UNAVAILABLE
                            : arena::rpc::INVALID_ARGUMENT
                );
                complete(std::move(result));
                return Server::Cancellation{};
            }
            auto accepted = owner->heartbeat(
                std::move(typed),
                std::move(context),
                [complete](auto result)
                {
                    arena::rpc::Response response;
                    if (!result)
                        response.set_status(result.error());
                    else
                    {
                        arena::lobby::HeartbeatReply reply;
                        reply = std::move(*result);
                        auto* payload = response.mutable_payload();
                        payload->resize(reply.ByteSizeLong());
                        if (payload->size() > arena::internal_rpc::
                                                  Client::maxFrame ||
                            !reply.SerializeToArray(
                                payload->data(),
                                static_cast<int>(payload->size())
                            ))
                        {
                            arena::security::eraseSecret(*payload);
                            response.set_status(arena::rpc::INTERNAL);
                        }
                    }
                    complete(std::move(response));
                }
            );
            if (accepted)
                return std::move(*accepted);
            arena::rpc::Response result;
            result.set_status(accepted.error());
            complete(std::move(result));
            return Server::Cancellation{};
        }
    );

    handlers.emplace(
        "room.migration.start",
        [weakService](auto request, auto context, auto complete)
        {
            arena::rpc::Response denied;
            if (request.caller_service() != "operations")
            {
                denied.set_status(arena::rpc::UNAUTHENTICATED);
                complete(std::move(denied));
                return Server::Cancellation{};
            }
            arena::lobby::MigrationRequest typed;
            auto owner = weakService.lock();
            if (!service::room::wire::parseMessage(
                    request.payload(),
                    typed,
                    4096
                ) ||
                !owner)
            {
                denied.set_status(
                    owner ? arena::rpc::INVALID_ARGUMENT
                          : arena::rpc::UNAVAILABLE
                );
                complete(std::move(denied));
                return Server::Cancellation{};
            }
            auto accepted = owner->migrate(
                std::move(typed),
                std::move(context),
                [complete](auto result)
                {
                    arena::rpc::Response response;
                    if (!result)
                        response.set_status(result.error());
                    else
                    {
                        arena::lobby::MigrationReply reply;
                        reply = std::move(*result);
                        if (reply.ByteSizeLong() > 4096 ||
                            !reply.SerializeToString(
                                response.mutable_payload()
                            ))
                        {
                            response.clear_payload();
                            response.set_status(arena::rpc::INTERNAL);
                        }
                    }
                    complete(std::move(response));
                }
            );
            if (accepted)
                return std::move(*accepted);
            denied.set_status(accepted.error());
            complete(std::move(denied));
            return Server::Cancellation{};
        }
    );
    handlers.emplace(
        "room.migration.status",
        [weakService](auto request, auto, auto complete)
        {
            arena::rpc::Response response;
            if (request.caller_service() != "operations")
                response.set_status(arena::rpc::UNAUTHENTICATED);
            else
            {
                arena::lobby::MigrationStatusRequest typed;
                auto owner = weakService.lock();
                if (!service::room::wire::parseMessage(
                        request.payload(),
                        typed,
                        4096
                    ))
                    response.set_status(arena::rpc::INVALID_ARGUMENT);
                else if (!owner)
                    response.set_status(arena::rpc::UNAVAILABLE);
                else
                {
                    auto result = owner->migrationStatus(
                        std::move(typed)
                    );
                    if (!result)
                        response.set_status(result.error());
                    else
                    {
                        arena::lobby::MigrationReply reply;
                        reply = std::move(*result);
                        if (reply.ByteSizeLong() > 4096 ||
                            !reply.SerializeToString(
                                response.mutable_payload()
                            ))
                        {
                            response.clear_payload();
                            response.set_status(arena::rpc::INTERNAL);
                        }
                    }
                }
            }
            complete(std::move(response));
            return Server::Cancellation{};
        }
    );

    std::optional<Server::Config> inputMuxRpcConfig;
    if (inputMuxPort)
    {
        inputMuxRpcConfig = rpcConfig;
        inputMuxRpcConfig->maxActive = inputMuxWindow;
        rpcConfig.maxActive -= inputMuxWindow;
        --rpcConfig.maxPeers;
    }
    Server server(
        io.get_executor(),
        std::move(rpcConfig),
        std::move(handlers)
    );
    std::unique_ptr<service::lobby::app::NormalAckOperationsServer>
        normalOperations;
    // The executor outlives both the listener and its drain guard.
    std::optional<IoWorker> inputExecutor;
    std::unique_ptr<service::lobby::app::RoomInputMultiplexListener>
        inputMux;
    std::unique_ptr<service::lobby::ActivityAdminServer>
        activityAdmin;
    boost::asio::signal_set signals(io, SIGINT, SIGTERM, SIGHUP);
    boost::asio::steady_timer poll(io);
    bool stopping = false;
    std::function<void()> waitSignal, waitStopped;
    // This guard is declared after every referenced callback owner.
    // It also covers private listener construction failure before any
    // handler is armed.
    InboundLifetime inbound{
        io,
        server,
        normalOperations,
        inputMux,
        activityAdmin,
        *service,
        signals,
        poll,
        stopping};
    if (normalAckConfig)
    {
        normalOperations = std::make_unique<
            service::lobby::app::NormalAckOperationsServer>(
            io.get_executor(),
            *normalAckConfig,
            service,
            std::move(operationsToken)
        );
        if (normalOperations->port() == server.port() ||
            normalOperations->port() == control->port())
            throw std::invalid_argument(
                "invalid ARENA_NORMAL_ACK_OPERATIONS_PORT"
            );
    }
    if (inputMuxPort)
    {
        if (*inputMuxPort == server.port() ||
            *inputMuxPort == control->port() ||
            (normalOperations &&
             *inputMuxPort == normalOperations->port()))
            throw std::invalid_argument(
                "private RoomInput listener overlaps"
            );
        inputExecutor.emplace();
        inputMux = std::make_unique<
            service::lobby::app::RoomInputMultiplexListener>(
            inputExecutor->executor(),
            static_cast<std::uint16_t>(*inputMuxPort),
            inputMuxWindow,
            std::move(*inputMuxRpcConfig),
            service::lobby::makeLobbyRoomInputHandler(weakService),
            inputMuxReady,
            inputMuxResultWindow
        );
    }
    if (gmConfig)
    {
        activityAdmin = std::make_unique<
            service::lobby::ActivityAdminServer>(
            io.get_executor(),
            std::move(*gmConfig)
        );
        std::cerr << "lobby_activity_admin port="
                  << activityAdmin->port() << '\n';
    }
    waitStopped = [&]
    {
        if (inbound.stopped())
            service->stop();
        if (inbound.stopped() && service->stats().stopped)
        {
            boost::system::error_code ignored;
            signals.cancel(ignored);
            return;
        }
        poll.expires_after(5ms);
        poll.async_wait(
            [&](auto error)
            {
                if (!error)
                    waitStopped();
            }
        );
    };
    waitSignal = [&]
    {
        signals.async_wait(
            [&](auto error, int signal)
            {
                if (error)
                    return;
                if (signal == SIGHUP)
                {
                    if (!stopping)
                    {
                        control->requestReload();
                        waitSignal();
                    }
                    return;
                }
                if (!stopping)
                {
                    stopping = true;
                    listenerReady->store(false);
                    control->setDraining();
                    const auto
                        grace = store ? std::chrono::milliseconds(
                                            store->snapshot()
                                                ->drainGraceMs()
                                        )
                                      : 5000ms;
                    server.stop(grace);
                    if (normalOperations)
                        normalOperations->stop(grace);
                    if (inputMux)
                        inputMux->stop();
                    if (activityAdmin)
                        activityAdmin->stop(grace);
                    waitStopped();
                }
            }
        );
    };
    waitSignal();
    listenerReady->store(true);
    std::cout
        << "{\"service\":\"lobby\",\"state\":\"listening\",\"port\":"
        << server.port() << ",\"health_port\":" << control->port();
    if (normalOperations)
        std::cout << ",\"operations_port\":"
                  << normalOperations->port();
    if (inputMux)
        std::cout << ",\"room_input_mux_port\":" << inputMux->port()
                  << ",\"room_input_mux_window\":" << inputMuxWindow;
    std::cout << "}" << std::endl;
    if (io.stopped())
        io.restart();
    io.run();
    const auto stats = service->stats();
    if (inputMux)
    {
        const auto mux = inputMux->stats();
        std::cout << "{\"service\":\"lobby\",\"event\":\"lobby_room_"
                     "input_mux\","
                  << "\"accepted\":" << mux.accepted
                  << ",\"completed\":" << mux.completed
                  << ",\"cancelled\":" << mux.cancelled
                  << ",\"active\":" << mux.active
                  << ",\"reserved_results\":" << mux.reservedResults
                  << ",\"admission_notices\":" << mux.admissionNotices
                  << ",\"sessions\":" << mux.sessions
                  << ",\"ready\":" << (mux.ready ? "true" : "false")
                  << ",\"stopped\":"
                  << (mux.stopped ? "true" : "false") << "}"
                  << std::endl;
        if (!mux.stopped || mux.active || mux.reservedResults)
            throw std::runtime_error(
                "private RoomInput listener did not drain"
            );
    }
    std::cout << "{\"service\":\"lobby\",\"event\":\"lobby_room_"
                 "input_admission\","
                 "\"service_overloaded\":"
              << stats.roomInputServiceOverloaded
              << ",\"rpc_active_overloaded\":"
              << server.activeOverloads()
              << ",\"inputs_on_publication\":"
              << stats.roomInputsOnPublication << "}" << std::endl;
    if (normalOperations)
    {
        if (!inbound.stopped() || !stats.stopped)
            throw std::runtime_error(
                "NORMAL operations did not physically drain"
            );
        writeFormationTiming(std::cout, stats);
        const auto report = service->finalNormalAckReport();
        if (report)
        {
            const auto& settings = normalOperations->config();
            const auto
                written = service::lobby::app::writeNormalAckArtifact(
                    settings.directory(),
                    settings.binding,
                    normalOperations->stats(),
                    stats,
                    report
                );
            if (!written)
                throw std::runtime_error(
                    "NORMAL artifact publication failed"
                );
            std::cout << "{\"service\":\"lobby\",\"event\":\"normal_"
                         "ack_artifact\",\"bytes\":"
                      << written->bytes
                      << ",\"crc32\":" << written->crc32 << "}"
                      << std::endl;
        }
        const auto hotReport = service->finalHotOfferReport();
        if (hotReport)
        {
            const auto& settings = normalOperations->config();
            const auto
                written = service::lobby::app::writeHotOfferArtifact(
                    settings.directory(),
                    settings.binding,
                    server.stats(),
                    normalOperations->stats(),
                    stats,
                    hotReport
                );
            if (!written)
                throw std::runtime_error(
                    "HOT artifact publication failed"
                );
            std::cout << "{\"service\":\"lobby\",\"event\":\"hot_"
                         "offer_artifact\",\"bytes\":"
                      << written->bytes
                      << ",\"crc32\":" << written->crc32 << "}"
                      << std::endl;
        }
    }
    std::cout
        << "{\"service\":\"lobby\",\"state\":\"stopped\",\"active\":"
        << stats.active << ",\"auth_inflight\":" << stats.authInflight
        << ",\"storage_inflight\":" << stats.storageInflight
        << ",\"room_inflight\":" << stats.roomInflight
        << ",\"coordinator_pending\":" << stats.coordinatorPending
        << ",\"local_room_actors\":0"
        << ",\"journal_closed\":"
        << (stats.authority.journal.closed ? "true" : "false")
        << ",\"journal_pending\":" << stats.authority.journal.pending
        << ",\"owner_pending\":"
        << stats.authority.pending + stats.authority.roomPending
        << ",\"committed_revision\":" << stats.committedRevision
        << ",\"online\":" << stats.onlineActive
        << ",\"retained\":" << stats.onlineRetained
        << ",\"room_indexes\":" << stats.roomIndexes
        << ",\"transport_bindings\":" << stats.transports
        << ",\"receipts\":" << stats.receipts
        << ",\"queued\":" << stats.queued
        << ",\"matched_pairs\":" << stats.matchedPairs
        << ",\"room_actors\":" << stats.roomActors
        << ",\"room_ticks\":" << stats.roomTicks
        << ",\"settlements_committed\":" << stats.settlementsCommitted
        << ",\"settlements_blocked\":" << stats.settlementsBlocked
        << ",\"archive_enabled\":"
        << (stats.archiveEnabled ? "true" : "false")
        << ",\"archive_controller_pending\":"
        << stats.archiver.pending << ",\"archive_controller_bytes\":"
        << stats.archiver.pendingBytes
        << ",\"archive_published_groups\":"
        << stats.archiver.publishedGroups
        << ",\"archive_store_pending\":" << stats.archive.pending
        << ",\"archive_store_bytes\":" << stats.archive.pendingBytes
        << ",\"archive_files\":" << stats.archive.files
        << ",\"archive_file_bytes\":" << stats.archive.fileBytes
        << ",\"archive_closed\":"
        << (stats.archive.closed ? "true" : "false") << "}"
        << std::endl;
    structuredLog.reportClose(std::cerr, "lobby");
    return 0;
}
catch (...)
{
    std::cerr << "Lobby startup failed" << std::endl;
    return 2;
}
