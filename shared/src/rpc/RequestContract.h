/** @file
 * @brief Declares request qualification shared by native RPC
 * transports.
 */
#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <optional>
#include <string_view>

#include "rpc/Server.h"

namespace arena::internal_rpc::detail
{
bool validServiceIdentity(std::string_view text);
bool validCorrelation(std::string_view text);
bool validMethod(std::string_view text);

/** @brief Bounds flat Request fields before protobuf allocates them.
 */
bool validRequestWire(std::string_view bytes) noexcept;

/** @brief Validates identity, credential and path before job
 * admission. Erases the token once its credential check succeeds.
 */
std::optional<arena::rpc::Status> validateServerRequestIdentity(
    arena::rpc::Request& request, const Server::Config& config
);

/** @brief Converts the parent's absolute wire deadline once and
 * appends the authenticated target to the service path.
 */
std::expected<Context, arena::rpc::Status> serverRequestContext(
    const arena::rpc::Request& request, const Server::Config& config
);

/** @brief Copies the parent's validated path and trace to the
 * request.
 */
std::optional<arena::rpc::Status> prepareClientRequestContext(
    arena::rpc::Request& request, const Options& options
);

/** @brief Encodes the remaining portion of one monotonic deadline. */
std::optional<arena::rpc::Status> setRequestDeadline(
    arena::rpc::Request& request,
    std::chrono::steady_clock::time_point deadline
);

/** @brief Qualifies one multiplex call and returns its original local
 * deadline. */
std::expected<
    std::chrono::steady_clock::time_point,
    arena::rpc::Status>
prepareMultiplexClientRequest(
    arena::rpc::Request& request,
    const Options& options,
    const boost::asio::ip::tcp::endpoint& actualPeer,
    std::chrono::steady_clock::time_point admitted,
    std::uint64_t id,
    std::size_t maxPayloadBytes
);
} // namespace arena::internal_rpc::detail
