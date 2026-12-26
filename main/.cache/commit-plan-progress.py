from pathlib import Path
import subprocess
root=Path('/home/wzt/ArenaServer')
log=(root/'build/normal-acceptance.log').read_text()
assert '100% tests passed, 0 tests failed out of 683' in log, 'normal acceptance not green'
subprocess.run(['git','diff','--quiet'],cwd=root,check=True)
subprocess.run(['git','diff','--cached','--check'],cwd=root,check=True)
message='feat(storage): add Redis cache, settlement outbox and internal RPC workers\n\nAdd bounded cache-aside, atomic reward receipts and fenced at-least-once delivery. Expose typed storage RPC with deadline/cancellation ownership, durable match IDs and a native C++ client.\n\nKeep funded-transfer acceptance aligned with bounded retry semantics while preserving concurrent and final conservation oracles. Warm valid UBSan RTTI paths before real EMFILE tests; retain all resource-exhaustion checks.\n\nValidation: 683 normal CTests; Debug and Release builds; 12 Release RPC lifecycle tests; repository clang-format checks.'
subprocess.run(['git','commit','-m',message],cwd=root,check=True)
subprocess.run(['git','rev-parse','HEAD'],cwd=root,check=True)