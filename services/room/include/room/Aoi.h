/** @file
 * @brief Uniform-grid interest queries and bounded, owning broadcast
 * batches.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <unordered_map>
#include <vector>

namespace service::room
{
using AoiId = std::uint64_t;

struct AoiPoint
{
    std::int32_t x, y;
    bool operator==(const AoiPoint&) const = default;
};

struct AoiIdentity
{
    AoiId id;
    std::uint64_t generation;
    bool operator==(const AoiIdentity&) const = default;
};

struct AoiEntity
{
    AoiIdentity identity;
    AoiPoint position;
    bool operator==(const AoiEntity&) const = default;
};

/** @brief Owns spatial entities on one room tick thread. Queries
 * return Entity-ID-ordered owning values and do not invoke callbacks.
 */
class AoiIndex final
{
public:
    AoiIndex(std::uint32_t cellSize, std::size_t maxEntities);
    AoiIndex(const AoiIndex&) = delete;
    AoiIndex& operator=(const AoiIndex&) = delete;

    std::optional<AoiIdentity> insert(AoiId, AoiPoint);
    bool move(AoiIdentity, AoiPoint);
    bool erase(AoiIdentity);
    std::optional<AoiEntity> find(AoiId) const;

    /** @brief Replaces output with points in the inclusive Euclidean
     * radius. An optional observer ID is excluded.
     */
    void query(
        AoiPoint center,
        std::uint32_t radius,
        std::vector<AoiEntity>& output,
        AoiId exclude = 0
    ) const;

private:
    struct Cell
    {
        std::int64_t x, y;
        bool operator==(const Cell&) const = default;
    };
    struct CellHash
    {
        std::size_t operator()(Cell) const noexcept;
    };
    struct Entry
    {
        AoiEntity entity;
        Cell cell;
        std::size_t slot;
    };

    Cell cellAt(std::int64_t, std::int64_t) const noexcept;
    std::size_t addToCell(Cell, Entry&);
    void removeFromCell(const Entry&);

    /// Number of coordinates on each side of a cell.
    const std::uint32_t m_cellSize;
    /// Bounded count also limits the number of live cells.
    const std::size_t m_maxEntities;
    /// Room-local identity fence allocated on each successful insert.
    std::uint64_t m_generation{0};
    /// Each entity stores its reverse slot for constant-time removal.
    std::unordered_map<AoiId, Entry> m_entities;
    /// Entity nodes remain stable across rehash. Erase unlinks the
    /// cell first.
    std::unordered_map<Cell, std::vector<Entry*>, CellHash> m_cells;
};

enum class AoiChangeKind : std::uint8_t
{
    Enter,
    Update,
    Leave
};

struct AoiChange
{
    AoiChangeKind kind;
    AoiEntity entity;
    bool operator==(const AoiChange&) const = default;
};

/** @brief Diffs two ascending, ID-unique query results. Replacing a
 * generation generates its old Leave before the new Enter.
 */
std::vector<AoiChange> aoiChanges(
    std::span<const AoiEntity> before,
    std::span<const AoiEntity> after
);

struct AoiEvent
{
    AoiIdentity observer;
    AoiChange change;
};

/** @brief Owns one tick of admitted broadcasts. A budget denial
 * leaves the observer's entire batch unapplied by the caller.
 */
class AoiOutbox final
{
public:
    /// Budget for numeric fields in a fixed-width event, excluding
    /// framing.
    static constexpr std::size_t accountedBytes = 41;
    AoiOutbox(
        std::size_t maxEvents,
        std::size_t maxBytes,
        std::size_t maxEventsPerObserver
    );

    bool append(AoiIdentity observer, std::span<const AoiChange>);
    /** @brief Returns owning events for live observer generations and
     * resets the tick budget for the next batch.
     */
    std::vector<AoiEvent> drain(const AoiIndex& index);

private:
    /// Combined event-count and logical-payload budget.
    const std::size_t m_capacity;
    /// Per-observer count within this tick.
    const std::size_t m_maxEventsPerObserver;
    /// Generations are unique within the owning index.
    std::unordered_map<std::uint64_t, std::size_t> m_observerCounts;
    /// Owning event copies are safe through subsequent entity
    /// mutations.
    std::vector<AoiEvent> m_events;
};
} // namespace service::room
