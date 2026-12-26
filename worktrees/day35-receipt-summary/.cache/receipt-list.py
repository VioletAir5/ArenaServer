from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
for p in sorted((root/'.cache').glob('*receipt*')):print(p)
for p in sorted((root/'.cache/receipt-summary-integrated').glob('*.py')):print(p)
for p in sorted((root/'.cache/day35-observability/publication-wake').glob('*.py')):print(p)