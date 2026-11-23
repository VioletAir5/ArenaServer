#include "room/Aoi.h"

#include <algorithm>
#include <functional>
#include <limits>
#include <stdexcept>

namespace service::room
{
namespace
{
std::int64_t floorDivide(std::int64_t value, std::uint32_t divisor)
{
    const auto signedDivisor = static_cast<std::int64_t>(divisor);
    const auto quotient = value / signedDivisor;
    return quotient - (value % signedDivisor < 0);
}

bool inside(AoiPoint center, AoiPoint position, std::uint32_t radius)
{
    const auto distance = [](std::int32_t a, std::int32_t b)
    {
        const auto diff = static_cast<std::int64_t>(a) - b;
        return static_cast<std::uint64_t>(diff < 0 ? -diff : diff);
    };
    const auto x = distance(center.x, position.x);
    const auto y = distance(center.y, position.y);
    const auto r = static_cast<std::uint64_t>(radius);
    // Subtract a checked square to avoid overflowing a sum of
    // squares.
    return x <= r && y <= r && x * x <= r * r - y * y;
}
} // namespace

AoiIndex::AoiIndex(std::uint32_t cellSize, std::size_t maxEntities)
    : m_cellSize(cellSize)
    , m_maxEntities(maxEntities)
{
    if (!cellSize || !maxEntities)
        throw std::invalid_argument("AOI capacities must be positive"
        );
}

std::size_t AoiIndex::CellHash::operator()(Cell cell) const noexcept
{
    const auto x = std::hash<std::int64_t>{}(cell.x);
    const auto y = std::hash<std::int64_t>{}(cell.y);
    return x ^ (y + 0x9e3779b9 + (x << 6) + (x >> 2));
}

AoiIndex::Cell
AoiIndex::cellAt(std::int64_t x, std::int64_t y) const noexcept
{
    return {floorDivide(x, m_cellSize), floorDivide(y, m_cellSize)};
}

std::size_t AoiIndex::addToCell(Cell cell, AoiId id)
{
    const auto [position, inserted] = m_cells.try_emplace(cell);
    auto& ids = position->second;
    try
    {
        ids.push_back(id);
    }
    catch (...)
    {
        if (inserted)
            m_cells.erase(position);
        throw;
    }
    return ids.size() - 1;
}

void AoiIndex::removeFromCell(const Entry& entry)
{
    const auto bucket = m_cells.find(entry.cell);
    auto& ids = bucket->second;
    if (entry.slot != ids.size() - 1)
    {
        const auto replacement = ids.back();
        ids[entry.slot] = replacement;
        m_entities.find(replacement)->second.slot = entry.slot;
    }
    ids.pop_back();
    if (ids.empty())
        m_cells.erase(bucket);
}

std::optional<AoiIdentity> AoiIndex::insert(AoiId id, AoiPoint point)
{
    if (!id || m_entities.size() == m_maxEntities ||
        m_generation == std::numeric_limits<std::uint64_t>::max())
        return std::nullopt;
    const AoiIdentity identity{id, m_generation + 1};
    const auto cell = cellAt(point.x, point.y);
    const auto [position, inserted] = m_entities.try_emplace(
        id,
        Entry{{identity, point}, cell, 0}
    );
    if (!inserted)
        return std::nullopt;
    try
    {
        position->second.slot = addToCell(cell, id);
    }
    catch (...)
    {
        m_entities.erase(position);
        throw;
    }
    ++m_generation;
    return identity;
}

bool AoiIndex::move(AoiIdentity identity, AoiPoint point)
{
    const auto found = m_entities.find(identity.id);
    if (found == m_entities.end() ||
        found->second.entity.identity != identity)
        return false;
    auto& entry = found->second;
    const auto next = cellAt(point.x, point.y);
    if (next != entry.cell)
    {
        // Reserve the new slot before removing the old one.
        const auto slot = addToCell(next, identity.id);
        removeFromCell(entry);
        entry.cell = next;
        entry.slot = slot;
    }
    entry.entity.position = point;
    return true;
}

bool AoiIndex::erase(AoiIdentity identity)
{
    const auto found = m_entities.find(identity.id);
    if (found == m_entities.end() ||
        found->second.entity.identity != identity)
        return false;
    removeFromCell(found->second);
    m_entities.erase(found);
    return true;
}

std::optional<AoiEntity> AoiIndex::find(AoiId id) const
{
    const auto found = m_entities.find(id);
    if (found == m_entities.end())
        return std::nullopt;
    return found->second.entity;
}

void AoiIndex::query(
    AoiPoint center,
    std::uint32_t radius,
    std::vector<AoiEntity>& output,
    AoiId exclude
) const
{
    output.clear();
    const auto x = static_cast<std::int64_t>(center.x);
    const auto y = static_cast<std::int64_t>(center.y);
    const Cell low = cellAt(x - radius, y - radius);
    const Cell high = cellAt(x + radius, y + radius);
    const auto width = static_cast<std::uint64_t>(high.x - low.x + 1);
    const auto height = static_cast<std::uint64_t>(
        high.y - low.y + 1
    );
    const auto visit = [&](const std::vector<AoiId>& ids)
    {
        for (const auto id : ids)
        {
            const auto& entity = m_entities.find(id)->second.entity;
            if (id != exclude &&
                inside(center, entity.position, radius))
                output.push_back(entity);
        }
    };
    // A very large radius in a sparse map should not walk empty
    // coordinates.
    if (width <= m_cells.size() / height)
    {
        for (auto cx = low.x; cx <= high.x; ++cx)
            for (auto cy = low.y; cy <= high.y; ++cy)
                if (const auto found = m_cells.find({cx, cy});
                    found != m_cells.end())
                    visit(found->second);
    }
    else
    {
        for (const auto& [cell, ids] : m_cells)
            if (cell.x >= low.x && cell.x <= high.x &&
                cell.y >= low.y && cell.y <= high.y)
                visit(ids);
    }
    std::sort(
        output.begin(),
        output.end(),
        [](const auto& a, const auto& b)
        { return a.identity.id < b.identity.id; }
    );
}

std::vector<AoiChange> aoiChanges(
    std::span<const AoiEntity> before,
    std::span<const AoiEntity> after
)
{
    std::vector<AoiChange> changes;
    auto old = before.begin();
    auto next = after.begin();
    while (old != before.end() || next != after.end())
    {
        if (next == after.end() ||
            (old != before.end() &&
             old->identity.id < next->identity.id))
            changes.push_back({AoiChangeKind::Leave, *old++});
        else if (old == before.end() || next->identity.id < old->identity.id)
            changes.push_back({AoiChangeKind::Enter, *next++});
        else
        {
            if (old->identity.generation != next->identity.generation)
            {
                changes.push_back({AoiChangeKind::Leave, *old});
                changes.push_back({AoiChangeKind::Enter, *next});
            }
            else if (old->position != next->position)
                changes.push_back({AoiChangeKind::Update, *next});
            ++old;
            ++next;
        }
    }
    return changes;
}

AoiOutbox::AoiOutbox(
    std::size_t maxEvents,
    std::size_t maxBytes,
    std::size_t maxEventsPerObserver
)
    : m_capacity(std::min(maxEvents, maxBytes / accountedBytes))
    , m_maxEventsPerObserver(maxEventsPerObserver)
{
    m_events.reserve(m_capacity);
}

bool AoiOutbox::append(
    AoiIdentity observer, std::span<const AoiChange> changes
)
{
    if (changes.empty())
        return true;
    if (!observer.id || !observer.generation ||
        changes.size() > m_capacity - m_events.size())
        return false;
    const auto known = m_observerCounts.find(observer.generation);
    const auto count = known == m_observerCounts.end()
                           ? 0
                           : known->second;
    if (changes.size() > m_maxEventsPerObserver - count)
        return false;

    // Finish potentially throwing allocations before publishing any
    // event.
    m_observerCounts[observer.generation] = count + changes.size();
    for (const auto& change : changes)
        m_events.push_back({observer, change});
    return true;
}

std::vector<AoiEvent> AoiOutbox::drain(const AoiIndex& index)
{
    std::erase_if(
        m_events,
        [&](const auto& event)
        {
            const auto current = index.find(event.observer.id);
            return !current || current->identity != event.observer;
        }
    );
    std::vector<AoiEvent> values(m_events.begin(), m_events.end());
    m_events.clear();
    m_observerCounts.clear();
    return values;
}
} // namespace service::room
