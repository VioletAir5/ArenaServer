from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text()
start=s.index('std::string replayKey(');end=s.index('} // namespace',start)
helpers=r'''using Images = std::map<RoomIdentity, std::shared_ptr<const service::room::RuntimeImage>>;
constexpr std::array<std::uint64_t RoomMetrics::*, 11> roomCounters{
    &RoomMetrics::ticks, &RoomMetrics::applied, &RoomMetrics::rejected,
    &RoomMetrics::duplicates, &RoomMetrics::battlesStarted, &RoomMetrics::battlesCompleted,
    &RoomMetrics::battlesAborted, &RoomMetrics::persistenceSubmitted,
    &RoomMetrics::persistenceRejected, &RoomMetrics::persistenceFailed, &RoomMetrics::persistenceCommitted};
void stripGauges(RoomMetrics& metrics)
{
    metrics.actors = metrics.managedMatches = metrics.retainedResults = 0;
    metrics.pendingSettlements = metrics.blockedSettlements = 0;
}
RoomCheckpoint emptyLegacy(const RoomServiceConfig& config, Clock::time_point now)
{
    RoomPolicy policy{
        config.maxRooms, config.maxPending, config.maxPendingPerRoom, config.maxCatchUp,
        config.actor, config.battleDurationTicks, config.readyTimeoutTicks, config.resultRetention,
        config.persistenceAdmissionAttempts, config.persistenceRetryBase, config.persistenceRetryMax,
        true, true, false, false};
    RoomCheckpoint saved{policy, {}, {}, {}, now, true, true, true, 0};
    saved.counterVersion = 1;
    return saved;
}
bool samePolicy(const RoomPolicy& a, const RoomPolicy& b)
{
    const auto fields = [](const RoomPolicy& p)
    {
        return std::tie(p.maxRooms, p.maxPending, p.maxPendingPerRoom, p.maxCatchUp,
            p.actor.maxMembers, p.actor.maxInputsPerTick, p.actor.historyTicks, p.actor.positionLimit,
            p.battleDurationTicks, p.readyTimeoutTicks, p.resultRetention,
            p.persistenceAdmissionAttempts, p.persistenceRetryBase, p.persistenceRetryMax,
            p.externalTicks, p.externalSettlement, p.callbackSettlement, p.archives);
    };
    return fields(a) == fields(b);
}
void normalizeLegacy(RoomCheckpoint& saved)
{
    if (!saved.counterVersion)
    {
        if (!saved.roomCounters.empty())
            throw std::invalid_argument("legacy v0 has explicit contributions");
        saved.unattributedCounters = saved.metrics;
        stripGauges(saved.unattributedCounters);
        for (const auto& actor : saved.actors)
            saved.roomCounters.push_back({actor.roomId, actor.tick, false, {}});
        saved.counterVersion = 1;
    }
    if (saved.counterVersion != 1)
        throw std::invalid_argument("unknown room counter schema");
    saved.metrics = saved.unattributedCounters;
    stripGauges(saved.metrics);
    saved.metrics.actors = saved.actors.size();
    for (const auto& contribution : saved.roomCounters)
        for (const auto member : roomCounters)
        {
            if (contribution.counters.*member > UINT64_MAX - saved.metrics.*member)
                throw std::invalid_argument("room counter ledger overflow");
            saved.metrics.*member += contribution.counters.*member;
        }
    for (const auto& match : saved.matches)
    {
        if (match.phase == RoomPhase::Finished)
            ++saved.metrics.retainedResults;
        else
            ++saved.metrics.managedMatches;
        if (match.phase == RoomPhase::Settling)
        {
            ++saved.metrics.pendingSettlements;
            saved.metrics.blockedSettlements += match.persistenceBlocked;
        }
    }
}
bool hasDistributedMatch(const Images& images, std::uint64_t match)
{
    return std::any_of(images.begin(), images.end(), [&](const auto& pair)
    { return pair.second->managed && pair.second->managed->allocation.matchId == match; });
}
Images projectImages(const RoomDirectory& directory, const LobbyAuthority::Snapshot* previous)
{
    Images images;
    for (const auto id : directory.ids())
    {
        const auto* route = directory.find(id);
        if (!route || route->lifecycle == RoomRouteLifecycle::Retired)
            continue;
        if (previous && previous->directory)
        {
            const auto* old = previous->directory->find(id);
            const auto image = previous->roomImages.find(id);
            if (old && old->image == route->image && image != previous->roomImages.end())
            {
                images.emplace(id, image->second);
                continue;
            }
        }
        auto image = service::room::wire::decodeImage(route->image.checkpoint);
        if (!image || image->actor.roomId.value() != id.room || image->actor.incarnation != id.incarnation ||
            image->actor.tick != route->image.tick || image->actor.checksum != route->image.checksum ||
            image->logicalCutoff != route->image.logicalTick)
            throw std::invalid_argument("worker image metadata differs from directory");
        images.emplace(id, std::make_shared<const service::room::RuntimeImage>(std::move(*image)));
    }
    return images;
}
'''
s=s[:start]+helpers+s[end:]
s=s.replace('#include <algorithm>', '#include <algorithm>\n#include <array>\n#include <tuple>',1)
s=s.replace('tickTimer.expires_after(RoomService::tickInterval);','tickTimer.expires_after(std::chrono::milliseconds(50));')
s=s.replace('''        normalizeLegacy(candidate->legacyRooms);
        if (!splitLegacyRooms''','''        if (!samePolicy(candidate->legacyRooms.policy, emptyLegacy(config.rooms, candidate->now).policy))
            throw std::invalid_argument("passive legacy room policy changed");
        if (source && !splitLegacyRooms(candidate->legacyRooms))
            throw std::invalid_argument("invalid stored legacy room ledger");
        normalizeLegacy(candidate->legacyRooms);
        if (!splitLegacyRooms''',1)
s=s.replace('''                ))
                return true;
        return false;''','''                ) && !hasDistributedMatch(current.roomImages, delivery.match_id()))
                return true;
        return false;''',1)
s=s.replace('''        normalizeLegacy(candidate.legacyRooms);
        result->core.rooms''','''        candidate.legacyRooms.incarnationHighWater = candidate.meta.incarnation_high_water();
        normalizeLegacy(candidate.legacyRooms);
        if (!splitLegacyRooms(candidate.legacyRooms))
            throw std::invalid_argument("invalid remaining legacy values");
        result->core.rooms''',1)
# Ensure acknowledged delivery cleanup also checks the new projection.
needle='''                        ))
                        throw std::invalid_argument(
                            "unacknowledged settlement intent cannot "'''
replacement='''                        ) || hasDistributedMatch(result->roomImages, delivery.match_id()))
                        throw std::invalid_argument(
                            "unacknowledged settlement intent cannot "'''
assert needle in s;s=s.replace(needle,replacement,1)
p.write_text(s)
print('Pre-WAL value policy/ledger/projection helpers written')