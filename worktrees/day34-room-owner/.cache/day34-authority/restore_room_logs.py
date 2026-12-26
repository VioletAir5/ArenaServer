from pathlib import Path
p=Path('services/lobby/src/LobbyAuthority.cpp')
s=p.read_text()
s=s.replace('#include <google/protobuf/unknown_field_set.h>','#include <google/protobuf/unknown_field_set.h>\n#include <spdlog/spdlog.h>',1)
anchor='struct LobbyAuthority::WorkingState::Auxiliary\n'
pos=s.index(anchor)
# Helpers stay private to this translation unit.
marker='} // namespace\n\n'+anchor
assert marker in s
helper='''/** @brief Retains diagnostic values prepared before journal admission. */
struct RoomPublicationEvent
{
    std::shared_ptr<const service::room::RuntimeImage> image;
    bool phase{false}, result{false};
};
std::string_view phaseName(service::room::RuntimePhase phase) noexcept
{
    using Phase = service::room::RuntimePhase;
    switch (phase)
    {
    case Phase::Forming: return "Forming";
    case Phase::Ready: return "Ready";
    case Phase::Playing: return "Playing";
    case Phase::Settling: return "Settling";
    case Phase::Finished: return "Finished";
    }
    return "Unknown";
}
std::string_view reasonName(service::room::RuntimeReason reason) noexcept
{
    using Reason = service::room::RuntimeReason;
    switch (reason)
    {
    case Reason::Completed: return "Completed";
    case Reason::MemberUnavailable: return "MemberUnavailable";
    case Reason::ReadyTimeout: return "ReadyTimeout";
    }
    return "Unknown";
}
std::vector<RoomPublicationEvent> roomPublicationEvents(
    const LobbyAuthority::Snapshot& before,
    const LobbyAuthority::Snapshot& after)
{
    std::vector<RoomPublicationEvent> events;
    for (const auto& [id, image] : after.roomImages)
    {
        if (!image->managed)
            continue;
        const auto old = before.roomImages.find(id);
        const auto* previous = old != before.roomImages.end() && old->second->managed
            ? &*old->second->managed : nullptr;
        // Adopting an existing legacy value does not replay its history.
        if (!previous && std::any_of(before.core.rooms.matches.begin(),
                before.core.rooms.matches.end(), [&](const auto& match)
                { return match.allocation.matchId == image->managed->allocation.matchId; }))
            continue;
        const auto& managed = *image->managed;
        const bool phase = !previous || previous->phase != managed.phase;
        const bool result = managed.result && (!previous || !previous->result);
        if (phase || result)
            events.push_back({image, phase, result});
    }
    return events;
}
/** @brief Emits only acknowledged transitions; diagnostics cannot undo publication. */
void logRoomPublications(const std::vector<RoomPublicationEvent>& events) noexcept
{
    for (const auto& event : events)
    {
        const auto& image = *event.image;
        const auto& managed = *image.managed;
        if (event.phase)
            try
            {
                spdlog::info(
                    "event=room_phase match_id={} room_id={} phase={} "
                    "tick={} played_ticks={} checksum={}",
                    managed.allocation.matchId, image.actor.roomId.value(),
                    phaseName(managed.phase), image.actor.tick, managed.playedTicks,
                    image.actor.checksum);
            }
            catch (...) {}
        if (event.result)
            try
            {
                const auto& result = *managed.result;
                spdlog::info(
                    "event=room_result result_id={} match_id={} "
                    "room_id={} reason={} final_tick={} checksum={}",
                    result.resultId, managed.allocation.matchId,
                    image.actor.roomId.value(), reasonName(result.reason),
                    result.finalTick, result.finalChecksum);
            }
            catch (...) {}
    }
}
'''
s=s.replace(marker,helper+'} // namespace\n\n'+anchor,1)
s=s.replace('        std::vector<SessionBinding> revoked;\n        bool bootstrap{false};','        std::vector<SessionBinding> revoked;\n        std::vector<RoomPublicationEvent> roomEvents;\n        bool bootstrap{false};',1)
s=s.replace('                    for (const auto binding : batch->revoked)','                    logRoomPublications(batch->roomEvents);\n                    for (const auto binding : batch->revoked)',1)
s=s.replace('            batch->snapshot = next;','            batch->snapshot = next;\n            batch->roomEvents = roomPublicationEvents(*source, *next);',1)
p.write_text(s)