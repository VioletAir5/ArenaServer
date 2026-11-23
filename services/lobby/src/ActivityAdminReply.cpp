/** @file
 * @brief Emits only the declared result on success.
 */
#include "ActivityAdminReply.h"

namespace service::lobby
{
arena::rpc::Response activityReply(
    arena::rpc::Status code,
    std::uint64_t epoch,
    std::uint64_t version,
    bool replayed,
    const arena::lobby::activity::Window* active
)
{
    arena::rpc::Response response;
    response.set_status(code);
    if (code == arena::rpc::OK)
    {
        arena::lobby::activity::Result payload;
        payload.set_epoch(epoch);
        payload.set_version(version);
        payload.set_replayed(replayed);
        if (active)
            *payload.mutable_active() = *active;
        response.set_payload(payload.SerializeAsString());
    }
    return response;
}
} // namespace service::lobby
