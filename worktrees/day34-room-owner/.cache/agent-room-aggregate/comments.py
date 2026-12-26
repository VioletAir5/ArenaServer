from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/include/lobby/RoomService.h')
s=p.read_text().replace('''struct RoomCounterCheckpoint
{
    arena::domain::RoomId roomId;''','''struct RoomCounterCheckpoint
{
    /// Stable identity of the contribution's resident room.
    arena::domain::RoomId roomId;''')
s=s.replace('''struct RoomAggregate
{
    std::uint32_t version{1};
    RoomPolicy policy;
    service::room::Snapshot actor;
    std::optional<ManagedMatchCheckpoint> managed;
    RoomCounterCheckpoint contribution;''','''struct RoomAggregate
{
    /// Value schema version, independent of the partition counter format.
    std::uint32_t version{1};
    /// Immutable policies; runtime callbacks are never copied.
    RoomPolicy policy;
    /// Exact committed kernel state, including sequence and control fences.
    service::room::Snapshot actor;
    /// Historical cohort and lifecycle; absent for an ordinary manual room.
    std::optional<ManagedMatchCheckpoint> managed;
    /// Known event contribution and its explicit historical coverage.
    RoomCounterCheckpoint contribution;''')
s=s.replace('''    std::vector<RoomCounterCheckpoint> roomCounters{};''',
'''    /// Resident contributions in canonical ascending RoomId order.
    std::vector<RoomCounterCheckpoint> roomCounters{};''')
s=s.replace('''     * external callback is invoked.
     */''','''     * external callback is invoked. An earlier image after room advancement
     * conflicts; durable migration receipts belong to the coordinator.
     */''',1)
p.write_text(s)
