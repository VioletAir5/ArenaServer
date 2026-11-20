/** @file
 * @brief Adapts the Lobby application service to its RPC route.
 */
#pragma once

#include <memory>

#include "rpc/Server.h"

namespace service::lobby
{
class LobbyService;

/** @brief Builds the typed execute handler. The service publishes its
 * durable result before the handler completes the RPC.
 */
arena::internal_rpc::Server::Handler makeLobbyExecuteHandler(
    std::weak_ptr<LobbyService> service,
    std::shared_ptr<const arena::logging::PlayerHasher> playerHasher =
        {}
);

/** @brief Uses the same decoder and durable handler, accepting only
 * typed RoomInput messages on the private transport.
 */
arena::internal_rpc::Server::Handler
makeLobbyRoomInputHandler(std::weak_ptr<LobbyService> service);
} // namespace service::lobby
