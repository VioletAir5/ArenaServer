/** @file
 * @brief Validates the native RPC request contract for unary and
 * multiplexed transports.
 */
#include "RequestContract.h"

#include <algorithm>
#include <set>
#include <string>

#include "security/SecureErase.h"

namespace arena::internal_rpc::detail
{
using Clock = std::chrono::steady_clock;
using arena::security::eraseSecret;
bool validServiceIdentity(std::string_view text)
{
    if (text.empty() || text.size() > 32 || text.front() < 'a' ||
        text.front() > 'z')
        return false;
    return std::all_of(
        text.begin(),
        text.end(),
        [](char c)
        {
            return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                   c == '_' || c == '-';
        }
    );
}

bool validCorrelation(std::string_view text)
{
    return !text.empty() && text.size() <= 64 &&
           std::all_of(
               text.begin(),
               text.end(),
               [](char c)
               {
                   return (c >= 'a' && c <= 'z') ||
                          (c >= 'A' && c <= 'Z') ||
                          (c >= '0' && c <= '9') || c == '_' ||
                          c == '-';
               }
           );
}

bool validMethod(std::string_view text)
{
    return !text.empty() && text.size() <= 64 &&
           text.front() >= 'a' && text.front() <= 'z' &&
           std::all_of(
               text.begin(),
               text.end(),
               [](char c)
               {
                   return (c >= 'a' && c <= 'z') ||
                          (c >= '0' && c <= '9') || c == '_' ||
                          c == '.';
               }
           );
}

static bool secretEqual(std::string_view left, std::string_view right)
{
    unsigned difference = static_cast<unsigned>(
        left.size() ^ right.size()
    );
    for (std::size_t index = 0; index != 256; ++index)
    {
        const auto a = index < left.size()
                           ? static_cast<unsigned char>(left[index])
                           : 0;
        const auto b = index < right.size()
                           ? static_cast<unsigned char>(right[index])
                           : 0;
        difference |= a ^ b;
    }
    return difference == 0;
}

/** @brief Consumes one uint64 varint without overflow or allocation.
 */
static bool takeRequestVarint(
    std::string_view& bytes, std::uint64_t& value
) noexcept
{
    value = 0;
    for (unsigned shift = 0; shift < 64; shift += 7)
    {
        if (bytes.empty())
            return false;
        const auto byte = static_cast<unsigned char>(bytes.front());
        bytes.remove_prefix(1);
        if (shift == 63 && byte > 1)
            return false;
        value |= std::uint64_t(byte & 127) << shift;
        if (!(byte & 128))
            return true;
    }
    return false;
}

/** @brief Bounds flat Request allocation before protobuf sees raw
 * bytes. Authentication and semantic validation still run after
 * decoding.
 */
bool validRequestWire(std::string_view bytes) noexcept
{
    unsigned seen = 0;
    std::size_t paths = 0;
    while (!bytes.empty())
    {
        std::uint64_t key = 0;
        if (!takeRequestVarint(bytes, key))
            return false;
        const auto field = key >> 3;
        const auto wire = key & 7;
        if (!field || field > 13)
            return false;
        const auto mask = 1U << field;
        if (field != 10 && (seen & mask))
            return false;
        seen |= mask;
        if (field == 1 || field == 3 || field == 8 || field == 12)
        {
            std::uint64_t value = 0;
            if (wire != 0 || !takeRequestVarint(bytes, value) ||
                (field == 8 && value > UINT32_MAX) ||
                (field == 12 && value > 1))
                return false;
            continue;
        }
        std::uint64_t length = 0;
        if (wire != 2 || !takeRequestVarint(bytes, length) ||
            length > bytes.size())
            return false;
        std::size_t limit = bytes.size();
        switch (field)
        {
        case 2:
        case 4:
            limit = 64;
            break;
        case 5:
            limit = 128;
            break;
        case 7:
            limit = 256;
            break;
        case 9:
        case 10:
        case 11:
            limit = 32;
            break;
        case 13:
            limit = 55;
            break;
        default:
            // Field6 is opaque: the existing frame limit bounds its
            // single allocation; do not parse its application
            // payload.
            break;
        }
        if (length > limit ||
            (field == 10 && ++paths > maxServiceHops))
            return false;
        bytes.remove_prefix(static_cast<std::size_t>(length));
    }
    return true;
}

std::optional<arena::rpc::Status> prepareClientRequestContext(
    arena::rpc::Request& request, const Options& options
)
{
    if (options.context && options.context->traceParent)
    {
        const auto parent = options.context->traceParent->view();
        request.set_traceparent(parent.data(), parent.size());
    }
    else
        request.clear_traceparent();
    const bool versioned = request.protocol_version() ||
                           !request.caller_service().empty() ||
                           !request.target_service().empty() ||
                           request.service_path_size() ||
                           (options.context &&
                            !options.context->servicePath.empty());
    if (!versioned)
        return std::nullopt;
    if (request.protocol_version() &&
        request.protocol_version() != protocolVersion)
        return arena::rpc::INCOMPATIBLE_VERSION;
    if (!validServiceIdentity(request.caller_service()) ||
        !validServiceIdentity(request.target_service()))
        return arena::rpc::INVALID_ARGUMENT;
    request.set_protocol_version(protocolVersion);
    if (options.context && !options.context->servicePath.empty())
    {
        request.clear_service_path();
        for (const auto& service : options.context->servicePath)
            request.add_service_path(service);
    }
    if (request.service_path().empty())
        request.add_service_path(request.caller_service());
    if (static_cast<std::size_t>(request.service_path_size()) >=
        maxServiceHops)
        return arena::rpc::CALL_CYCLE;
    std::set<std::string> visited;
    for (const auto& service : request.service_path())
    {
        if (!validServiceIdentity(service))
            return arena::rpc::INVALID_ARGUMENT;
        if (service == request.target_service() ||
            !visited.insert(service).second)
            return arena::rpc::CALL_CYCLE;
    }
    if (request.service_path(request.service_path_size() - 1) !=
        request.caller_service())
        return arena::rpc::INVALID_ARGUMENT;
    return std::nullopt;
}
std::optional<arena::rpc::Status> validateServerRequestIdentity(
    arena::rpc::Request& request, const Server::Config& config
)
{
    if (!request.request_id() ||
        !validCorrelation(request.correlation_id()) ||
        !validMethod(request.method()) ||
        request.idempotency_key().size() > 128 ||
        request.service_token().size() > 256 ||
        !std::all_of(
            request.idempotency_key().begin(),
            request.idempotency_key().end(),
            [](unsigned char c) { return c >= 32 && c <= 126; }
        ))
        return arena::rpc::INVALID_ARGUMENT;
    if (request.protocol_version() != protocolVersion)
        return arena::rpc::INCOMPATIBLE_VERSION;
    if (request.target_service() != config.service ||
        !validServiceIdentity(request.caller_service()))
        return arena::rpc::INVALID_ARGUMENT;
    const auto credential = config.callerTokens.find(
        request.caller_service()
    );
    if (credential == config.callerTokens.end() ||
        !secretEqual(request.service_token(), credential->second))
        return arena::rpc::UNAUTHENTICATED;
    eraseSecret(*request.mutable_service_token());
    if (request.service_path_size() < 1)
        return arena::rpc::INVALID_ARGUMENT;
    if (request.service_path_size() >=
        static_cast<int>(maxServiceHops))
        return arena::rpc::CALL_CYCLE;
    std::set<std::string> visited;
    for (const auto& node : request.service_path())
    {
        if (!validServiceIdentity(node))
            return arena::rpc::INVALID_ARGUMENT;
        if (node == config.service || !visited.insert(node).second)
            return arena::rpc::CALL_CYCLE;
    }
    if (request.service_path(request.service_path_size() - 1) !=
        request.caller_service())
        return arena::rpc::INVALID_ARGUMENT;
    return std::nullopt;
}

std::expected<Context, arena::rpc::Status> serverRequestContext(
    const arena::rpc::Request& request, const Server::Config& config
)
{
    std::optional<tracing::TraceParent> traceParent;
    const auto& wireParent = request.traceparent();
    if (!wireParent.empty())
    {
        traceParent = tracing::parseTraceParent(wireParent);
        if (!traceParent)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    }
    const auto
        now = std::chrono::duration_cast<std::chrono::milliseconds>(
                  std::chrono::system_clock::now().time_since_epoch()
        )
                  .count();
    if (now < 0 ||
        request.deadline_unix_ms() <= static_cast<std::uint64_t>(now))
        return std::unexpected(arena::rpc::DEADLINE_EXCEEDED);
    const auto remaining = std::min<std::uint64_t>(
        request.deadline_unix_ms() - now,
        config.maxBudget.count()
    );
    Context context{
        Clock::now() + std::chrono::milliseconds(remaining),
        request.correlation_id(),
        {},
        {},
        traceParent};
    context.servicePath.reserve(request.service_path_size() + 1);
    for (const auto& node : request.service_path())
        context.servicePath.push_back(node);
    context.servicePath.push_back(config.service);
    return context;
}

std::optional<arena::rpc::Status> setRequestDeadline(
    arena::rpc::Request& request, Clock::time_point deadline
)
{
    using namespace std::chrono;
    const auto admittedAt = Clock::now();
    if (deadline <= admittedAt)
        return arena::rpc::DEADLINE_EXCEEDED;
    const auto remaining = ceil<milliseconds>(deadline - admittedAt);
    const auto unixNow = duration_cast<milliseconds>(
                             system_clock::now().time_since_epoch()
    )
                             .count();
    if (unixNow < 0)
        return arena::rpc::INTERNAL;
    request.set_deadline_unix_ms(
        static_cast<std::uint64_t>(unixNow + remaining.count())
    );
    return std::nullopt;
}

std::expected<Clock::time_point, arena::rpc::Status>
prepareMultiplexClientRequest(
    arena::rpc::Request& request,
    const Options& options,
    const boost::asio::ip::tcp::endpoint& actualPeer,
    Clock::time_point admitted,
    std::uint64_t id,
    std::size_t maxPayloadBytes
)
{
    using namespace std::chrono;
    if ((options.endpoint && *options.endpoint != actualPeer) ||
        !id || options.timeout <= milliseconds::zero() ||
        options.timeout > seconds(30) ||
        !validMethod(request.method()) ||
        !validServiceIdentity(request.caller_service()) ||
        !validServiceIdentity(request.target_service()) ||
        request.idempotency_key().size() > 128 ||
        request.service_token().size() > 256 ||
        request.ByteSizeLong() > maxPayloadBytes)
        return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    if (const auto error = prepareClientRequestContext(
            request,
            options
        ))
        return std::unexpected(*error);
    auto deadline = admitted + options.timeout;
    if (options.context)
    {
        deadline = std::min(deadline, options.context->deadline);
        request.set_correlation_id(options.context->correlationId);
    }
    else if (request.correlation_id().empty())
        request.set_correlation_id("rpc-" + std::to_string(id));
    if (!validCorrelation(request.correlation_id()))
        return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    request.set_request_id(id);
    request.set_keep_alive(false);
    if (const auto error = setRequestDeadline(request, deadline))
        return std::unexpected(*error);
    if (request.ByteSizeLong() > maxPayloadBytes)
        return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    return deadline;
}
} // namespace arena::internal_rpc::detail
