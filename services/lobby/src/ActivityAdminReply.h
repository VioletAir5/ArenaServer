/** @file
 * @brief Serializes the private activity management response.
 */
#pragma once

#include "activity_admin.pb.h"
#include "rpc.pb.h"

namespace service::lobby
{
/** @brief Encodes an optional activity window and its associated
 * publication. */
arena::rpc::Response activityReply(
    arena::rpc::Status code,
    std::uint64_t epoch = 0,
    std::uint64_t version = 0,
    bool replayed = false,
    const arena::lobby::activity::Window* active = nullptr
);
} // namespace service::lobby
