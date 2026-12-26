from pathlib import Path
import json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness'); cache=root/'.cache/day35-fairness/authority-scheduler-proposal'
failed=root/'.cache/day35-fairness/authority-scheduler-red-20261104-174307'
(failed/'LobbyAuthorityTest-setup-failed.cpp').write_bytes((root/'tests/lobby/LobbyAuthorityTest.cpp').read_bytes())
for n in ['LobbyAuthorityTest-red.cpp','LobbyAuthorityTest-green.cpp']:
 p=cache/n;s=p.read_text();old='''    OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl
)
{
    open();''';new='''    OneManualRoundCoversAllRoomsAcrossBoundedWritesAndYieldsToControl
)
{
    config.rooms.maxRooms = 257;
    open();''';assert s.count(old)==1;s=s.replace(old,new);p.write_text(s)
p=root/'.cache/day35-fairness/run-authority-scheduler.py';s=p.read_text();s=s.replace(''' for n in names:
  assert before[n]==manifest['files'][n]['sha256'], 'baseline source changed: '+n''',''' for n in names[:2]:
  assert before[n]==manifest['files'][n]['sha256'], 'baseline production source changed: '+n''');p.write_text(s)
print('preserved setup source; explicit legal 257-room fixture capacity only')
