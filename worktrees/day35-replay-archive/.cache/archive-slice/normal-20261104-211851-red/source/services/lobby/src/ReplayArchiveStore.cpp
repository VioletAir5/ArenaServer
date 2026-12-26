#include "lobby/ReplayArchiveStore.h"
namespace service::lobby
{
struct ReplayArchiveStore::Identity
{
};
struct ReplayArchiveStore::State
{
};
ReplayArchiveStore::Receipt::Receipt(
    std::shared_ptr<const Identity> identity,
    std::shared_ptr<const Pack> pack
)
    : m_identity(std::move(identity))
    , m_pack(std::move(pack))
{
}
const ReplayArchiveStore::Pack&
ReplayArchiveStore::Receipt::pack() const noexcept
{
    return *m_pack;
}
ReplayArchiveStore::ReplayArchiveStore(
    boost::asio::any_io_executor, Config
)
    : m_state(std::make_shared<State>())
{
}
ReplayArchiveStore::~ReplayArchiveStore() noexcept = default;
std::expected<void, ReplayArchiveStore::Error>
ReplayArchiveStore::write(std::vector<Group>, WriteCompletion)
{
    return std::unexpected(Error::Unavailable);
}
std::expected<void, ReplayArchiveStore::Error>
ReplayArchiveStore::read(std::string, ReadCompletion)
{
    return std::unexpected(Error::Unavailable);
}
bool ReplayArchiveStore::owns(const Receipt&) const noexcept
{
    return false;
}
void ReplayArchiveStore::stop() noexcept
{
}
ReplayArchiveStore::Stats ReplayArchiveStore::stats() const noexcept
{
    return {};
}
} // namespace service::lobby