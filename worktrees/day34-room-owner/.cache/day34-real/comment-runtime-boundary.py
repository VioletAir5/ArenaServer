from pathlib import Path
p=Path('services/room/include/room/RoomRuntime.h');s=p.read_text()
replacements={
'struct RuntimePolicy\n{':'/** @brief Freezes actor bounds and managed-match timing for one room lifetime. */\nstruct RuntimePolicy\n{',
'    ActorConfig actor;':'    /// Actor membership, input, history and position limits.\n    ActorConfig actor;',
'    std::size_t maxCommands{256};':'    /// Maximum ordered commands evaluated in one cutoff.\n    std::size_t maxCommands{256};',
'    std::uint64_t battleDurationTicks{100}, readyTimeoutTicks{600};':'    /// Number of Playing ticks required for normal completion.\n    std::uint64_t battleDurationTicks{100};\n    /// Maximum cutoffs spent waiting for the fixed cohort to become ready.\n    std::uint64_t readyTimeoutTicks{600};',
"    std::int64_t resultRetentionNanos{60'000'000'000};":"    /// Monotonic retention duration after a successful settlement acknowledgment.\n    std::int64_t resultRetentionNanos{60'000'000'000};",
'    Member member;':'    /// Player/session/membership generation, distinct from the transport generation.\n    Member member;',
'    std::uint64_t sessionEpoch{0}, connectionHandle{0};':'    /// Current authenticated session generation issued by Lobby.\n    std::uint64_t sessionEpoch{0};\n    /// Current durable transport handle; this is not an OS descriptor.\n    std::uint64_t connectionHandle{0};',
'struct RuntimeAllocation\n{':'/** @brief Retains the immutable two-player cohort and its canonical initial rating. */\nstruct RuntimeAllocation\n{',
'    std::uint64_t matchId{0};':'    /// Durable match identity shared by result and settlement records.\n    std::uint64_t matchId{0};',
'    std::array<Member, 2> members;':'    /// Fixed cohort, ordered identically to the rating and presence arrays.\n    std::array<Member, 2> members;',
'    std::array<std::uint32_t, 2> initialMmr{1500, 1500};':'    /// Storage-authoritative ratings captured when the match was allocated.\n    std::array<std::uint32_t, 2> initialMmr{1500, 1500};',
'enum class RuntimePhase : std::uint8_t':'/** @brief Separates simulation completion from externally acknowledged settlement. */\nenum class RuntimePhase : std::uint8_t',
'enum class RuntimeReason : std::uint8_t':'/** @brief Records the immutable reason that froze a managed match. */\nenum class RuntimeReason : std::uint8_t',
'struct RuntimeSettlement\n{':'/** @brief Freezes the outcome before persistence; public release still requires ACK. */\nstruct RuntimeSettlement\n{',
'    std::uint64_t resultId, matchId;':'    /// Stable result identity used for idempotent settlement delivery.\n    std::uint64_t resultId;\n    /// Match owning this outcome.\n    std::uint64_t matchId;',
'    RoomId roomId;':'    /// Public room identity; the enclosing image retains its incarnation.\n    RoomId roomId;',
'    std::uint64_t finalTick, finalChecksum;':'    /// Physical actor tick at which simulation became immutable.\n    std::uint64_t finalTick;\n    /// Actor checksum at finalTick, unchanged by persistence retries.\n    std::uint64_t finalChecksum;',
'    RuntimeReason reason;':'    /// Natural completion or the exact fixed-cohort abort reason.\n    RuntimeReason reason;',
'    std::uint64_t winnerPlayerId{0};':'    /// Winning player identity, or zero for a draw.\n    std::uint64_t winnerPlayerId{0};',
'    std::vector<PlayerState> players;':'    /// Frozen participant states, including acknowledged input sequence fences.\n    std::vector<PlayerState> players;',
'    std::uint64_t createdUnixMs{0}, startedUnixMs{0},\n        finishedUnixMs{0};':'    /// Captured creation time in Unix milliseconds.\n    std::uint64_t createdUnixMs{0};\n    /// Captured Playing start time in Unix milliseconds.\n    std::uint64_t startedUnixMs{0};\n    /// Frozen simulation end time, independent of the later database ACK.\n    std::uint64_t finishedUnixMs{0};',
'    std::uint64_t startedTick{0}, playedTicks{0};':'    /// First physical actor tick in Playing.\n    std::uint64_t startedTick{0};\n    /// Number of Playing ticks, excluding readiness and retention cutoffs.\n    std::uint64_t playedTicks{0};',
'struct RuntimeManaged\n{':'/** @brief Owns the complete managed-match state carried across worker handoffs. */\nstruct RuntimeManaged\n{',
'    RuntimeAllocation allocation;':'    /// Immutable match identity, participants and initial ratings.\n    RuntimeAllocation allocation;',
'    service::state::Snapshot<arena::domain::Room::State> room;':'    /// Value checkpoint of the room lifecycle state machine.\n    service::state::Snapshot<arena::domain::Room::State> room;',
'    service::state::Snapshot<arena::domain::Battle::State> battle;':'    /// Value checkpoint of the battle state machine.\n    service::state::Snapshot<arena::domain::Battle::State> battle;',
'    RuntimePhase phase{RuntimePhase::Forming};':'    /// Managed lifecycle; Finished is visible only after trusted persistence ACK.\n    RuntimePhase phase{RuntimePhase::Forming};',
'    std::array<bool, 2> ready{false, false}, online{true, true};':'    /// Readiness flags aligned with the fixed allocation.\n    std::array<bool, 2> ready{false, false};\n    /// Presence at the last cutoff; grace-retained members may be offline.\n    std::array<bool, 2> online{true, true};',
'    std::uint64_t createdUnixMs{0}, startedUnixMs{0};':'    /// Room creation time in captured Unix milliseconds.\n    std::uint64_t createdUnixMs{0};\n    /// Playing start time in captured Unix milliseconds.\n    std::uint64_t startedUnixMs{0};',
'    std::uint64_t waitedTicks{0}, startedTick{0}, finishedTick{0},\n        playedTicks{0};':'    /// Cutoffs consumed while waiting for readiness.\n    std::uint64_t waitedTicks{0};\n    /// Physical actor tick at the start of Playing.\n    std::uint64_t startedTick{0};\n    /// Frozen final physical actor tick, or zero before completion.\n    std::uint64_t finishedTick{0};\n    /// Playing-only tick count used by the duration contract.\n    std::uint64_t playedTicks{0};',
'    std::optional<RuntimeSettlement> result{};':'    /// Internally frozen at Settling; publicly exposed only at Finished.\n    std::optional<RuntimeSettlement> result{};',
'    std::optional<std::int64_t> expiresAtNanos{};':'    /// Same-boot monotonic result-retention deadline after successful ACK.\n    std::optional<std::int64_t> expiresAtNanos{};',
'    bool persistenceBlocked{false};':'    /// Permanent or exhausted persistence failure; retries cannot invent success.\n    bool persistenceBlocked{false};',
'struct RuntimeCounters\n{':'/** @brief Retains room-local cumulative counters without owning a metrics backend. */\nstruct RuntimeCounters\n{',
'    std::uint64_t ticks{0}, applied{0}, rejected{0}, duplicates{0};':'    /// Physical actor steps accounted for by this image.\n    std::uint64_t ticks{0};\n    /// Successfully applied player inputs.\n    std::uint64_t applied{0};\n    /// Rejected player inputs.\n    std::uint64_t rejected{0};\n    /// Recognized duplicate input attempts.\n    std::uint64_t duplicates{0};',
'    std::uint64_t battlesStarted{0}, battlesCompleted{0},\n        battlesAborted{0};':'    /// Managed matches that entered Playing.\n    std::uint64_t battlesStarted{0};\n    /// Matches that reached their configured tick budget.\n    std::uint64_t battlesCompleted{0};\n    /// Matches frozen by a cohort or readiness failure.\n    std::uint64_t battlesAborted{0};',
'    std::uint64_t settlementIntents{0}, settlementsCommitted{0},\n        settlementsFailed{0};':'    /// Frozen outcomes requiring external persistence.\n    std::uint64_t settlementIntents{0};\n    /// Positively acknowledged external settlements.\n    std::uint64_t settlementsCommitted{0};\n    /// Failed settlement acknowledgments recorded by the kernel.\n    std::uint64_t settlementsFailed{0};',
'    RuntimePolicy policy;':'    /// Immutable policy required to restore this exact room lifetime.\n    RuntimePolicy policy;',
'    Snapshot actor;':'    /// Physical simulation state; its tick may stop while logical cutoffs continue.\n    Snapshot actor;',
'    std::optional<RuntimeManaged> managed;':'    /// Fixed-cohort lifecycle, absent for a manual room.\n    std::optional<RuntimeManaged> managed;',
'    RuntimeCounters counters;':'    /// Room-local counters with explicit legacy-history coverage below.\n    RuntimeCounters counters;',
'enum class RuntimeError : std::uint8_t':'/** @brief Classifies validation, authorization and admission failures at this value boundary. */\nenum class RuntimeError : std::uint8_t',
'enum class RuntimeCommandKind : std::uint8_t':'/** @brief Identifies player commands and the trusted persistence acknowledgment. */\nenum class RuntimeCommandKind : std::uint8_t',
'struct RuntimeCommand\n{':'/** @brief Owns one ordered command without retaining a socket, callback or registry loan. */\nstruct RuntimeCommand\n{',
'    RuntimeCommandKind kind{RuntimeCommandKind::Snapshot};':'    /// Operation interpreted against the supplied cutoff and immutable base.\n    RuntimeCommandKind kind{RuntimeCommandKind::Snapshot};',
'    std::optional<RuntimeAuthorization> caller;':'    /// Trusted current caller tuple; internal SettlementAck has no player caller.\n    std::optional<RuntimeAuthorization> caller;',
'    std::uint64_t incarnation{0}, sequence{0}, matchId{0};':'    /// Expected room lifetime for mutating player commands.\n    std::uint64_t incarnation{0};\n    /// Per-member input sequence, independent of owner and logical tick.\n    std::uint64_t sequence{0};\n    /// Exact managed match for settlement queries or acknowledgments.\n    std::uint64_t matchId{0};',
'    std::int32_t dx{0}, dy{0};':'    /// Horizontal input component.\n    std::int32_t dx{0};\n    /// Vertical input component.\n    std::int32_t dy{0};',
'    bool ready{false}, committed{false};':'    /// Desired player readiness for a Ready command.\n    bool ready{false};\n    /// Trusted external persistence outcome for SettlementAck.\n    bool committed{false};',
'struct RuntimeCommandResult\n{':'/** @brief Correlates a command outcome by its position in the ordered cutoff. */\nstruct RuntimeCommandResult\n{',
'    std::optional<RuntimeError> error;':'    /// Classified command rejection, absent on success.\n    std::optional<RuntimeError> error;',
'    std::optional<InputStatus> input;':'    /// Input application or duplicate result for an Input command.\n    std::optional<InputStatus> input;',
'struct RuntimeCutoff\n{':'/** @brief Freezes ordered commands, membership and both clocks once at the owner boundary. */\nstruct RuntimeCutoff\n{',
'    std::vector<RuntimeCommand> commands;':'    /// Ordered commands ending at this cutoff.\n    std::vector<RuntimeCommand> commands;',
'    std::int64_t nowNanos{0};':'    /// Captured same-boot monotonic time in nanoseconds.\n    std::int64_t nowNanos{0};',
'    std::uint64_t wallMillis{0};':'    /// Captured Unix milliseconds for immutable lifecycle timestamps.\n    std::uint64_t wallMillis{0};',
'struct RuntimeProposal\n{':'/** @brief Returns an isolated image and effects that remain unpublished until WAL ACK. */\nstruct RuntimeProposal\n{',
'    RuntimeImage image;':'    /// Complete proposed successor image, without mutable owner bindings.\n    RuntimeImage image;',
'    std::vector<RuntimeCommandResult> results;':'    /// One outcome per ordered command, preserving positional correlation.\n    std::vector<RuntimeCommandResult> results;',
'    std::optional<TickRecord> replay;':'    /// Actual physical tick delta, absent when simulation remains frozen.\n    std::optional<TickRecord> replay;'
}
for a,b in replacements.items():
 if a not in s:raise RuntimeError('missing header anchor '+a)
 s=s.replace(a,b,1)
