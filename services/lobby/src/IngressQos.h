/** @file
 * @brief Bounds pressured ingress without granting authorization.
 */
#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

#include "lobby/LobbyAuthority.h"

namespace service::lobby::detail
{
/** @brief Classifies committed identities and retains physical loans.
 * All methods require the Authority admission mutex. No
 * authorization, lease validity or business outcome is cached.
 */
class IngressQos
{
    using Clock = LobbyAuthority::Clock;
    using Snapshot = LobbyAuthority::Snapshot;
    using Ingress = LobbyAuthority::RoomIngress;
    using Member = std::tuple<
        RoomIdentity,
        std::uint64_t,
        std::uint64_t,
        std::uint64_t>;

public:
    struct Loan
    {
        /// Exact room, player, logical session and membership
        /// generation.
        Member member;
        /// Refunded only when physical admission is rolled back.
        bool tokenSpent{false};
    };
    struct Decision
    {
        /// Retained until the admitted caller's callback returns.
        std::optional<Loan> loan;
        /// This offer exceeded an already pressured member's quota.
        bool rejected{false};
        /// Actual global pressure activated this member's policy.
        bool activated{false};
    };

    /** @brief Borrows admission credit without authorizing an intent.
     * @param[in] source Exact current committed snapshot.
     * @param[in] ingress Original closed intent.
     * @param[in] globalFull Existing physical room queue is full.
     * @param[in] now Independent steady admission-policy time.
     */
    Decision admit(
        const std::shared_ptr<const Snapshot>& source,
        const Ingress& ingress,
        bool globalFull,
        Clock::time_point now
    ) noexcept
    {
        Decision result;
        const auto* index = current(source);
        const auto member = index ? index->classify(ingress)
                                  : std::nullopt;
        if (!member)
            return result;
        auto found = m_members.find(*member);
        if (found != m_members.end())
        {
            auto& bucket = found->second;
            if (bucket.degraded && !bucket.pending &&
                elapsed(now, bucket.lastAttempt, quietPeriod))
            {
                bucket.degraded = false;
                bucket.tokens = burst;
            }
            if (globalFull && !bucket.degraded &&
                bucket.pending >= pressureShare)
            {
                bucket.degraded = true;
                bucket.tokens = burst;
                bucket.refilled = now;
                result.activated = true;
            }
            if (bucket.degraded)
            {
                bucket.lastAttempt = now;
                if (elapsed(now, bucket.refilled, tokenPeriod))
                {
                    const auto
                        ticks = static_cast<std::uint64_t>(
                                    now.time_since_epoch().count()
                                ) -
                                static_cast<std::uint64_t>(
                                    bucket.refilled.time_since_epoch()
                                        .count()
                                );
                    const auto periodTicks = static_cast<
                        std::uint64_t>(
                        std::chrono::duration_cast<Clock::duration>(
                            tokenPeriod
                        )
                            .count()
                    );
                    const auto periods = ticks / periodTicks;
                    bucket.tokens = std::min<std::size_t>(
                        burst,
                        bucket.tokens +
                            std::min<std::uint64_t>(periods, burst)
                    );
                    const auto remainder = ticks % periodTicks;
                    bucket.refilled = now -
                                      Clock::duration(
                                          static_cast<
                                              Clock::duration::rep>(
                                              remainder
                                          )
                                      );
                }
                if (bucket.pending >= burst || !bucket.tokens)
                {
                    result.rejected = true;
                    return result;
                }
            }
        }
        if (globalFull)
            return result;
        try
        {
            if (found == m_members.end())
                found = m_members.try_emplace(*member).first;
            auto& bucket = found->second;
            const bool spent = bucket.degraded;
            if (spent)
                --bucket.tokens;
            ++bucket.pending;
            result.loan.emplace(Loan{*member, spent});
        }
        catch (...)
        {
            // Optional QoS preparation cannot weaken the original
            // global count/byte bounds or replace owner validation.
        }
        return result;
    }

    /** @brief Returns the exact generation's physical loan.
     * @param[in] loan Credit retained by the original admitted Job.
     * @param[in] rollback Admission never became physical work.
     */
    void release(const Loan& loan, bool rollback = false) noexcept
    {
        const auto found = m_members.find(loan.member);
        if (found == m_members.end() || !found->second.pending)
            return;
        auto& bucket = found->second;
        --bucket.pending;
        if (rollback && loan.tokenSpent && bucket.degraded)
            bucket.tokens = std::min(burst, bucket.tokens + 1);
        if (!bucket.pending && (!bucket.degraded || !m_index ||
                                !m_index->contains(loan.member)))
            m_members.erase(found);
    }

