/** @file
 * @brief Moves bounded ACK-committed replay prefixes to durable
 * packs.
 */
#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>

#include <boost/asio/any_io_executor.hpp>

#include "lobby/LobbyAuthority.h"
#include "lobby/ReplayArchiveStore.h"

namespace service::lobby
{
/** @brief Owns one archive write/publication pipeline and its retry
 * budget.
 *
 * Files are synced before their exact source keys can be removed by
 * the Authority WAL. Only one unpublished pack is retained. This
 * component never deletes pack files or owns another journal writer.
 * Keep its executor pumping until stopped; keep the Authority alive
 * through stopped, then stop its dependencies.
 */
class ReplayArchiver final
{
    struct State;

public:
    struct Config
    {
        /// Format bounds, per-room work and the fair selection
        /// cursor.
        RoomMigration::ArchiveBudget batch;
        /// Small prefixes are flushed after maxDeferral even below
        /// this count.
        std::size_t minRecords{1024};
        /// Caller retention budget for one selection or durable
        /// receipt.
        std::size_t maxRetainedBytes{4 * 1024 * 1024};
        /// Idle scans are bounded; acknowledged packs may continue
        /// immediately.
        std::chrono::milliseconds pollInterval{50}, maxDeferral{500};
        /// Retry deadlines use the same clock as the supplied
        /// Authority.
        std::function<LobbyAuthority::Clock::time_point()> now{
            LobbyAuthority::Clock::now};
        /// Publication retries have finite attempts, elapsed time and
        /// jitter.
        std::size_t maxAttempts{8};
        std::chrono::milliseconds retryBase{5}, retryMax{250};
        std::chrono::milliseconds publishTimeout{1000},
            maxElapsed{2000};
    };
    struct Stats
    {
        /// Exact source and successfully published archive work.
        /// Immutable selection attempts and visited room slices.
        std::uint64_t scans{0}, visitedRooms{0};
        std::uint64_t selectedRecords{0}, writtenPacks{0},
            publishedGroups{0};
        /// Failed admission, stale selections and bounded retry
        /// observations.
        std::uint64_t rejected{0}, staleGroups{0}, retries{0},
            blockedVisits{0};
        /// Physical pipeline and retained selection/receipt memory.
        std::size_t pending{0}, pendingBytes{0};
        /// Failure fences new work; stopped requires physical owner
        /// delivery.
        bool failed{false}, stopping{false}, stopped{false};
    };
    /** @brief Starts a bounded owner pipeline sharing the existing
     * Authority.
     * @param[in] executor Executor pumped until stats().stopped.
     * @param[in] authority Borrowed sole WAL publisher, alive through
     * stopped.
     * @param[in] archive Same Store instance configured on the
     * Authority.
     * @param[in] config Selection, retention and retry bounds.
     */
    ReplayArchiver(
        boost::asio::any_io_executor executor,
        LobbyAuthority& authority,
        std::shared_ptr<ReplayArchiveStore> archive,
        Config config
    );
    ~ReplayArchiver() noexcept;
    ReplayArchiver(const ReplayArchiver&) = delete;
    ReplayArchiver& operator=(const ReplayArchiver&) = delete;
    /** @brief Coalesces a nonblocking scan request from any thread.
     */
    void wake() noexcept;
    /** @brief Fences admission and drains already accepted physical
     * work. */
    void stop() noexcept;
    /** @brief Reads synchronized accounting without disk or
     * simulation work. */
    Stats stats() const noexcept;

private:
    /// Owner waits and physical callbacks retain state, never this
    /// wrapper.
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby
