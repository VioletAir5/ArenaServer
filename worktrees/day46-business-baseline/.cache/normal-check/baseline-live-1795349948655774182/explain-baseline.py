from collections import Counter,defaultdict
from pathlib import Path
import hashlib,json,math,re,statistics,sys

base=Path(sys.argv[1])
run=base/'experiment'
report_dir=base/'variance-diagnosis'
report_dir.mkdir(mode=0o700,exist_ok=True)

def read(path):
    return json.loads(path.read_text())

def ref(path):
    return {'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

def q(values,p):
    return sorted(values)[math.ceil(len(values)*p/100)-1] if values else None

phase_re=re.compile(r'event=room_phase match_id=(\d+) room_id=(\d+) phase=(Playing|Settling) tick=(\d+)')
tick_re=re.compile(r'event=room_tick room_id=(\d+) incarnation=(\d+) tick=(\d+).*durable_ack_mono_ns=(\d+)')
rounds=[]
for i in range(1,6):
    target=run/f'trial-{i}'
    measure=target/'measurement'
    if not (target/'trial.json').is_file(): break
    summary=read(measure/'summary.json')
    origin=summary['origin_ns']
    lobby=target/'fixture-logs/lobby-1.log'
    ticks=defaultdict(dict)
    phases=defaultdict(dict)
    for line in lobby.open():
        if m:=tick_re.search(line):
            room,incarnation,index,nanos=map(int,m.groups())
            ticks[room][index]=nanos
        elif m:=phase_re.search(line):
            _,room,phase,index=m.groups()
            phases[int(room)][phase]=int(index)
    room_durations=[]
    tick_intervals=[]
    for room, values in ticks.items():
        borders=phases[room]
        start=values.get(borders.get('Playing'))
        finish=values.get(borders.get('Settling'))
        if start is None or finish is None or start < origin:
            continue
        room_durations.append(finish-start)
        for index in range(borders['Playing'],borders['Settling']):
            if index in values and index+1 in values:
                tick_intervals.append(values[index+1]-values[index])
    rtt=defaultdict(list)
    attempts=Counter()
    failures=Counter()
    sources=[]
    for trace in sorted(measure.glob('[0-9]*/requests.jsonl')):
        for line in trace.open():
            event=json.loads(line)
            name=event['phase']
            attempts[name]+=1
            start=event.get('send_started_ns')
            recv=event.get('reply_received_ns')
            if start is not None and recv is not None:
                rtt[name].append(recv-start)
            if event['outcome']!='ok':
                failures[(name,event['outcome'],event.get('code'))]+=1
    points={k:summary['successful_scenario_latency_ns'][k] for k in ('login','match','battle','reconnect')}
    raw_phase={key:{'p50_ns':q(values,50),'p95_ns':q(values,95),'p99_ns':q(values,99),'sample_count':len(values)}
               for key,values in rtt.items()}
    rounds.append(dict(
        trial=i,manifest=ref(run/'manifest.json'),client_summary=ref(measure/'summary.json'),lobby_log=ref(lobby),
        observed_battle_ticks={'rooms_with_play_and_settle':len(room_durations),'interval_count':len(tick_intervals),
            'playing_span_p50_ns':q(room_durations,50),'playing_span_p95_ns':q(room_durations,95),
            'playing_span_p99_ns':q(room_durations,99),'consecutive_tick_gap_p95_ns':q(tick_intervals,95)},
        raw_request_rtt=raw_phase, client_milestones=points, request_attempts=dict(attempts),
        request_failures=[dict(phase=k[0],outcome=k[1],code=k[2],count=v) for k,v in failures.items()],
        shared_host_cpu_busy_fraction=summary['shared_host_cpu_busy_fraction']))
output=dict(completed=len(rounds),rounds=rounds,scope='Independent alignment using monotonic Lobby ACK and client send timestamps.',
            caveats=[
                'The sample p99 of fewer than 100 successes is the maximum under nearest rank.',
                'Per-phase public RTT includes remote processing and does not by itself isolate Auth, Storage or a particular WAL write.',
                'Only observed Playing and Settling transitions fully inside measurement were used for playing span.'
            ])
formal=run/'analysis/baseline.json'
if formal.is_file() and len(rounds)==5:
    gate=read(formal)
    output['formal_report']=ref(formal)
    output['failed_variance_gates']=gate['failed_variance_gates']
    for name,value in gate['statistics'].items():
        observed=value['values']
        if len(observed)==5 and all(x is not None for x in observed):
            independent=100*statistics.stdev(observed)/statistics.mean(observed)
            assert math.isclose(independent,value['sample_cv_percent'],abs_tol=1e-10)
    output['sample_cv_percent']={name:value['sample_cv_percent'] for name,value in gate['statistics'].items()}
path=report_dir/f'{len(rounds)}-trial-alignment.json'
path.write_text(json.dumps(output,indent=2)+'\n')
for item in rounds:
    print(item['trial'],
        {k:round(v/1e6,2) if k.endswith('_ns') and v is not None else v for k,v in item['observed_battle_ticks'].items()},
        {'battle_milestone_p99_ms':round(item['client_milestones']['battle']['p99']/1e6,2)},
        item['request_failures'])
print(path)
