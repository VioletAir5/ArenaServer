from pathlib import Path
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=r/'.cache/weak-record-release/weak-f0ba326f/audit-component-wal.py';print(p.read_text()[:13000])
p=r/'.cache/day35-managed-formal-entry/run-smoke-20261105-234325/state/state/lobby/authority.wal';print('WAL',p.exists(),p.stat().st_size if p.exists() else None)