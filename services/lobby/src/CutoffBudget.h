/** @file CutoffBudget.h
 * @brief Tracks exact candidate mutation charges before automatic
 * admission.
 */
#pragma once

#include <limits>
#include <map>
#include <new>
#include <stdexcept>
#include <string_view>

#include "lobby/RoomMigration.h"

namespace service::lobby::detail
{
/** @brief Reserves room-local replacements against both actual WAL
 * bounds. */
class CutoffBudget final
{
public:
    /** @brief Seeds once from the complete encoded, uncommitted
     * overlay. */
    CutoffBudget(
        const std::vector<AtomicJournal::Mutation>& seed,
        std::size_t journalLimit,
        std::size_t directoryLimit = 4 * 1024 * 1024
    )
        : m_journalLimit(journalLimit)
        , m_directoryLimit(directoryLimit)
    {
        // Do not reject an oversized existing overlay here: the
        // original final admission guard runs after cancellation
        // checks. Only new automatic admissions are constrained
        // during this private preview.
        for (const auto& mutation : seed)
        {
            if (!m_values
                     .emplace(
                         mutation.key,
                         mutation.value ? mutation.value->size() : 0
                     )
                     .second)
                throw std::invalid_argument(
                    "duplicate cutoff budget seed key"
                );
            if (!add(
                    m_journalBytes,
                    mutation.key,
                    mutation.value ? mutation.value->size() : 0,
                    9,
                    std::numeric_limits<std::size_t>::max()
                ) ||
                (directory(mutation.key) &&
                 !add(
                     m_directoryBytes,
                     mutation.key,
                     mutation.value ? mutation.value->size() : 0,
                     32,
                     std::numeric_limits<std::size_t>::max()
                 )))
                throw std::bad_alloc();
        }
    }
    /** @brief Commits a measured replacement only when both bounds
     * fit. Duplicate Accepts leave the seed untouched. A missing
     * final room put explicitly withdraws that key's existing
     * mutation, not a durable value.
     */
    bool tryAccept(const RoomMigration::AcceptCost& cost)
    {
        if (!cost.changesRoom)
            return true;
        auto journal = m_journalBytes;
        auto rooms = m_directoryBytes;
        const auto replace = [&](const std::string& key,
                                 std::optional<std::size_t> bytes)
        {
            if (const auto old = m_values.find(key);
                old != m_values.end())
            {
                journal -= key.size() + old->second + 9;
                if (directory(key))
                    rooms -= key.size() + old->second + 32;
            }
            return !bytes ||
                   (add(journal, key, *bytes, 9, m_journalLimit) &&
                    (!directory(key) ||
                     add(rooms, key, *bytes, 32, m_directoryLimit)));
        };
        if (!replace(cost.roomKey, cost.roomValueBytes) ||
            (cost.metadataWrite && !replace(
                                       cost.metadataWrite->first,
                                       cost.metadataWrite->second
                                   )) ||
            journal > m_journalLimit || rooms > m_directoryLimit)
            return false;
        if (cost.roomValueBytes)
            m_values.insert_or_assign(
                cost.roomKey,
                *cost.roomValueBytes
            );
        else
            m_values.erase(cost.roomKey);
        if (cost.metadataWrite)
            m_values.insert_or_assign(
                cost.metadataWrite->first,
                cost.metadataWrite->second
            );
        m_journalBytes = journal;
        m_directoryBytes = rooms;
        return true;
    }
    /** @brief Returns payload bytes, excluding the 24-byte journal
     * header. */
    std::size_t journalBytes() const noexcept
    {
        return m_journalBytes;
    }
    /** @brief Returns the migration planner's independent mutation
     * charge. */
    std::size_t directoryBytes() const noexcept
    {
        return m_directoryBytes;
    }

private:
    /** @brief Tests the exact directory namespace, including its
     * separator. */
    static bool directory(std::string_view key) noexcept
    {
        return key.starts_with("room-directory/");
    }
    /** @brief Adds a bounded charge without overflowing native
     * size_t. */
    static bool
    add(std::size_t& total,
        std::string_view key,
        std::size_t bytes,
        std::size_t overhead,
        std::size_t limit) noexcept
    {
        if (total > limit || overhead > limit - total)
            return false;
        auto remaining = limit - total - overhead;
        if (key.size() > remaining || bytes > remaining - key.size())
            return false;
        total += overhead + key.size() + bytes;
        return true;
    }
    /// Exact final mutation values; an erased value has zero payload
    /// bytes.
    std::map<std::string, std::size_t> m_values;
    /// Independent authoritative encoder limits.
    std::size_t m_journalLimit, m_directoryLimit;
    /// Journal count prefix plus entries; migration has no count
    /// prefix.
    std::size_t m_journalBytes{4}, m_directoryBytes{0};
};
} // namespace service::lobby::detail
