#include "lobby/LobbyRpcHandlers.h"

#include <utility>

#include "lobby/LobbyService.h"
#include "security/SecureErase.h"

namespace service::lobby
{
namespace
{
arena::internal_rpc::Server::Handler makeExecuteHandler(
    std::weak_ptr<LobbyService> weakService,
    bool inputOnly,
    std::shared_ptr<const arena::logging::PlayerHasher> playerHasher
)
{
    using Server = arena::internal_rpc::Server;
    return [weakService,
            inputOnly,
            playerHasher = std::move(playerHasher
            )](auto request, auto context, auto complete)
    {
        if (request.caller_service() != "gateway")
        {
            arena::security::eraseSecret(*request.mutable_payload());
            arena::rpc::Response denied;
            denied.set_status(arena::rpc::UNAUTHENTICATED);
            complete(std::move(denied));
            return Server::Cancellation{};
        }
        arena::lobby::ExecuteRequest typed;
        const bool decoded = typed.ParseFromString(request.payload());
        arena::security::eraseSecret(*request.mutable_payload());
        auto owner = weakService.lock();
        const bool allowed = decoded &&
                             (!inputOnly ||
                              (typed.has_message() &&
                               typed.message().has_room_input_request(
                               )));
        if (!allowed || !owner)
        {
            if (typed.has_message() &&
                typed.message().has_login_request())
                arena::security::eraseSecret(
                    *typed.mutable_message()
                         ->mutable_login_request()
                         ->mutable_credential()
                );
            arena::rpc::Response result;
            result.set_status(
                allowed ? arena::rpc::UNAVAILABLE
                        : arena::rpc::INVALID_ARGUMENT
            );
            complete(std::move(result));
            return Server::Cancellation{};
        }
        auto accepted = owner->execute(
            std::move(typed),
            std::move(context),
            [complete, playerHasher](auto result)
            {
                arena::rpc::Response response;
                std::optional<arena::logging::PlayerHash> playerHash;
                if (!result)
                    response.set_status(result.error());
                else
                {
                    arena::lobby::ExecuteReply reply;
                    reply = std::move(*result);
                    // Only a successful reply carrying the committed
                    // session binding may contribute a player
                    // pseudonym.
                    if (playerHasher && reply.has_session() &&
                        !reply.message().has_error() &&
                        (!reply.message().has_login_response() ||
                         reply.message().login_response().accepted()))
                        if (auto hash = playerHasher->hash(
                                reply.session().player_id()
                            ))
                            playerHash = *hash;
                    auto* payload = response.mutable_payload();
                    payload->resize(reply.ByteSizeLong());
                    if (payload->size() >
                            arena::internal_rpc::Client::maxFrame ||
                        !reply.SerializeToArray(
                            payload->data(),
                            static_cast<int>(payload->size())
                        ))
                    {
                        arena::security::eraseSecret(*payload);
                        response.set_status(arena::rpc::INTERNAL);
                    }
                }
                complete(Server::Reply{
                    std::move(response),
                    std::move(playerHash)});
            }
        );
        if (accepted)
            return std::move(*accepted);
        arena::rpc::Response result;
        result.set_status(accepted.error());
        complete(std::move(result));
        return Server::Cancellation{};
    };
}
} // namespace

arena::internal_rpc::Server::Handler makeLobbyExecuteHandler(
    std::weak_ptr<LobbyService> service,
    std::shared_ptr<const arena::logging::PlayerHasher> playerHasher
)
{
    return makeExecuteHandler(
        std::move(service),
        false,
        std::move(playerHasher)
    );
}
arena::internal_rpc::Server::Handler
makeLobbyRoomInputHandler(std::weak_ptr<LobbyService> service)
{
    return makeExecuteHandler(std::move(service), true, {});
}
} // namespace service::lobby
