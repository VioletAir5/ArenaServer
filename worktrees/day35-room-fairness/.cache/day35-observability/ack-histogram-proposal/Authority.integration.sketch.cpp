// NOT SELECTED: initial internal-Stats histogram alternative. Preferred A
// is the stack observer patch in on-auto-ack.minimal.patch/cohort-closure.json.
// CACHE-ONLY integration outline, not an applied patch.
// Add AutoAckHistogram autoAckLatency to LobbyAuthority::Stats.
// Keep existing autoApplied, debt, last/max fields; no protocol/WAL schema change.
//
// Sampling site: completeScheduling(batch, acknowledged), for EACH pending
// automatic cutoff whose logical is covered by canonical image.logicalTick,
// before pending.reset(). Keep the exact original pending.due. Never sample
// ingress ACK, Worker compute completion, Co completion delivery, or polled last.
//
// Existing ScheduledAdmission::due is mandatory. A known automatic ACK with
// unavailable due increments missingDue and invalidates the run, never bin0.
// ack<due/unrepresentable duration increments invalidLag then fails closed.
// Normal path records one exact nanosecond lag before pending.reset().
// No pending is not proof of a 0ns automatic ACK: require independent due
// cohort/debt/provenance checks to detect a missing obligation. A counter
// alone cannot discover an erased provenance mapping.
//
// Use the existing acknowledged=Clock::now() once per canonical publication.
// It is after physical ACK delivery, exact WAL transition proof, directory
// publication and published.store; conservatively name it
// "original due to canonical ACK observed/published", not fdatasync instant.
// Every room in the batch shares this endpoint but has its own original due.
//
// Proposed locking: move existing Stats mutex lock before the existing
// schedules scan and retain it through aggregate counters. No duplicate lock.
// Owner remains sole schedule mutator. Stats readers wait for this bounded
// existing scan. No local zeroed array, per-room locks, 116-bin merge, atomic
// array, extra room scan, metrics thread, timer, allocation, fd or I/O.
//
// Successful unsaturated accounting:
// autoApplied == sampleCount + missingDue + invalidLag
// sampleCount == sum(finite buckets) + overflow
// over10ms == sum(tail buckets) + overflow
// Failed admission/unproven WAL does not become a successful sample.
// Any failed Authority/bookkeeping invalidates the run, even if a prefix
// of an ACK batch was classified. Do not hide that prefix behind a P99.
//
// Formal runner gap: Stats snapshots give ACK-window deltas only. They cannot
// independently reconstruct the finite measurement due cohort. Runner must
// track each room/generation/ordinal/original due in its chosen interval,
// match each to canonical Apply ACK and drain every tail obligation. Unfinished
// due stays failure/debt; a pretty histogram with omitted slow work is invalid.
// Do not expose a valid Day35 P99 until that independent cohort evidence exists.
