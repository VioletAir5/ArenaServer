from pathlib import Path
from statistics import median
from collections import Counter
from fractions import Fraction
import hashlib
import json
import subprocess
import sys

out = Path(__file__).resolve().parent
root = out.parents[1]
sys.path.insert(0,str(root/'tests/lobby'))
import PublicFairnessController as controller

def read(p):
    return json.loads(Path(p).read_text())

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):
            h.update(b)
    return h.hexdigest()

c=read(out/'public-candidate.json')
run=Path(c['run']); fixture=Path(c['root'])
ev=run/'evidence.json'; a=run/'runtime-audit-formation.json'
e=read(ev); audit=read(a)
assert audit['evidence_sha256']==sha(ev) and e['controller_reaped']
assert audit['fixture_closed'] and audit['all_known_owned_births_gone']
assert not audit['public_result']['cleanup_errors']
assert sha(c['spec'])==e['spec_sha256']
pub=audit['public_result']; spec=read(c['spec'])
assert spec['measurement_setup_seconds']==pub['setup_guard_seconds']==360
assert spec['fixture']['max_run_seconds']==pub['whole_guard_seconds']==460
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
assert head==e['source_commit'] and not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True)
path=Path(spec['fixture']['observation_environment']['ARENA_NORMAL_ACK_REPORT_DIR'])
assert path.is_relative_to(fixture)
pr=pub.get('producer_evidence',{})
safe={k:pub[k] for k in (
 'failure_kind','full_day35_acceptance','original_load_gates','observer_heap_qualified','phases',
 'setup_playing_workers','setup_profile','setup_guard_seconds','whole_guard_seconds','cohort_elapsed_ns',
 'takeover_elapsed_ns','pre_arm_elapsed_ns','normal_p99_upper_nanos','normal_seen','original_hot_gate',
 'public_transport_complete','public_counts','public_errors','input_results','rss_observation_scope','rss_peak_observed_bytes','rss_samples') if k in pub}
if 'normal_warm_status' in pub:
    w=dict(pub['normal_warm_status'])
    if w['start_ns']:
        w['arm_to_T0_seconds']=(w['start_ns']-w['warm_ns'])/1e9
        w['measurement_seconds']=(w['end_ns']-w['start_ns'])/1e9
        w['tail_seconds']=(w['tail_ns']-w['end_ns'])/1e9
    safe['last_live_warm_status']={k:v for k,v in w.items() if not k.endswith('_ns')}
    safe['live_warm_status_scope']='Last successfully decoded live sample; the exact room count at T0 may differ.'
if pr.get('takeover'):
    assert pr['reaped'] and pr['group_gone'] and pr['parent_duplicate_closed']
    safe['producer_took_over_and_reaped']=True
sizes={name:sum(f.stat().st_size for f in (fixture/'logs').glob(name+'-*-0.log'))
       for name in ('lobby','gateway')}
sample=e['external_process_samples'];assert sha(sample['path'])==sample['sha256']
rss={}
process_samples=read(sample['path'])
for row in process_samples['samples']:
    for role,d in row['roles'].items():
        rss[role] = max(rss.get(role,0),d['rss_bytes'])
connection={k:int(x) for k,x in (v.split('=') for v in audit['gateway_admission'].split()[1:])}
res={
 'source_commit':head,'service_binary_release_sha256':e['release_evidence_sha256'],
 'controller_evidence_sha256':sha(ev),'runtime_audit_sha256':sha(a),
 'spec_sha256':e['spec_sha256'],'controller_exit':e['rc'],'elapsed_wall_seconds_with_cleanup':e['elapsed_seconds'],
 'outcome':safe,'rooms':audit['phase_counts'],'typed_request_errors':[r for r in audit['public_requests'] if r['code']],
 'cutoff_index':audit['cutoff_index'],
 'connection':connection,'sampled_peak_rss_bytes':rss,'service_log_bytes':sizes,'all_process_groups_closed':True,
 'normal_artifact':{'present':False},'hot_artifact':{'present':False}}
