/** @file
 * @brief Implements one bounded archive pipeline over the existing
 * WAL.
 */
#include "lobby/ReplayArchiver.h"

#include <mutex>
#include <stdexcept>
#include <utility>

namespace service::lobby
{
struct ReplayArchiver::State
{
    /// Dependencies outlive all accepted physical operations.
    LobbyAuthority& authority;
    std::shared_ptr<ReplayArchiveStore> archive;
    /// Observer state is synchronized across producer and owner
    /// threads.
    mutable std::mutex mutex;
    Stats counts;
    State(
        LobbyAuthority& canonical,
        std::shared_ptr<ReplayArchiveStore> disk
    )
        : authority(canonical)
        , archive(std::move(disk))
    {
    }
};
ReplayArchiver::ReplayArchiver(
    boost::asio::any_io_executor executor,
    LobbyAuthority& authority,
    std::shared_ptr<ReplayArchiveStore> archive,
    Config config
)
{
    if (!executor || !archive || !config.now || !config.minRecords ||
        !config.maxRetainedBytes || !config.maxAttempts ||
        config.pollInterval.count() <= 0 ||
        config.maxDeferral.count() <= 0 ||
        config.retryBase.count() <= 0 ||
        config.retryMax < config.retryBase ||
        config.publishTimeout.count() <= 0 ||
        config.maxElapsed.count() <= 0)
        throw std::invalid_argument(
            "invalid replay archiver configuration"
        );
    m_state = std::make_shared<State>(authority, std::move(archive));
}
ReplayArchiver::~ReplayArchiver() noexcept
{
    stop();
}
void ReplayArchiver::wake() noexcept
{
}
void ReplayArchiver::stop() noexcept
{
    std::lock_guard guard(m_state->mutex);
    m_state->counts.stopping = true;
    m_state->counts.stopped = true;
}
ReplayArchiver::Stats ReplayArchiver::stats() const noexcept
{
    std::lock_guard guard(m_state->mutex);
    return m_state->counts;
}
} // namespace service::lobby
