from pathlib import Path
import hashlib
import json
import os
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from services.storage import server

destination = Path(os.environ.pop('ARENA_TEST_TRACE_RECEIPTS'))
observe = {'account.find', 'player.get', 'match.allocate_ids', 'match.save_result',
           'match.get', 'settlement.get'}
original = server.StorageService
remaining = 256

def witness(method, handler):
    async def run(payload, context):
        global remaining
        result = await handler(payload, context)
        if remaining == 0:
            raise AssertionError('private trace receipt capacity exhausted')
        remaining -= 1
        parent = context.trace_parent
        digest = hashlib.sha256(parent.value.encode('ascii')).hexdigest() if parent else None
        row = {'method': method, 'service_path': context.service_path, 'trace_sha256': digest}
        with destination.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row, separators=(',', ':')) + '\n')
        return result
    return run

class ObservedStorage(original):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for method in observe.intersection(self.handlers):
            self.handlers[method] = witness(method, self.handlers[method])

server.StorageService = ObservedStorage
raise SystemExit(server.main())