files=list(path.iterdir())
assert all(f.is_file() and not f.is_symlink() for f in files)
nl=[f for f in files if f.name.startswith('normal-ack-') and f.suffix=='.bin']
hl=[f for f in files if f.name.startswith('hot-offer-') and f.suffix=='.bin']
assert len(nl)<=1 and len(hl)<=1
if nl or hl:
    assert 'single-arm' in pub['phases']
    bind=controller.Binding(bytes.fromhex(pub['observation_nonce']),bytes.fromhex(pub['source_pin']),pub['lobby_pid'],pub['lobby_birth'])
    suffix=bind.nonce.hex()+'.bin'
    if nl:
        f=nl[0];assert f.name=='normal-ack-'+suffix
        raw=controller.read_artifact(path,f.name,215536)
        n=controller.decode_normal_artifact(raw,bind)
        s=n.status
        total,samples,over,overflow,lag,missing,invalid,saturated=n.histogram
        expected=tuple(map(tuple,pub['normal']));hot=tuple(pub['hot'])
        qualified=controller.normal_gate(n,expected,hot)
        diagnostics={
            'present':True,'sha256':sha(f),'decoded':True,'expected_samples':s.expected,'status_seen':s.seen,
            'status_missing':s.missing,'valid_warm_rooms_at_finalization':s.warm_rooms,'flags':s.flags,'errors':s.errors,
            'warmup_expired':bool(s.errors[2]&64),
            'histogram_total':total,'histogram_samples':samples,'histogram_over_10ms':over,'histogram_overflow':overflow,
            'histogram_aggregate_lag_ns':lag,'histogram_missing':missing,'histogram_invalid':invalid,'histogram_saturated':saturated,
            'stored_p99_ns':s.p99,'qualified_original_p99_upper_ns':qualified,'rooms_warm_flag_count_at_finalization':sum(row[7] for row in n.rows),
            'final_warm_scope':'A final warm count does not prove last warm ACK arrived before T0.'}
        gaps = [row[4] - row[3] for row in n.rows if row[4] and row[4] > row[3]]
        if gaps:
            diagnostics['nominal_ordinal_gap'] = {
                'room_count': len(gaps), 'min': min(gaps), 'median': median(gaps), 'max': max(gaps),
                'scope': 'Original due tick ordinals only; no ACK latency estimate'}
        if s.start and s.end:
            observed = [row for row in process_samples['samples']
                if s.start <= round(row['monotonic_seconds'] * 1e9) < s.end]
            if len(observed) > 1:
                first, last = observed[0], observed[-1]
                seconds = last['monotonic_seconds'] - first['monotonic_seconds']
                assert seconds > 0
                tick_rate = process_samples['clock_ticks_per_second']
                cores = {}
                for role, final in last['roles'].items():
                    initial = first['roles'].get(role)
                    if initial and (initial['pid'], initial['birth']) == (final['pid'], final['birth']):
                        delta = sum(final[k] - initial[k] for k in ('utime_ticks','stime_ticks'))
                        cores[role] = round(delta / tick_rate / seconds, 5)
                res['sampled_measurement_cpu'] = {'span_seconds': seconds, 'approximate_cores': cores}
        if samples:
            diagnostics['observed_fraction_of_expected']=float(Fraction(samples,s.expected))
        res['normal_artifact']=diagnostics
    if hl:
        f=hl[0];assert f.name=='hot-offer-'+suffix
        raw=controller.read_artifact(path,f.name,802128)
        h=controller.decode_hot_artifact(raw,bind)
        counts=h.status['counts']
        res['hot_artifact']={
            'present':True,'sha256':sha(f),'decoded':True,'flags':h.status['flags'],
            'actual_authority_offers':counts['offered'],'confirmed_in_window':counts['confirmedInWindow'],
             'mean_authority_offers_per_second_in_measurement':counts['confirmedInWindow']/60.0,
            'api_accepted':counts['apiAccepted'],'api_rejected':counts['apiRejected'],'wal_admitted':counts['walAdmitted'],
            'applied':counts['applied'],'completion_rejected':counts['completionRejected'],
            'audit_conservation':controller.hot_conservation(h),'original_6m_confirmed_offers':counts['confirmedInWindow']==6_000_000}
res['remaining_gate_scope']='Report identifies the observed original window and receipt coverage. Both load gates and the observer allocation bound require their own current verified evidence.'
p=out/'sanitized-cutoff-index-measurement.json'
p.write_text(json.dumps(res,ensure_ascii=False,indent=2)+chr(10))
print(json.dumps({'report':str(p),'sha256':sha(p),**res},ensure_ascii=False,indent=2))
