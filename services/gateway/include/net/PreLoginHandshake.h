/** @file
 * @brief Configures the public pre-login routes for the Arena
 * protocol.
 */
#pragma once

#include "net/ArenaProtocol.h"

namespace service::gateway
{
std::shared_ptr<const MessageRegistry> defaultMessageRegistry();

/** @brief Creates an Arena protocol with public Ping and configured
 * Login routes. */
ConnectionHandler makePreLoginHandshakeHandler(
    ConnectionContext::Ptr,
    std::shared_ptr<const MessageRegistry> registry = {},
    PacketPolicyFactory policies = {},
    RequestAdmission admission = {},
    std::size_t maxPendingRequests =
        RequestDispatcher::kMaxPendingRequests,
    std::shared_ptr<RoomInputLog> inputLog = {},
    std::shared_ptr<arena::logging::StructuredLog> diagnostics = {},
    std::shared_ptr<arena::tracing::Tracer> tracer = {}
);
} // namespace service::gateway
