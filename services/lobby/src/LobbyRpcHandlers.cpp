#include "lobby/LobbyRpcHandlers.h"

#include <utility>

#include "lobby/LobbyService.h"
#include "security/SecureErase.h"

namespace service::lobby
{
arena::internal_rpc::Server::Handler
makeLobbyExecuteHandler(std::weak_ptr<LobbyService> weakService)
{
    using Server = arena::internal_rpc::Server;
    return [weakService](auto request, auto context, auto complete)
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
        if (!decoded || !owner)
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
                decoded ? arena::rpc::UNAVAILABLE
                        : arena::rpc::INVALID_ARGUMENT
            );
            complete(std::move(result));
            return Server::Cancellation{};
        }
        auto accepted = owner->execute(
            std::move(typed),
            std::move(context),
            [complete](auto result)
            {
                arena::rpc::Response response;
                if (!result)
                    response.set_status(result.error());
                else
                {
                    arena::lobby::ExecuteReply reply;
                    reply = std::move(*result);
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
                complete(std::move(response));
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
} // namespace service::lobby
