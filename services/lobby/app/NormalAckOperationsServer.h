/** @file
 * @brief Owns the opt-in, one-peer private NORMAL observation
 * listener and separate HOT scalar status.
 */
#pragma once

#include <array>
#include <chrono>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <string_view>

#include "NormalAckOperations.h"

namespace service::lobby::app
{
/** @brief Holds finite immutable startup values without a report
 * copy. */
struct NormalAckOperationsConfig
{
    /// Includes the four-byte RPC length prefix; public business
    /// limits differ.
    static constexpr std::size_t wireFrameBytes = 17 * 1024;
    /// Exact source/run/process binding validated before listener
    /// construction.
    NormalAckBinding binding;
    /// Canonical private directory, including room for the
    /// terminating zero.
    std::array<char, 4097> reportDirectory{};
    std::uint16_t directoryLength{0};
    /// Zero requests one ephemeral loopback port.
    std::uint16_t port{0};
    std::string_view directory() const noexcept;
};

/** @brief Parses enabled-only private startup configuration before
 * resources.
 * @return No value when ARENA_NORMAL_ACK_CAPTURE is absent or zero.
 * @throws std::invalid_argument Names the invalid setting without its
 * value.
 */
std::optional<NormalAckOperationsConfig> normalAckOperationsConfig();

/** @brief Serves NORMAL arm/status/stop and closed HOT status under
 * the existing operations credential.
 *
 * The application pumps the executor through stats().stopped. The
 * dedicated native Server owns at most one physical peer and one
 * physical job. A separate credit-last command lease also spans the
 * actual Service callback and response retirement. No report,
 * observer thread, generic operation interface or retry queue is
 * owned here. Wire limits alone do not prove a protobuf heap bound.
 */
class NormalAckOperationsServer final
{
public:
    NormalAckOperationsServer(
        boost::asio::any_io_executor,
        NormalAckOperationsConfig,
        std::weak_ptr<LobbyService>,
        std::string operationsToken
    );
    ~NormalAckOperationsServer() noexcept;
    NormalAckOperationsServer(const NormalAckOperationsServer&) =
        delete;
    NormalAckOperationsServer&
    operator=(const NormalAckOperationsServer&) = delete;

    /** @brief Returns the actual bound private loopback port. */
    std::uint16_t port() const noexcept;
    /** @brief Includes canceled callbacks and response transport
     * tails. */
    arena::internal_rpc::Server::Stats stats() const noexcept;
    /** @brief Reports the application command loan, not Service
     * readiness. */
    bool commandPending() const noexcept;
    /** @brief Fences only this listener; NORMAL stop never calls this
     * method. */
    void stop(
        std::chrono::milliseconds grace =
            std::chrono::milliseconds::zero()
    );
    /** @brief Borrows fixed startup values through final post-drain
     * writing. */
    const NormalAckOperationsConfig& config() const noexcept;

private:
    struct Gate;
    /// Scalar gate owns no callback, listener or Service.
    std::shared_ptr<Gate> m_gate;
    const NormalAckOperationsConfig m_config;
    /// Explicit owner; handler captures never retain this wrapper.
    std::unique_ptr<arena::internal_rpc::Server> m_server;
};
} // namespace service::lobby::app
