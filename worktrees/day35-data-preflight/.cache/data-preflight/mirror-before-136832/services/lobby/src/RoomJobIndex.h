/** @file
 * @brief Indexes owner-thread Room jobs through their physical
 * completion.
 */
#pragma once
#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <type_traits>
#include <utility>

#include "lobby/RoomDirectory.h"

namespace service::lobby::detail
{
enum class RoomJobLane
{
    Data,
    Control
};
/** @brief Identifies one exact data generation or control operation.
 */
struct RoomJobKey
{
    /// Exact durable room lifetime.
    RoomIdentity room;
    /// Qualified process UUID, not only its configured node.
    std::string owner;
    /// Canonical ownership epoch retained by this physical job.
    std::uint64_t epoch{0};
    /// Independent Data or Control admission lane.
    RoomJobLane lane{RoomJobLane::Control};
    auto operator<=>(const RoomJobKey&) const = default;
};
/** @brief Keeps token ownership and lane qualification in one owner
 * value.
 *
 * Map nodes keep key pointers stable. Secondary entries are erased
 * before their map node can move or die. No public transport, hint or
 * admin loan is counted here; stop still waits for actual token
 * completions.
 */
class RoomJobIndex final
{
public:
    using Token = std::uint64_t;
    using Key = RoomJobKey;
    using Lane = RoomJobLane;

    /** @brief Starts an empty index with a fixed owner-value address.
     */
    RoomJobIndex() = default;
    /** @brief Prevents copying or relocating borrowed map-key
     * pointers. */
    RoomJobIndex(const RoomJobIndex&) = delete;
    RoomJobIndex& operator=(const RoomJobIndex&) = delete;
    RoomJobIndex(RoomJobIndex&&) = delete;
    RoomJobIndex& operator=(RoomJobIndex&&) = delete;

    /** @brief Tests Data full-key or Control room uniqueness. */
    bool contains(const Key& key) const noexcept
    {
        return key.lane == Lane::Data ? data_.contains(key)
                                      : controls_.contains(key.room);
    }
    /** @brief Counts exact physical jobs in one independent lane. */
    std::size_t size(Lane lane) const noexcept
    {
        return lane == Lane::Data ? data_.size() : controls_.size();
    }
    /** @brief Counts all indexed physical jobs. */
    std::size_t size() const noexcept
    {
        return jobs_.size();
    }
    /** @brief Reports whether all indexed physical jobs have
     * returned. */
    bool empty() const noexcept
    {
        return jobs_.empty();
    }
    /** @brief Borrows one token key until its exact owner release. */
    const Key* find(Token token) const noexcept
    {
        const auto found = jobs_.find(token);
        return found == jobs_.end() ? nullptr : &found->second;
    }
    /** @brief Admits a token only after both indexes can retain it.
     * Allocation failure leaves neither a token nor a secondary
     * entry.
     */
    bool insert(Token token, Key key)
    {
        if (!token)
            return false;
        auto [found, inserted] = jobs_.emplace(token, std::move(key));
        if (!inserted)
            return false;
        try
        {
            const auto& saved = found->second;
            const bool indexed = saved.lane == Lane::Data
                                     ? data_.insert(&saved).second
                                     : controls_.insert(saved.room)
                                           .second;
            if (indexed)
                return true;
        }
        catch (...)
        {
            jobs_.erase(found);
            throw;
        }
        jobs_.erase(found);
        return false;
    }
    /** @brief Returns only the exact token/room loan, without
     * allocating. A late completion cannot remove a replacement epoch
     * or another lane.
     */
    std::optional<Key>
    release(Token token, RoomIdentity room) noexcept
    {
        const auto found = jobs_.find(token);
        if (found == jobs_.end() || found->second.room != room)
            return std::nullopt;
        const auto& key = found->second;
        if (key.lane == Lane::Data)
            data_.erase(&key);
        else
            controls_.erase(key.room);
        std::optional<Key> released(
            std::in_place,
            std::move(found->second)
        );
        jobs_.erase(found);
        return released;
    }

private:
    struct DataLess
    {
        using is_transparent = void;
        bool operator()(const Key* a, const Key* b) const noexcept
        {
            return *a < *b;
        }
        bool operator()(const Key* a, const Key& b) const noexcept
        {
            return *a < b;
        }
        bool operator()(const Key& a, const Key* b) const noexcept
        {
            return a < *b;
        }
    };
    static_assert(std::is_nothrow_move_constructible_v<Key>);
    /// Owns every key until its exact physical job is returned.
    std::map<Token, Key> jobs_;
    /// Borrows stable map keys, including old and new Data
    /// generations.
    std::set<const Key*, DataLess> data_;
    /// Control serializes a room independently of Data generation.
    std::set<RoomIdentity> controls_;
};
} // namespace service::lobby::detail
