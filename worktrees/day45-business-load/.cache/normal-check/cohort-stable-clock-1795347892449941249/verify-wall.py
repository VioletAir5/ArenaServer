from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

base, stable = (Path(value).resolve() for value in sys.argv[1:])
old = base/'sustained'
new = stable/'sustained'

def read(path):
    return json.loads(path.read_text())

def ref(path):
    return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())

def traces(source):
    with source.open() as rows:
        for raw in rows:
            yield json.loads(raw)

client = old/'client'
failed = next(row for row in traces(client/'cohorts.jsonl') if row['state'] == 'business_failed')
assert failed['cohort'] == 17 and failed['result']['reason'] == 'business_call_failed'
case = client/str(failed['cohort'])/'requests.jsonl'
rows = list(traces(case))
failure = next(row for row in rows if row['phase'] == 'resume')
assert (failure['code'], failure['bot'], failure['connection_generation']) == (1003,0,2)
prior = [row for row in rows if row['bot'] == 0 and row['connection_generation'] == 1]
first = prior[0]
assert first['phase'] == 'login' and first['code'] == 0
pattern = re.compile(r'^\[([^]]+)\].*event=request_(start|end) connection_id=(\d+) request_id=(\d+) msg_id=(\d+) code=(\d+) ')
gateway = old/'fixture-logs/gateway-1.log'
events = defaultdict(list)
failure_ids = []
with gateway.open() as lines:
    for line in lines:
        match = pattern.search(line)
        if not match:
            continue
        wall, event, conn, request, message, code = match.groups()
        conn, request, message, code = map(int,(conn,request,message,code))
        events[conn].append((wall,event,request,message,code))
        if event == 'end' and (request,message,code) == (1,10,1003):
            failure_ids.append(conn)
signature = [(row['request_id'],row['message'],row['code']) for row in prior]
candidates = [conn for conn, group in events.items()
              if [event[2:] for event in group if event[1]=='end'] == signature]
lobby = old/'fixture-logs/lobby-1.log'
player = 70001 + 2 * failed['cohort']
installation = re.findall(r'^\[([^]]+)\].*event=session_install player_id=' +
                          str(player) + r' connection_id=\d+ epoch=\d+ session_id=\d+ resumed=false$',
                          lobby.read_text(), re.M)
assert len(installation)==1, installation
def interval(connection):
    return [event[0] for event in events[connection] if event[2:]==(1,10,0)]
candidates = [conn for conn in candidates if interval(conn)[0] <= installation[0] <= interval(conn)[1]]
assert candidates == [52] and failure_ids == [56], (candidates, failure_ids)
login_event = [event for event in events[52] if event[2:]==(1,10,0)]
resume_event = [event for event in events[56] if event[2:4]==(1,10)]
assert len(login_event) == len(resume_event) == 2
as_datetime = lambda wall: datetime.fromisoformat(wall).replace(tzinfo=timezone.utc)
login_second = int(as_datetime(login_event[0][0]).timestamp())
resume_second = int(as_datetime(resume_event[0][0]).timestamp())
assert login_second == int(as_datetime(login_event[1][0]).timestamp())
assert resume_second == int(as_datetime(resume_event[1][0]).timestamp())
assert resume_second + 1 == login_second
wall_delta = int(round((as_datetime(resume_event[1][0])-as_datetime(login_event[1][0])).total_seconds()*1e9))
steady_delta = failure['terminal_ns']-first['terminal_ns']
offset_movement_ns = wall_delta-steady_delta
assert steady_delta > 1_000_000_000 and offset_movement_ns < -2_000_000_000
cpp = Path.cwd().parent/'day37-production-integration'
jwt = cpp/'services/auth/src/JwtTokens.cpp'
text = jwt.read_text()
assert all(word in text for word in ('number("iat", issued)', 'number("nbf", issued)',
                                      '*issued > current || *notBefore > current'))
prior_verification = read(old/'verification.json')
match_plan = read(client/'plan.json') == read(new/'client/plan.json')
retest = read(new/'verification.json')
assert prior_verification['binary_pin'] == retest['binary_pin']
assert match_plan and read(new/'fixture.json')['clock_fixture'] is True and retest['graceful']
assert retest['summary']['states']=={'passed':48}
assert retest['summary']['sample_loss']==0
assert retest['summary']['arrival_rate_error_fraction']==retest['summary']['worst_input_arrival_error_fraction']==0
assert retest['persisted']==dict.fromkeys(('matches','matched_expected_pair','committed_settlements','outbox_rows'),48)
assert retest['summary']['planned_inputs_sampled']==384 and retest['hdr_check']['logs']==16
report = {
    'affected_case':ref(case),'matched_gateway_events':ref(gateway),'lobby_install_event':ref(lobby),'jwt_source':ref(jwt),
    'initial_login_envelope':login_event,'failed_resume_envelope':resume_event,
    'realtime_elapsed_ns':wall_delta,'monotonic_elapsed_ns':steady_delta,
    'inferred_host_clock_offset_change_ns':offset_movement_ns,
    'interpretation':'A clock step separates the matched requests. Their civil windows lie on opposite sides of the signed token iat/nbf boundary. The actual credential and signing key were never copied to artifacts.',
    'matched_test_plan':match_plan, 'matched_binary_manifest':retest['binary_pin'],
    'verification':ref(new/'verification.json'),'effective_fixture':ref(new/'fixture.json'),
    'binary_source':retest['binary_source'],'completed':48,
    'unchanged_security_validation':True,'qualification':'shared stable civil clock; original host-clock failure retained'
}
(stable/'wall-clock-verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report))
