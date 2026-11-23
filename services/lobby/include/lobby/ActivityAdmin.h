/** @file
 * @brief Private Lobby listener for approved and audited activity
 * commands.
 */
#pragma once

#include <chrono>
#include <filesystem>
#include <memory>
#include <string>
#include <string_view>

#include "rpc/Server.h"

namespace service::lobby
{
class ActivityAdmin;

/** @brief Owns the loopback management listener and its durable
 * command owner. */
class ActivityAdminServer final
{
public:
    struct Config
    {
        /// Zero requests an ephemeral loopback port.
        std::uint16_t port{0};
        /// Separate private journal under the Lobby state directory.
        std::filesystem::path directory;
        /// Secrets for the operator and the independent approver.
        std::string operatorToken, approverToken;
        /// Optional native RPC diagnostics for transport-level
        /// rejections.
        std::shared_ptr<arena::logging::StructuredLog> diagnostics{};
    };

    static constexpr std::string_view operatorId = "gm-operator";
    static constexpr std::string_view approverId = "gm-approver";
    static constexpr std::string_view serviceId = "lobby-gm";

    ActivityAdminServer(boost::asio::any_io_executor, Config);
    ~ActivityAdminServer() noexcept;

    std::uint16_t port() const noexcept;
    /** @brief Fences new commands and drains accepted durable work.
     */
    void stop(std::chrono::milliseconds grace = {});
    /** @brief True after the listener and journal close. Keep the
     * executor running until then. */
    bool stopped() const noexcept;

private:
    /// Shared by accepted journal callbacks until physical
    /// completion.
    std::shared_ptr<ActivityAdmin> m_owner;
    /// Outlives every admitted socket and handler.
    std::unique_ptr<arena::internal_rpc::Server> m_server;
};
} // namespace service::lobby
