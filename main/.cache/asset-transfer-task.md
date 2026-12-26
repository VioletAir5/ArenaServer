# Asset transfer scope, 2026-10-27

User scope: implement concurrent asset transfer, classify serialization/deadlock and bounded jitter retries. No OpenSpec per previous explicit user instruction; this ignored local checklist records implementation scope only.

Acceptance scenarios:
- 100 concurrent workers execute funded transfers against real PostgreSQL; exact receipt-derived balances and per-item totals agree, quantities never negative.
- One stable UUID permits exactly one successful transfer and compares the full command on replay; rejected requests roll back all writes and are not durably remembered.
- Fresh SERIALIZABLE transaction owns receipt+debit+credit; missing destination can be created, signed bigint and revision overflow rejected.
- Real40001 and40P01 abort and retry complete work on a fresh connection, including commit errors; other classes not blindly retried.
- max_attempts includes first execution; monotonic retry-admission budget includes SQL,connection,cleanup,sleep; exponential full jitter cap; no next attempt after deadline. Sync driver is not hard cancellation.
- Known business/SQL errors are categorized; lost commit acknowledgment is outcome_unknown, never automatically replayed.
- Additive002 migration preserves001 bytes and accepts deployed001 history; atomic reverse down restores empty business schema.

Ownership:
- Root: services/storage/assets.py, requirements.txt,002 up/down, README and requested retry-budget note.
- protocol_dispatch: migrate.py,StorageMigrationTest.py.
- connection_host: AssetTransferTest.py,CMakeLists.txt.
- admission: read-only independent correctness review.

Validation: first real smoke passed. Formal assets test,20migration cycles,final diff review and graph sync after authorized commit pending.
