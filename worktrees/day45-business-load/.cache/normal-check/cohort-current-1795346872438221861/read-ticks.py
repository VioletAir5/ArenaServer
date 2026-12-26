from collections import defaultdict
import json,re,sys
from pathlib import Path

path = Path(sys.argv[1])
source = path / 'fixture-logs/lobby-1.log'
summary = json.loads((path/'client/summary.json').read_text())
origin = summary['origin_ns']
previous = {}
measurements = defaultdict(list)
terminal = {}
for line in source.open():
    if match := re.search(r'event=room_tick room_id=(\d+) incarnation=(\d+) tick=(\d+).*durable_ack_mono_ns=(\d+)', line):
        room, incarnation, tick, when = map(int, match.groups())
        key = room, incarnation
        last = previous.get(key)
        if last and tick == last[0] + 1:
            measurements[(when-origin)//10_000_000_000].append(when-last[1])
        previous[key] = tick, when
    elif line.startswith('{'):
        entry = json.loads(line)
        for fields in ('lobby_room_input_mux', 'lobby_room_input_admission', 'stopped'):
            if fields in (entry.get('event'),entry.get('state')):
                terminal[fields] = entry
output = {}
for bucket, samples in measurements.items():
    samples.sort()
    output[str(bucket*10)] = {
        'count': len(samples), 'gap_ns_p50': samples[(len(samples)+1)//2-1],
        'gap_ns_p99': samples[(len(samples)*99+99)//100-1], 'gap_ns_max': samples[-1]}
result = {'clock': 'same host monotonic clock',
          'metric': 'gap between final durable ACKs of adjacent ticks for the same room, not lateness versus tick due',
          'bucket_seconds_from_arrival_origin': 10, 'buckets': output,
          'terminal_input_mux': terminal.get('lobby_room_input_mux'),
          'terminal_input_admission': terminal.get('lobby_room_input_admission'),
          'shutdown_summary': {key:terminal['stopped'][key] for key in ('matched_pairs','room_ticks','settlements_committed')}}
(path/'durable-tick-spacing.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result))