    /** @brief Counts current or physically retained member buckets.
     */
    std::size_t retainedMembers() const noexcept
    {
        return m_members.size();
    }

private:
    struct Bucket
    {
        /// Includes admitted writes and caller callback bodies.
        std::size_t pending{0};
        /// Bounded token stock while degraded.
        std::size_t tokens{burst};
        /// Actual sustained pressure, never inferred from sequence.
        bool degraded{false};
        /// A continuous classified flood extends the quiet period.
        Clock::time_point lastAttempt{};
        /// Last policy refill, independent of domain lease clocks.
        Clock::time_point refilled{};
    };
    struct Index
    {
        struct Transport
        {
            /// Borrowed string belongs to the retained exact
            /// snapshot.
            std::pair<std::string_view, std::uint64_t> key;
            /// First original occurrence wins even for unordered
            /// rows.
            std::size_t ordinal;
        };
        /// One last-used exact snapshot, never a history chain. Its
        /// Directory also pins one complete durable Journal values
        /// map, bounded by the existing Journal snapshot/config
        /// limits.
        std::shared_ptr<const Snapshot> source;
        /// Sorted transport identities; no cached authorization
        /// result.
        std::vector<Transport> transports;
        /// Player and original registry ordinal.
        std::vector<std::pair<std::uint64_t, std::size_t>> players;
        /// Active room identities in canonical room/incarnation
        /// order.
        std::vector<RoomIdentity> rooms;
        /// Current logical members used only for bounded reclamation.
        std::vector<Member> members;

        /** @brief Builds one immutable identity-only publication
         * index.
         * @param[in] snapshot Exact committed values retained by
         * rows.
         */
        explicit Index(std::shared_ptr<const Snapshot> snapshot)
            : source(std::move(snapshot))
        {
            const auto& registry = source->core.registry.entries;
            players.reserve(registry.size());
            for (std::size_t i = 0; i < registry.size(); ++i)
                players.emplace_back(
                    registry[i].snapshot.playerId.value(),
                    i
                );
            std::sort(players.begin(), players.end());
            rooms.reserve(source->roomImages.size());
            if (source->directory)
                for (const auto& [id, image] : source->roomImages)
                {
                    (void)image;
                    const auto* route = source->directory->find(id);
                    if (route && route->lifecycle !=
                                     RoomRouteLifecycle::Retired)
                        rooms.push_back(id);
                }
            members.reserve(registry.size());
            for (const auto& entry : registry)
                if (entry.snapshot.roomId)
                    if (const auto id = room(
                            entry.snapshot.roomId->value()
                        ))
                        members.emplace_back(
                            *id,
                            entry.snapshot.playerId.value(),
                            entry.snapshot.sessionId.value(),
                            entry.snapshot.roomEpoch
                        );
            std::sort(members.begin(), members.end());
            transports.reserve(source->meta.transports_size());
            for (int i = 0; i < source->meta.transports_size(); ++i)
            {
                const auto& value = source->meta.transports(i);
                transports.push_back(
                    {{value.gateway_instance(),
                      value.connection_id()},
                     static_cast<std::size_t>(i)}
                );
            }
            std::sort(
                transports.begin(),
                transports.end(),
                [](const auto& left, const auto& right)
                {
                    return std::tie(left.key, left.ordinal) <
                           std::tie(right.key, right.ordinal);
                }
            );
        }

        /** @brief Finds the first non-Retired lifetime for a public
         * ID.
         * @param[in] value Public room identifier.
         */
        std::optional<RoomIdentity> room(std::uint64_t value
        ) const noexcept
        {
            const auto found = std::lower_bound(
                rooms.begin(),
                rooms.end(),
                value,
                [](const auto& id, auto wanted)
                { return id.room < wanted; }
            );
            return found != rooms.end() && found->room == value
                       ? std::optional(*found)
                       : std::nullopt;
        }

