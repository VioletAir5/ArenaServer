#include "lobby/ReplayArchiveView.h"
namespace service::lobby
{
struct ReplayArchiveView::Data
{
};
struct ReplayArchiveViewReader::State
{
    bool stopped{false};
};
ReplayArchiveView::ReplayArchiveView(std::shared_ptr<const Data> data)
    : m_data(std::move(data))
{
}
bool ReplayArchiveView::matches(
    const AtomicJournal::Snapshot&
) const noexcept
{
    return false;
}
std::size_t ReplayArchiveView::packs() const noexcept
{
    return 0;
}
std::size_t ReplayArchiveView::groups() const noexcept
{
    return 0;
}
ReplayArchiveViewReader::ReplayArchiveViewReader(
    ReplayArchiveStore&, Limits
)
    : m_state(std::make_shared<State>())
{
}
ReplayArchiveViewReader::ReplayArchiveViewReader(
    ReplayArchiveStore& store
)
    : ReplayArchiveViewReader(store, Limits{})
{
}
ReplayArchiveViewReader::~ReplayArchiveViewReader() noexcept =
    default;
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::validate(
    const AtomicJournal::Snapshot&, ViewCompletion
)
{
    return std::unexpected(ReplayArchiveErrorCode::Unavailable);
}
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::inspect(
    std::shared_ptr<const AtomicJournal::Snapshot>,
    std::shared_ptr<const ReplayArchiveView>,
    ReplayArchiveReadLimits,
    InspectCompletion
)
{
    return std::unexpected(ReplayArchiveErrorCode::Unavailable);
}
ReplayArchiveViewReader::Admission ReplayArchiveViewReader::assemble(
    std::shared_ptr<const AtomicJournal::Snapshot>,
    std::shared_ptr<const ReplayArchiveView>,
    ReplayArchiveReadLimits,
    AssembleCompletion
)
{
    return std::unexpected(ReplayArchiveErrorCode::Unavailable);
}
void ReplayArchiveViewReader::stop() noexcept
{
    m_state->stopped = true;
}
ReplayArchiveViewReader::Stats
ReplayArchiveViewReader::stats() const noexcept
{
    Stats value;
    value.accepting = !m_state->stopped;
    value.closed = m_state->stopped;
    return value;
}
} // namespace service::lobby