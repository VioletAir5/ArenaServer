# Repository transaction scope, 2026-10-28
User requests Account/Match repositories, transaction boundary and pool acquisition timeout.
Prior explicit user instruction forbids OpenSpec; this ignored local checklist anchors scope.

Requirements:
1. Persistence: parameterized Account and Match writes/reads, immutable typed records, full uint64 range and schema guards preserved; no migrations edited.
2. One shared transaction executor for fresh and pooled loans; only one COMMIT owner, known/unknown outcomes and existing retry budget preserved.
3. Database.run exposes transaction-scoped repositories; revoke on callback exit before commit/retry/return; reject scope/thread/nested/generator misuse. SQL-free account+player application workflow demonstrates callers.
4. Bounded SDK pool max_size/max_waiting and checkouttimeout clipped by remaining retry admission budget; loans returned exactly once, rollback/reset or quarantine broken/commitfailed sessions.
5. Real isolated PostgreSQL repeatable DB stop/restart, pool full/overload/close and commit failures, no borrowed or idle/aborted sessions after quiescence; no directSQL in businessproduction module.

Ownership: root transactions.py/database.py/application.py/assets extraction, oldAssetTest packageimport, requirements/README; protocol_dispatch repositories.py; connection_host RepositoryBoundaryTest.py andstorageCMake; admission review andpostcommitgraphsync.
Validation pending: focused3storageCTesttargets inclold100workerassetand20migrationregressions, finalsource diffreview, authorizedcommit/push, existinggraphincremental.
No automatic vault or prose-note synchronization requested.