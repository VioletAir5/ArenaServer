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
#include "room/RoomWire.h"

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
        /// Restored only if the same locked admission never queued.
        std::uint64_t previousInput{0};
    };
    struct Decision
    {
        /// Retained until the admitted caller's callback returns.
        std::optional<Loan> loan;
        /// Quota exhaustion or an unresolved real refusal blocked
        /// this offer.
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
        if (!index && ingress.kind == Ingress::Kind::Input &&
            std::any_of(
                m_members.begin(),
                m_members.end(),
                [](const auto& row)
                { return row.second.refusedInput != 0; }
            ))
        {
            // Lost optional index storage cannot bypass an armed
            // fence.
            result.rejected = true;
            return result;
        }
        const auto member = index ? index->classify(ingress)
                                  : std::nullopt;
        if (!member)
            return result;
        auto found = m_members.find(*member);
        if (found != m_members.end())
        {
            auto& bucket = found->second;
            if (exactInput(ingress, *member) && bucket.refusedInput)
            {
                if (index->appliedInput(*member) >=
                    bucket.refusedInput)
                    bucket.refusedInput = 0;
                else if (ingress.sequence > bucket.refusedInput)
                {
                    if (bucket.degraded)
                        bucket.lastAttempt = now;
                    result.rejected = true;
                    return result;
                }
            }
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
                    rememberRefusal(bucket, *index, *member, ingress);
                    result.rejected = true;
                    return result;
                }
            }
        }
        if (globalFull)
        {
            if (found != m_members.end())
                rememberRefusal(
                    found->second,
                    *index,
                    *member,
                    ingress
                );
            return result;
        }
        try
        {
            if (found == m_members.end())
                found = m_members.try_emplace(*member).first;
            auto& bucket = found->second;
            const bool spent = bucket.degraded;
            if (spent)
                --bucket.tokens;
            ++bucket.pending;
            result.loan.emplace(
                Loan{*member, spent, bucket.highestInput}
            );
            if (exactInput(ingress, *member))
                bucket.highestInput = std::max(
                    bucket.highestInput,
                    ingress.sequence
                );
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
        if (rollback)
            bucket.highestInput = loan.previousInput;
        if (rollback && loan.tokenSpent && bucket.degraded)
            bucket.tokens = std::min(burst, bucket.tokens + 1);
        if (!bucket.pending &&
            ((!bucket.degraded && !bucket.refusedInput) ||
             (!m_index && !bucket.refusedInput) ||
             (m_index && !m_index->contains(loan.member))))
            m_members.erase(found);
    }

    /** @brief Finds the public room of a pending Ready request.
     * The scheduler fences every lifetime of this room. The
     * committed registry lookup grants no authorization.
     * @param[in] source Exact committed snapshot.
     * @param[in] player Player named by the pending request.
     */
    std::optional<std::uint64_t> pendingRoom(
        const std::shared_ptr<const Snapshot>& source,
        std::uint64_t player
    ) noexcept
    {
        const auto* index = current(source);
        if (!index)
            return std::nullopt;
        const auto found = index->firstPlayer(player);
        if (found == index->players.end() || found->first != player)
            return std::nullopt;
        const auto& roomId = source->core.registry
                                 .entries[found->second]
                                 .snapshot.roomId;
        return roomId ? std::optional(roomId->value()) : std::nullopt;
    }

    /** @brief Counts current or physically retained member buckets.
     */
    std::size_t retainedMembers() const noexcept
    {
        return m_members.size();
    }

    /** @brief Counts bounded inbox scan attempts, including decode
     * failure. */
    std::uint64_t refusalInboxScans() const noexcept
    {
        return m_refusalInboxScans;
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
        /// Historical physical admissions, not an Applied watermark.
        std::uint64_t highestInput{0};
        /// Earliest real adjacent refusal; only durable actor
        /// progress clears it.
        std::uint64_t refusedInput{0};
        /// One exact publication; weak storage retains no snapshot
        /// payload.
        std::weak_ptr<const Snapshot> inboxSource;
        /// Conservative durable maximum, valid only for inboxSource.
        std::uint64_t inboxInput{0};
        /// Failed decoding is not retried for the same publication.
        bool inboxKnown{false};
    };
    struct Index
    {
        using PlayerRow = std::pair<std::uint64_t, std::size_t>;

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
        std::vector<PlayerRow> players;

        /** @brief Builds or reuses identity rows from immutable
         * publication backing.
         * @param[in] snapshot Exact committed values retained by
         * rows.
         * @param[in,out] previous Prior index being replaced. Rows
         * move only when the new snapshot retains their backing.
         */
        Index(
            std::shared_ptr<const Snapshot> snapshot, Index* previous
        )
            : source(std::move(snapshot))
        {
            const bool sameCore = previous &&
                                  &previous->source->core ==
                                      &source->core;
            const bool sameMetadata = previous &&
                                      &previous->source->meta ==
                                          &source->meta;
            if (!sameCore)
            {
                const auto& registry = source->core.registry.entries;
                players.reserve(registry.size());
                for (std::size_t i = 0; i < registry.size(); ++i)
                    players.emplace_back(
                        registry[i].snapshot.playerId.value(),
                        i
                    );
                std::sort(players.begin(), players.end());
            }
            if (!sameMetadata)
            {
                transports.reserve(source->meta.transports_size());
                for (int i = 0; i < source->meta.transports_size();
                     ++i)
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
            if (sameCore)
                players = std::move(previous->players);
            if (sameMetadata)
                transports = std::move(previous->transports);
        }

        /** @brief Finds the first non-Retired lifetime for a public
         * ID.
         * @param[in] value Public room identifier.
         */
        std::optional<RoomIdentity> room(std::uint64_t value
        ) const noexcept
        {
            if (!source->directory)
                return std::nullopt;
            const auto& images = source->roomImages;
            for (auto it = images.lower_bound(RoomIdentity{value, 0});
                 it != images.end() && it->first.room == value;
                 ++it)
            {
                const auto* route = source->directory->find(it->first
                );
                if (route &&
                    route->lifecycle != RoomRouteLifecycle::Retired)
                    return it->first;
            }
            return std::nullopt;
        }

        /** @brief Starts at the first original registry row for the
         * given player, or at the next key if absent.
         * @param[in] value Player identifier.
         */
        std::vector<PlayerRow>::const_iterator
        firstPlayer(std::uint64_t value) const noexcept
        {
            return std::lower_bound(
                players.begin(),
                players.end(),
                value,
                [](const auto& row, auto wanted)
                { return row.first < wanted; }
            );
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
            const auto player = firstPlayer(ingress.player);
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

        /** @brief Reads only exact committed membership progress.
         * @param[in] member Current room lifetime and logical
         * membership.
         */
        std::uint64_t appliedInput(const Member& member
        ) const noexcept
        {
            const auto image = source->roomImages.find(
                std::get<0>(member)
            );
            if (image == source->roomImages.end())
                return 0;
            for (const auto& player : image->second->actor.players)
                if (player.member.playerId.value() ==
                        std::get<1>(member) &&
                    player.member.sessionId.value() ==
                        std::get<2>(member) &&
                    player.member.epoch == std::get<3>(member))
                    return player.sequence;
            return 0;
        }

        /** @brief Excludes already durable inbox admissions from a
         * refusal.
         * @param[in] member Exact room and logical membership.
         */
        std::uint64_t knownInput(const Member& member) const
        {
            auto highest = appliedInput(member);
            const auto* route = source->directory
                                    ? source->directory->find(
                                          std::get<0>(member)
                                      )
                                    : nullptr;
            if (!route)
                return highest;
            for (const auto& entry : route->inbox)
            {
                if (entry.operation.kind != RoomIngressKind::Input)
                    continue;
                const auto
                    command = service::room::wire::decodeCommand(
                        entry.operation.payload
                    );
                if (command &&
                    command->kind ==
                        service::room::RuntimeCommandKind::Input &&
                    command->caller &&
                    command->incarnation ==
                        std::get<0>(member).incarnation &&
                    command->caller->member.playerId.value() ==
                        std::get<1>(member) &&
                    command->caller->member.sessionId.value() ==
                        std::get<2>(member) &&
                    command->caller->member.epoch ==
                        std::get<3>(member))
                    highest = std::max(highest, command->sequence);
            }
            return highest;
        }

        /** @brief Checks a logical generation without authorizing it.
         * @param[in] member Exact borrowed loan identity.
         */
        bool contains(const Member& member) const noexcept
        {
            const auto& [identity, player, session, epoch] = member;
            const auto currentRoom = room(identity.room);
            if (!currentRoom || *currentRoom != identity)
                return false;
            const auto& entries = source->core.registry.entries;
            for (auto it = firstPlayer(player);
                 it != players.end() && it->first == player;
                 ++it)
            {
                const auto& entry = entries[it->second].snapshot;
                if (entry.roomId &&
                    entry.roomId->value() == identity.room &&
                    entry.sessionId.value() == session &&
                    entry.roomEpoch == epoch)
                    return true;
            }
            return false;
        }
    };

    /** @brief Restricts refusal state to the exact valid Input
     * identity.
     * @param[in] ingress Original intent, still subject to owner
     * authorization.
     * @param[in] member Committed identity classified by the existing
     * index.
     */
    static bool
    exactInput(const Ingress& ingress, const Member& member) noexcept
    {
        return ingress.kind == Ingress::Kind::Input &&
               ingress.sequence &&
               ingress.actorIncarnation ==
                   std::get<0>(member).incarnation &&
               ingress.membershipEpoch == std::get<3>(member) &&
               ingress.dx >= -1 && ingress.dx <= 1 &&
               ingress.dy >= -1 && ingress.dy <= 1;
    }

    /** @brief Records only an actual pre-admission resource refusal.
     * @param[in,out] bucket Already tracked member; no new map
     * allocation.
     * @param[in] index Exact currently published identity source.
     * @param[in] member Exact current logical generation.
     * @param[in] ingress Original refused attempt.
     */
    void rememberRefusal(
        Bucket& bucket,
        const Index& index,
        const Member& member,
        const Ingress& ingress
    ) noexcept
    {
        if (!exactInput(ingress, member))
            return;
        const auto applied = index.appliedInput(member);
        if (ingress.sequence <= bucket.highestInput ||
            ingress.sequence <= applied ||
            (bucket.refusedInput &&
             ingress.sequence >= bucket.refusedInput))
            return;
        try
        {
            if (bucket.inboxSource.lock() != index.source)
            {
                // Mark the attempt before optional decoding.
                bucket.inboxSource = index.source;
                bucket.inboxKnown = false;
                if (m_refusalInboxScans != UINT64_MAX)
                    ++m_refusalInboxScans;
                bucket.inboxInput = index.knownInput(member);
                bucket.inboxKnown = true;
            }
            if (!bucket.inboxKnown)
                return;
            const auto known = std::max(
                {bucket.highestInput, bucket.inboxInput, applied}
            );
            if (known != UINT64_MAX &&
                ingress.sequence == known + 1 &&
                (!bucket.refusedInput ||
                 ingress.sequence < bucket.refusedInput))
                bucket.refusedInput = ingress.sequence;
        }
        catch (...)
        {
            // Optional decoding cannot manufacture a reservation.
        }
    }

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
            auto next = std::make_unique<Index>(
                source,
                m_index.get()
            );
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
                if (!it->second.pending && !it->second.refusedInput)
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
    /// Fixed aggregate cost diagnostic, never a per-member history.
    std::uint64_t m_refusalInboxScans{0};
};
} // namespace service::lobby::detail
