/** @file
 * @brief Implements a bounded private listener without changing
 * business RPC.
 */
#include "NormalAckOperationsServer.h"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <mutex>
#include <stdexcept>
#include <utility>

#include "HotOfferOperations.h"
#include "security/SecureErase.h"

namespace service::lobby::app
{
namespace
{
using Server = arena::internal_rpc::Server;
namespace rpc = arena::rpc;
using namespace std::chrono_literals;
[[noreturn]] void invalid(const char* name)
{
    throw std::invalid_argument(std::string("invalid ") + name);
}
std::string_view
bounded(const char* raw, std::size_t maximum, const char* name)
{
    if (!raw)
        invalid(name);
    const auto length = ::strnlen(raw, maximum + 1);
    if (!length || length > maximum)
        invalid(name);
    return {raw, length};
}
unsigned number(const char* name, unsigned fallback, unsigned maximum)
{
    const auto* raw = std::getenv(name);
    if (!raw)
        return fallback;
    const auto text = bounded(raw, 10, name);
    if (!std::all_of(
            text.begin(),
            text.end(),
            [](char c) { return c >= '0' && c <= '9'; }
        ))
        invalid(name);
    unsigned result = 0;
    const auto parsed = std::from_chars(
        text.data(),
        text.data() + text.size(),
        result
    );
    if (parsed.ec != std::errc{} ||
        parsed.ptr != text.data() + text.size() || result > maximum)
        invalid(name);
    return result;
}
template <std::size_t N>
std::array<std::byte, N> hex(const char* name)
{
    const auto text = bounded(std::getenv(name), N * 2, name);
    if (text.size() != N * 2)
        invalid(name);
    std::array<std::byte, N> result{};
    unsigned combined = 0;
    for (std::size_t i = 0; i < N; ++i)
    {
        unsigned value = 0;
        for (unsigned half = 0; half != 2; ++half)
        {
            const auto c = text[i * 2 + half];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
                invalid(name);
            value = value * 16 + (c <= '9' ? c - '0' : c - 'a' + 10);
        }
        result[i] = std::byte(value);
        combined |= value;
    }
    if (!combined)
        invalid(name);
    return result;
}
std::uint64_t selfBirth()
{
    const int fd = ::open("/proc/self/stat", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        invalid("process birth");
    std::array<char, 4096> buffer{};
    std::size_t used = 0, interruptions = 0;
    bool failed = false;
    while (used < buffer.size())
    {
        const auto count = ::read(
            fd,
            buffer.data() + used,
            buffer.size() - used
        );
        if (count > 0)
            used += static_cast<std::size_t>(count);
        else if (!count)
            break;
        else if (errno == EINTR && interruptions++ < 1024)
            continue;
        else
        {
            failed = true;
            break;
        }
    }
    const auto closed = ::close(fd);
    if (failed || closed || used == buffer.size())
        invalid("process birth");
    const std::string_view text(buffer.data(), used);
    const auto comm = text.rfind(')');
    if (comm == std::string_view::npos || comm + 2 >= text.size())
        invalid("process birth");
    auto rest = text.substr(comm + 2);
    for (unsigned field = 3; field <= 22; ++field)
    {
        const auto end = rest.find(' ');
        const auto token = rest.substr(0, end);
        if (field == 22)
        {
            std::uint64_t result = 0;
            const auto parsed = std::from_chars(
                token.data(),
                token.data() + token.size(),
                result
            );
            if (parsed.ec != std::errc{} ||
                parsed.ptr != token.data() + token.size() || !result)
                invalid("process birth");
            return result;
        }
        if (end == std::string_view::npos)
            invalid("process birth");
        rest.remove_prefix(end + 1);
    }
    invalid("process birth");
}
void privateDirectory(std::string_view path)
{
    constexpr auto name = "ARENA_NORMAL_ACK_REPORT_DIR";
    if (path.empty() || path.size() > 4096 || path.front() != '/' ||
        path.back() == '/' ||
        std::any_of(
            path.begin(),
            path.end(),
            [](unsigned char c) { return c < 32 || c == 127; }
        ))
        invalid(name);
    // Startup observes only. The frozen writer independently opens
    // every component with O_NOFOLLOW and validates permissions again
    // after drain.
    std::error_code error;
    const auto canonical = std::filesystem::canonical(
        std::filesystem::path(path),
        error
    );
    struct stat info
    {
    };
    if (error || canonical.native() != path ||
        ::lstat(canonical.c_str(), &info) || !S_ISDIR(info.st_mode) ||
        info.st_uid != ::geteuid() || (info.st_mode & 07777) != 0700)
        invalid(name);
}
void failReply(Server::Completion& complete, rpc::Status status)
{
    rpc::Response result;
    result.set_status(status);
    complete(std::move(result));
}
} // namespace

std::string_view NormalAckOperationsConfig::directory() const noexcept
{
    return {reportDirectory.data(), directoryLength};
}
std::optional<NormalAckOperationsConfig> normalAckOperationsConfig()
{
    if (!number("ARENA_NORMAL_ACK_CAPTURE", 0, 1))
        return std::nullopt;
    NormalAckOperationsConfig result;
    result.port = static_cast<std::uint16_t>(
        number("ARENA_NORMAL_ACK_OPERATIONS_PORT", 0, 65535)
    );
    const auto path = bounded(
        std::getenv("ARENA_NORMAL_ACK_REPORT_DIR"),
        4096,
        "ARENA_NORMAL_ACK_REPORT_DIR"
    );
    privateDirectory(path);
    std::copy(
        path.begin(),
        path.end(),
        result.reportDirectory.begin()
    );
    result.directoryLength = static_cast<std::uint16_t>(path.size());
    result.binding.nonce = hex<16>("ARENA_NORMAL_ACK_RUN_NONCE");
    result.binding.sourcePin = hex<32>("ARENA_NORMAL_ACK_SOURCE_PIN");
    result.binding.pid = static_cast<std::uint64_t>(::getpid());
    result.binding.birthTicks = selfBirth();
    const auto token = bounded(
        std::getenv("ARENA_OPERATIONS_TOKEN"),
        256,
        "ARENA_OPERATIONS_TOKEN"
    );
    if (token.size() < 32)
        invalid("ARENA_OPERATIONS_TOKEN");
    return result;
}

struct NormalAckOperationsServer::Gate
{
    std::atomic<bool> busy{false};
    struct PhysicalLease
    {
        const std::shared_ptr<Gate> gate;
        bool armed{false};
        explicit PhysicalLease(std::shared_ptr<Gate> owner)
            : gate(std::move(owner))
        {
            bool expected = false;
            armed = gate->busy.compare_exchange_strong(
                expected,
                true,
                std::memory_order_acq_rel
            );
        }
        ~PhysicalLease()
        {
            if (armed)
                gate->busy.store(false, std::memory_order_release);
        }
    };
    struct CommandState
    {
        // Declared first, destroyed last: child weak-control
        // coallocations and every owned field retire before the
        // application gate is returned.
        PhysicalLease lease;
        std::mutex mutex;
        LobbyService::Cancellation child;
        bool cancelled{false}, childCancelled{false};
        explicit CommandState(std::shared_ptr<Gate> owner)
            : lease(std::move(owner))
        {
        }
        void cancel()
        {
            std::lock_guard lock(mutex);
            cancelled = true;
            if (child && !childCancelled)
            {
                childCancelled = true;
                // This is only Service's short weak-control
                // cancellation; it performs atomics, never calls this
                // command back.
                child();
            }
        }
        void install(LobbyService::Cancellation cancellation)
        {
            std::lock_guard lock(mutex);
            child = std::move(cancellation);
            if (cancelled && child && !childCancelled)
            {
                childCancelled = true;
                child();
            }
        }
    };
    static Server::Handler handler(
        std::shared_ptr<Gate> gate,
        std::weak_ptr<LobbyService> weak,
        NormalAckBinding binding,
        NormalAckCommand kind,
        bool hot = false
    )
    {
        return [gate = std::move(gate),
                weak = std::move(weak),
                binding,
                kind,
                hot](
                   rpc::Request request,
                   arena::internal_rpc::Context context,
                   Server::Completion complete
               ) -> Server::Cancellation
        {
            if (request.caller_service() != "operations")
            {
                failReply(complete, rpc::UNAUTHENTICATED);
                return {};
            }
            if (std::chrono::steady_clock::now() >= context.deadline)
            {
                failReply(complete, rpc::DEADLINE_EXCEEDED);
                return {};
            }
            auto service = weak.lock();
            if (!service)
            {
                failReply(complete, rpc::UNAVAILABLE);
                return {};
            }
            // Allocate and construct cancellation before
            // parsing/copying ARM or starting external work. Early
            // allocation failure owns no command.
            auto command = std::make_shared<CommandState>(gate);
            if (!command->lease.armed)
            {
                failReply(complete, rpc::OVERLOADED);
                return {};
            }
            Server::Cancellation cancellation = [command]
            { command->cancel(); };
            const auto bytes = std::as_bytes(std::span(
                request.payload().data(),
                request.payload().size()
            ));
            if (hot)
            {
                if (!decodeHotOfferStatusRequest(bytes, binding))
                {
                    failReply(complete, rpc::INVALID_ARGUMENT);
                    return cancellation;
                }
                LobbyService::Completion<HotOfferStatus> callback =
                    [command, binding, complete](
                        LobbyService::Result<HotOfferStatus> status
                    ) mutable
                {
                    rpc::Response reply;
                    if (!status)
                        reply.set_status(status.error());
                    else
                    {
                        const auto encoded = encodeHotOfferStatus(
                            *status,
                            binding
                        );
                        if (!encoded)
                            reply.set_status(rpc::INTERNAL);
                        else
                        {
                            try
                            {
                                reply.set_payload(
                                    encoded->data(),
                                    encoded->size()
                                );
                            }
                            catch (...)
                            {
                                reply.clear_payload();
                                reply.set_status(rpc::INTERNAL);
                            }
                        }
                    }
                    complete(std::move(reply));
                };
                auto admission = service->hotOfferStatus(
                    std::move(callback)
                );
                if (admission)
                    command->install(std::move(*admission));
                else
                    failReply(complete, admission.error());
                return cancellation;
            }
            auto decoded = decodeNormalAckHeader(bytes, binding);
            if (!decoded || *decoded != kind)
            {
                failReply(complete, rpc::INVALID_ARGUMENT);
                return cancellation;
            }
            LobbyService::Completion<NormalAckStatus> callback =
                [command, binding, kind, complete](
                    LobbyService::Result<NormalAckStatus> status
                ) mutable
            {
                rpc::Response reply;
                if (!status)
                    reply.set_status(status.error());
                else
                {
                    const auto encoded = encodeNormalAckStatus(
                        *status,
                        binding,
                        kind
                    );
                    if (!encoded)
                        reply.set_status(rpc::INTERNAL);
                    else
                    {
                        try
                        {
                            reply.set_payload(
                                encoded->data(),
                                encoded->size()
                            );
                        }
                        catch (...)
                        {
                            reply.clear_payload();
                            reply.set_status(rpc::INTERNAL);
                        }
                    }
                }
                complete(std::move(reply));
            };
            LobbyService::Admission admission = std::unexpected(
                rpc::INTERNAL
            );
            if (kind == NormalAckCommand::Arm)
            {
                auto manifest = decodeNormalAckManifest(
                    bytes,
                    binding
                );
                if (!manifest)
                {
                    callback(std::unexpected(rpc::INVALID_ARGUMENT));
                    return cancellation;
                }
                admission = service->armNormalAck(
                    std::move(*manifest),
                    std::move(callback)
                );
            }
            else if (kind == NormalAckCommand::Status)
                admission = service->normalAckStatus(
                    std::move(callback)
                );
            else
                admission = service->stopNormalAck(std::move(callback)
                );
            if (admission)
                command->install(std::move(*admission));
            else
            {
                // Service synchronously refused and invokes no
                // callback. The native completion is retained
                // separately for this result.
                failReply(complete, admission.error());
            }
            return cancellation;
        };
    }
};

NormalAckOperationsServer::NormalAckOperationsServer(
    boost::asio::any_io_executor executor,
    NormalAckOperationsConfig config,
    std::weak_ptr<LobbyService> service,
    std::string token
)
    : m_config(std::move(config))
{
    struct Cleanup
    {
        std::string& value;
        ~Cleanup()
        {
            arena::security::eraseSecret(value);
        }
    } cleanup{token};
    if (m_config.directoryLength > 4096 ||
        m_config.binding.pid !=
            static_cast<std::uint64_t>(::getpid()) ||
        m_config.binding.birthTicks != selfBirth() ||
        !encodeNormalAckStatus(
            {},
            m_config.binding,
            NormalAckCommand::Status
        ))
        invalid("NORMAL operations binding");
    privateDirectory(m_config.directory());
    if (token.size() < 32 || token.size() > 256)
        invalid("ARENA_OPERATIONS_TOKEN");
    m_gate = std::make_shared<Gate>();
    Server::Config server;
    server.service = "lobby";
    server.endpoint = {
        boost::asio::ip::address_v4::loopback(),
        m_config.port};
    server.callerTokens.emplace("operations", token);
    server.maxPeers = server.maxActive = 1;
    server.maxFrame = NormalAckOperationsConfig::wireFrameBytes - 4;
    server.maxBudget = 1000ms;
    server.readTimeout = server.writeTimeout = 250ms;
    server.allowConnectionReuse = false;
    server.strictRequestWire = true;
    server.admission = [gate = m_gate, service](const auto& request)
    {
        const auto owner = service.lock();
        if (!owner || gate->busy.load(std::memory_order_acquire) ||
            request.caller_service() != "operations")
            return false;
        const auto stats = owner->stats();
        return stats.initialized && !stats.stopping;
    };
    Server::Handlers handlers;
    handlers.emplace(
        "lobby.normal_ack.arm",
        Gate::handler(
            m_gate,
            service,
            m_config.binding,
            NormalAckCommand::Arm
        )
    );
    handlers.emplace(
        "lobby.normal_ack.status",
        Gate::handler(
            m_gate,
            service,
            m_config.binding,
            NormalAckCommand::Status
        )
    );
    handlers.emplace(
        "lobby.normal_ack.stop",
        Gate::handler(
            m_gate,
            service,
            m_config.binding,
            NormalAckCommand::Stop
        )
    );
    handlers.emplace(
        "lobby.hot_offer.status",
        Gate::handler(
            m_gate,
            service,
            m_config.binding,
            NormalAckCommand::Status,
            true
        )
    );
    m_server = std::make_unique<Server>(
        std::move(executor),
        std::move(server),
        std::move(handlers)
    );
}
NormalAckOperationsServer::~NormalAckOperationsServer() noexcept
{
    try
    {
        stop();
    }
    catch (...)
    {
    }
}
std::uint16_t NormalAckOperationsServer::port() const noexcept
{
    return m_server->port();
}
Server::Stats NormalAckOperationsServer::stats() const noexcept
{
    return m_server->stats();
}
bool NormalAckOperationsServer::commandPending() const noexcept
{
    return m_gate->busy.load(std::memory_order_acquire);
}
void NormalAckOperationsServer::stop(std::chrono::milliseconds grace)
{
    m_server->stop(grace);
}
const NormalAckOperationsConfig&
NormalAckOperationsServer::config() const noexcept
{
    return m_config;
}
} // namespace service::lobby::app