        /** @brief Resolves only the exact committed identity tuple.
         * @param[in] ingress Unchanged, not yet authorized intent.
         */
        std::optional<Member> classify(const Ingress& ingress
        ) const noexcept
        {
            const auto key = std::pair{
                std::string_view(ingress.gatewayInstance),
                ingress.externalConnection};
            const auto found = std::lower_bound(
                transports.begin(),
                transports.end(),
                key,
                [](const auto& row, const auto& wanted)
                { return row.key < wanted; }
            );
            if (found == transports.end() || found->key != key)
                return std::nullopt;
            const auto& transport = source->meta.transports(
                static_cast<int>(found->ordinal)
            );
            if (transport.player_id() != ingress.player ||
                transport.epoch() != ingress.sessionEpoch)
                return std::nullopt;
            const auto player = std::lower_bound(
                players.begin(),
                players.end(),
                ingress.player,
                [](const auto& row, auto wanted)
                { return row.first < wanted; }
            );
            if (player == players.end() ||
                player->first != ingress.player)
                return std::nullopt;
            const auto& entry = source->core.registry
                                    .entries[player->second];
            const auto& value = entry.snapshot;
            if (entry.binding.playerId.value() != ingress.player ||
                entry.binding.connectionId != transport.handle() ||
                entry.binding.epoch != ingress.sessionEpoch ||
                value.connectionId != transport.handle() ||
                value.epoch != ingress.sessionEpoch || !value.roomId)
                return std::nullopt;
            const auto id = room(value.roomId->value());
            if (!id)
                return std::nullopt;
            return Member{
                *id,
                ingress.player,
                value.sessionId.value(),
                value.roomEpoch};
        }

        /** @brief Checks a logical generation without authorizing it.
         * @param[in] member Exact borrowed loan identity.
         */
        bool contains(const Member& member) const noexcept
        {
            return std::binary_search(
                members.begin(),
                members.end(),
                member
            );
        }
    };

    /** @brief Compares policy time without signed subtraction
     * overflow.
     * @param[in] now Independent steady policy time.
     * @param[in] before Earlier policy observation.
     * @param[in] duration Required elapsed duration.
     */
    static bool elapsed(
        Clock::time_point now,
        Clock::time_point before,
        std::chrono::milliseconds duration
    ) noexcept
    {
        if (now < before)
            return false;
        const auto ticks = static_cast<std::uint64_t>(
                               now.time_since_epoch().count()
                           ) -
                           static_cast<std::uint64_t>(
                               before.time_since_epoch().count()
                           );
        return ticks >=
               static_cast<std::uint64_t>(
                   std::chrono::duration_cast<Clock::duration>(
                       duration
                   )
                       .count()
               );
    }

    /** @brief Prepares or reuses exactly one committed identity
     * index.
     * @param[in] source Current published snapshot.
     */
    const Index* current(const std::shared_ptr<const Snapshot>& source
    ) noexcept
    {
        if (!source)
            return nullptr;
        if (m_index && m_index->source == source)
            return m_index.get();
        if (m_unindexed == source)
            return nullptr;
        try
        {
            auto next = std::make_unique<Index>(source);
            for (auto it = m_members.begin(); it != m_members.end();)
                if (!it->second.pending && !next->contains(it->first))
                    it = m_members.erase(it);
                else
                    ++it;
            m_index = std::move(next);
            m_unindexed.reset();
        }
        catch (...)
        {
            // Optional indexing fails back to the original global
            // bound. Keep only exact outstanding physical loans.
            for (auto it = m_members.begin(); it != m_members.end();)
                if (!it->second.pending)
                    it = m_members.erase(it);
                else
                    ++it;
            // Do not repeatedly allocate for the same failed version.
            m_index.reset();
            m_unindexed = source;
        }
        return m_index.get();
    }

    /// Activation requires this many loans owned by the same member.
    static constexpr std::size_t pressureShare = 64;
    /// Both token stock and degraded physical occupancy are bounded.
    static constexpr std::size_t burst = 2;
    /// One token per original 20 Hz domain period.
    static constexpr auto tokenPeriod = std::chrono::milliseconds(50);
    /// Quiescence permits ordinary admission without promising
    /// resync.
    static constexpr auto quietPeriod = std::chrono::milliseconds(1000
    );
    /// Last-used exact publication and index; no parent/history
    /// chain.
    std::unique_ptr<Index> m_index;
    /// A failed version replaces the index's source pin, never adds
    /// one.
    std::shared_ptr<const Snapshot> m_unindexed;
    /// Current logical members plus old generations with physical
    /// loans.
    std::map<Member, Bucket> m_members;
};
} // namespace service::lobby::detail
