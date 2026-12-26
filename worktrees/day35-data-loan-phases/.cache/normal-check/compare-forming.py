from pathlib import Path
import collections,datetime,hashlib,json,re,sys
r=Path(__file__).resolve().parents[3]
a=r/"day35-ready-reclaim-batch/.cache/normal-check"
b=r/"day35-data-loan-phases/.cache/normal-check"
c=r/"day35-ready-reclaim-batch/.cache/normal-check-loan-control"
d=r/"day35-data-loan-phases/.cache/normal-check-loan-repeat"
def load(path): return json.loads(path.read_text())
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def inspect(d,closed):
    pin=load(d/'public-candidate.json')
    run=Path(pin['run'])
    root=Path(pin['root'])
    ev=load(run/'evidence.json')
    pattern=re.compile(r'^\[([^\]]+)\].*event=room_phase .*?phase=(\w+)')
    events=collections.defaultdict(list)
    log=next((root/'logs').glob('lobby-*.log'),None)
    if log:
        for line in log.read_text(errors="replace").splitlines():
            if match:=pattern.match(line):
                events[match.group(2)].append(datetime.datetime.fromisoformat(match.group(1)))
    for stamps in events.values():
        stamps.sort()
    start=events['Forming'][0] if events['Forming'] else None
    summary={'source_commit':ev['source_commit'],'state':ev['status'],'elapsed_seconds':ev.get('elapsed_seconds'),
             'progress_from_first_forming_wall_ms':{phase:{n:round((stamps[n-1]-start).total_seconds()*1000)
                 for n in (1,50,100,150,175,190,195,197,200,250,300,339,400,600,900,1001) if n<=len(stamps)}
                 for phase,stamps in events.items() if start and stamps},'phase_counts':{k:len(v) for k,v in events.items()}}
    if not closed:
        return summary
    audit=load(run/'runtime-audit-dual-splice.json')
    assert audit['all_known_owned_births_gone'] and audit['fixture_closed']
    proc=load(run/'process-samples.json')
    lo=load(run/'lobby-thread-samples.json')
    nr={44:'MatchStatus',54:'RoomReady',56:'RoomStatus'}
    summary.update(run_evidence_sha256=sha(run/'evidence.json'),run=str(run),closed=True,
                   audit_sha256=sha(run/'runtime-audit-dual-splice.json'),
                   admission=audit['gateway_admission'],
                   timed_out=sorted((nr[row['msg']],row['count']) for row in audit['public_requests'] if row['msg'] in nr and row['code']==1004),
                   rss_sampled_peak_bytes={role:max((row['roles'].get(role,{}).get('rss_bytes',0) for row in proc['samples']),default=0)
                                            for role in ('gateway','lobby','room-a','room-b','auth','storage','postgres')},
                   process_sample_error_counts=proc['sampling_error_counts'],
                   lobby_thread_sample_errors=lo['errors'],
                   journal_headers=audit['wal_headers_only_no_business_values'],
                   lobby_log_sha256=sha(log),service_stop=json.loads(log.read_text().splitlines()[-1]),
                   original_load_gates=bool(audit['public_result'].get('original_load_gates')),
                   controller_resources_before=ev['resources_before'],controller_resources_after=ev['resources_after'])
    return summary
materialized={'initial_parent':inspect(a,True),'phase_credits_candidate':inspect(b,True),'repeated_parent':inspect(c,True),
              'repeated_phase_credits':inspect(d,'--closed' in sys.argv)}
if '--closed' in sys.argv:
    data={'scope':'Same unchanged Day35 profile, normal serial runs; wall clock milestone differences are descriptive, sampling can miss RSS peaks',
          'causality':'Two runs per version under an unchanged profile cannot isolate a source-level cause for timing failures without stage timing and Data credit observations',
          **materialized}
    out=Path(__file__).resolve().parent/'public-forming-comparison.json'
    out.write_text(json.dumps(data,indent=2)+'\n')
    print(out,sha(out))
print(json.dumps({k:{n:v for n,v in z.items() if n not in ['journal_headers','service_stop']} for k,z in materialized.items()},indent=2))
