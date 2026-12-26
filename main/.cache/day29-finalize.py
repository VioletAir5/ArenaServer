from pathlib import Path
import subprocess
import sys
import json
root=Path('/home/wzt/ArenaServer')
def git(*args):
    return subprocess.run(['git',*args],cwd=root,check=True,text=True,capture_output=True).stdout
owned=[
'services/gateway/app/main.cpp',
'services/gateway/include/net/LoginHandler.h',
'services/gateway/include/net/MessageRegistry.h',
'services/gateway/include/net/OnlineRegistry.h',
'services/gateway/include/net/RequestDispatcher.h',
'services/gateway/include/net/RoomHandler.h',
'services/gateway/include/net/RoomService.h',
'services/gateway/include/net/PersistentStorage.h',
'services/gateway/include/net/RequestExecution.h',
'services/gateway/src/net/LoginHandler.cpp',
'services/gateway/src/net/MatchmakingService.cpp',
'services/gateway/src/net/OnlineRegistry.cpp',
'services/gateway/src/net/RequestDispatcher.cpp',
'services/gateway/src/net/RoomHandler.cpp',
'services/gateway/src/net/RoomService.cpp',
'services/gateway/src/net/PersistentStorage.cpp',
'services/gateway/src/net/RequestExecution.cpp',
'services/match/include/match/MatchQueue.h',
'services/match/src/MatchQueue.cpp',
'services/storage/migrate.py',
'services/storage/repositories.py',
'services/storage/server.py',
'services/storage/migrations/005_result_controls.up.sql',
'services/storage/migrations/005_result_controls.down.sql',
'shared/proto/storage.proto',
 'tests/auth/OnlineProtocolTest.cpp',
 'tests/auth/OnlineRegistryTest.cpp',
 'tests/gateway/net/MessageDispatchTest.cpp',
 'tests/gateway/net/AuthTestProfile.h',
 'tests/gateway/net/PersistentStorageTest.cpp',
 'tests/match/MatchQueueTest.cpp',
 'tests/room/RoomServiceTest.cpp',
 'tests/storage/CMakeLists.txt',
 'tests/storage/StorageMigrationTest.py',
 'tests/storage/AssetTransferTest.py',
 'tests/storage/RepositoryBoundaryTest.py',
 'tests/storage/StorageRpcTest.py',
 'tests/storage/PersistentGatewayTest.py']
changed=set(git('diff','--name-only').splitlines())
if not changed.issubset(owned):
    raise SystemExit('Unexpected tracked changes: '+repr(changed-set(owned)))
if git('diff','--cached','--name-only').strip():
    raise SystemExit('Existing staged work requires inspection')
git('diff','--check')
(root/'build/day29-owned-files.json').write_text(json.dumps(owned,indent=2)+'\n')
print('Checked '+str(len(owned))+' owned files; unrelated untracked directories remain untouched.')
if '--commit' in sys.argv:
    for name in ('repository-boundary','storage-migration','storage-rpc','persistent-gateway','day29-explain'):
        report=json.loads((root/'build/tests/storage'/f'{name}-report.json').read_text())
        if not report.get('passed'):
            raise SystemExit('Acceptance failed: '+name)
    if '100% tests passed, 0 tests failed' not in (root/'build/day29-debug-acceptance.log').read_text():
        raise SystemExit('Normal acceptance not passed')
    message=root/'.cache/day29-commit-message.txt'
    message.write_text('feat(gateway): persist matches and recover durable settlements\n\n'
        'Fence asynchronous authentication by request lifetime, reserve durable ticket IDs, '
        'and commit full frozen match facts before publishing Room results. Serialize absent '
        'match result identities inside the repository to prevent speculative-insert '
        'and mutable unique-index lock cycles.\n\n'
        'Persist bounded result retry budgets across Gateway crashes, support authorized '
        'historical result lookup, and run an optional deduplicated outbox publisher.\n\n'
        'Keep contention acceptance aligned with terminal lock_timeout classification. '
        'Advance transport fixture JWT time using steady elapsed time so host wall-clock '
        'corrections cannot put freshly issued test tokens in the future. Production '
        'JWT validation and transaction retry budgets are unchanged.\n')
    git('add','--',*owned)
    git('diff','--cached','--check')
    print(git('commit','-F',str(message)))
    print(git('rev-parse','HEAD').strip())
    print(git('push','origin','main'))