s=s.replace('''    static std::expected<RuntimeImage, RuntimeError> create(
        RoomId,''','''    /** @brief Creates the deterministic initial image without installing an owner.
     * @param[in] room Public room identity.
     * @param[in] incarnation Unique lifetime for this room identity.
     * @param[in] policy Frozen simulation bounds and timing policy.
     * @param[in] allocation Optional immutable managed-match cohort.
     * @param[in] createdWallMillis Captured creation time in Unix milliseconds.
     */
    static std::expected<RuntimeImage, RuntimeError> create(
        RoomId room,''').replace('''        RuntimePolicy,
        std::optional<RuntimeAllocation> allocation''','''        RuntimePolicy policy,
        std::optional<RuntimeAllocation> allocation''')
s=s.replace('''    static std::expected<void, RuntimeError>
    validate(const RuntimeImage&);''','''    /** @brief Checks the complete image and lifecycle invariants without advancing it.
     * @param[in] image Detached image to validate before installation or computation.
     */
    static std::expected<void, RuntimeError>
    validate(const RuntimeImage& image);''')
s=s.replace('''    static std::expected<RuntimeProposal, RuntimeError>
    step(const RuntimeImage&, const RuntimeCutoff&);''','''    /** @brief Evaluates one ordered cutoff against an unchanged base image.
     * @param[in] image Last authoritative image; never mutated by this call.
     * @param[in] cutoff Trusted membership, commands and captured clocks.
     * @return Detached candidate and effects that the caller publishes only after WAL ACK.
     */
    static std::expected<RuntimeProposal, RuntimeError>
    step(const RuntimeImage& image, const RuntimeCutoff& cutoff);''')
p.write_text(s)