from pathlib import Path

def edit(file,*replacements):
    p=Path(file)
    s=p.read_text()
    for a,b in replacements:
        assert s.count(a)==1,(file,a,s.count(a))
        s=s.replace(a,b)
    p.write_text(s)

edit('shared/proto/envelope.proto',
    ('''// Clients with no sync field retain the original full-state response.
message RoomSnapshotRequest {
  RoomSnapshotSyncRequest sync = 1;
}
message RoomSnapshotResponse {
  RoomSnapshot state = 1; // Legacy response.
  RoomSnapshotUpdate update = 2; // Present for an opted-in request.
}''',
     '''// Identifies an acknowledged view centered on the authenticated member.
message RoomAoiVersion {
  RoomSnapshotVersion snapshot = 1;
  uint32 radius = 2;
}
message RoomAoiRequest {
  uint32 radius = 1; // Inclusive radius in grid units, up to 256.
  RoomAoiVersion ack = 2;
}
message RoomAoiEntity {
  uint64 player_id = 1;
  uint64 membership_epoch = 2;
  sint32 x = 3;
  sint32 y = 4;
}
message RoomAoiFull {
  repeated RoomAoiEntity entities = 1;
}
enum RoomAoiChangeKind {
  ROOM_AOI_CHANGE_UNSPECIFIED = 0;
  ROOM_AOI_ENTER = 1;
  ROOM_AOI_MOVE = 2;
  ROOM_AOI_LEAVE = 3;
}
message RoomAoiChange {
  RoomAoiChangeKind kind = 1;
  RoomAoiEntity entity = 2;
}
message RoomAoiDelta {
  RoomAoiVersion baseline = 1;
  repeated RoomAoiChange changes = 2;
}
message RoomAoiUpdate {
  RoomAoiVersion target = 1;
  oneof payload {
    RoomAoiFull full = 2;
    RoomAoiDelta delta = 3;
  }
}

// Request a legacy snapshot, Sync or AOI. Sync and AOI are exclusive.
message RoomSnapshotRequest {
  RoomSnapshotSyncRequest sync = 1;
  RoomAoiRequest aoi = 2;
}
message RoomSnapshotResponse {
  RoomSnapshot state = 1;
  RoomSnapshotUpdate update = 2;
  RoomAoiUpdate aoi = 3;
}'''))

edit('services/lobby/include/lobby/RoomSnapshotSync.h',
    ('    static constexpr std::size_t historyEntries = 128;', '''    static constexpr std::size_t historyEntries = 128;
    static constexpr std::uint32_t maxAoiRadius = 256;'''),
    ('''private:
    struct Entry;
    /// Allocates only after the first opted-in snapshot request.''',
     '''    /** @brief Projects an authenticated observer's AOI from committed room frames. */
    std::optional<arena::protocol::RoomAoiUpdate> updateAoi(
        const RoomSnapshotStream&,
        const arena::protocol::RoomSnapshot&,
        std::uint64_t observer,
        const arena::protocol::RoomAoiRequest&);
private:
    struct Entry;
    Entry* find(const arena::protocol::RoomSnapshotVersion&) noexcept;
    Entry* remember(
        const arena::protocol::RoomSnapshotVersion&,
        const arena::protocol::RoomSnapshot&);
    /// Allocates only after the first opted-in snapshot request.'''))

edit('services/lobby/src/LobbyService.cpp',
    ('''    auto reply = encodeRoomReply(command, result, *image->second);
    if (reply && command.kind == Kind::Snapshot &&
        message.room_snapshot_request().has_sync())
    {
        auto& response = *reply->mutable_room_snapshot_response();''',
     '''    auto reply = encodeRoomReply(command, result, *image->second);
    const auto& requestedView = message.room_snapshot_request();
    if (reply && command.kind == Kind::Snapshot &&
        (requestedView.has_sync() || requestedView.has_aoi()))
    {
        if (requestedView.has_aoi() &&
            (requestedView.has_sync() ||
             requestedView.aoi().radius() > RoomSnapshotSync::maxAoiRadius))
        {
            finish(std::unexpected(wire::ERR_INVALID_REQUEST));
            return;
        }
        auto& response = *reply->mutable_room_snapshot_response();'''),
    ('''        auto update = roomSnapshotSync.update(
            stream,
            std::move(*response.mutable_state()),
            message.room_snapshot_request().sync()
        );
        if (!update)
        {
            finish(std::unexpected(wire::ERR_UNAVAILABLE));
            return;
        }
        response.clear_state();
        *response.mutable_update() = std::move(*update);''',
     '''        if (requestedView.has_aoi())
        {
            auto update = roomSnapshotSync.updateAoi(
                stream,
                response.state(),
                caller->snapshot.playerId.value(),
                requestedView.aoi()
            );
            if (!update)
            {
                finish(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            *response.mutable_aoi() = std::move(*update);
        }
        else
        {
            auto update = roomSnapshotSync.update(
                stream, std::move(*response.mutable_state()), requestedView.sync()
            );
            if (!update)
            {
                finish(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            *response.mutable_update() = std::move(*update);
        }
        response.clear_state();'''))
