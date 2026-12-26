/** @file @brief CACHE-ONLY preferred API/integration sketch, not applied. */
// See on-auto-ack.minimal.patch, bound to its exact input SHA in manifest.
// No full Authority.cpp overlay is prepared or used.
//
// Public surface: borrowed AutoAckObservation (~48B LP64) plus optional
// Config.onAutoAck and Stats.autoAckObservationFailures.
// No new generation id/counter: reuse (Authority instance,RoomIdentity,firstDue).
// No product histogram epoch FSM. The benchmark owns the preallocated histogram.
//
// Event order:
// physical ACK -> exact proof -> migration.publish -> published.store ->
// existing room loop computes original lag -> ++local applied ->
// copy stack event -> pending.reset -> hook outside mutex ->
// catch into local batch failures -> original one-lock aggregate Stats update.
// Hook sees the new immutable snapshot, but may see this batch's OLD aggregate
// autoApplied/last/max Stats. Event delivery is not a counter synchronization
// barrier. Final counters are checked only after owner/physical drain.
// Callback failure never escapes, rolls back publication, or skips ACK counts.
// Missing firstDue produces an observation failure, not a fabricated fast ACK.
//
// Empty observer: existing loop/aggregation, no event object, allocation,
// callback, new lock, extra room scan, thread, timer, fd or I/O.
// Enabled observer: fixed stack event and nonblocking preallocated collector.
// No extra per-ACK source lock and no event vector. Setup callable capture may
// allocate off the ACK hot path; benchmark observer state outlives drain.
//
// Reentrancy scope:
// stats() is permitted and cannot deadlock because this hook holds no Stats
// lock. snapshot() already sees canonical publication. Existing submit,
// requestTick and stop only post/queue owner work and cannot synchronously
// mutate schedules inside this iteration. Observer contract is read-only,
// nonblocking; do not recursively pump/wait, destroy its owned runtime, retain
// the borrowed reference, or hold Authority through a capture cycle.
//
// Generation reuse theorem:
// Assume one live Authority instance, real nonregressing steady clock, finite
// nonsaturated due arithmetic and every expected room has a real warmup ACK.
// For that generation: old firstDue<=old due<=warmACK.
// Any subsequent cell recreation assigns new firstDue=nextDueAfter(origin,now),
// strictly >recreation now>=warmACK, so new firstDue>old firstDue.
// Thus unchanged RoomIdentity+firstDue identifies this warmed generation.
// Before a first ACK, same-grid cell recreation could reuse firstDue: this API
// intentionally does not claim to distinguish that case. Warmup establishes the
// binding; no new/unknown/changed room or firstDue is allowed after arming.
// Authority restart is separately rejected by benchmark instance identity.
