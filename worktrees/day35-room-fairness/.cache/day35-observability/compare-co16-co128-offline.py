from pathlib import Path
import json,csv,collections,statistics,hashlib,re,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/typed-path-readonly'
specs={'Co16':('release66-20261106-005457',704,871),'Co128':('co128-20261106-011732',678,822)}
result={}
for label,(name,lo,hi) in specs.items():
    run=root/'.cache/release66-diagnostic'/name
    walout=out if label=='Co16' else out/'co128'
    wf=json.loads((walout/'wal-path-frames.json').read_text())
    frames=[f for f in wf if lo<f['revision']<=hi]
    apps=[f['logical_advances'] for f in frames if f['logical_advances']]
    rows=list(csv.DictReader((run/'measurement/rooms.csv').open()))
    resources=list(csv.DictReader((run/'measurement/resources.csv').open()))
    measure=[r for r in resources if r['phase']=='measurement']
    warm=next(r for r in resources if r['phase']=='warmup_done')
    closed=next(r for r in resources if r['phase']=='physical_closed')
    lines=(run/'run.log').read_text().splitlines()
    keylines={prefix:next(l for l in lines if l.startswith(prefix)) for prefix in ['WARMUP','MEASUREMENT','ACTUAL_STATE','RESULT','PHYSICAL_BARRIER','ARCHIVE_CLOSED']}
    def numbers(line):
        return {key:int(value) for key,value in re.findall(r'(\w+)=(\d+)',line)}
    state=numbers(keylines['ACTUAL_STATE']);measurement=numbers(keylines['MEASUREMENT'])
    final=numbers(keylines['RESULT']);warmline=numbers(keylines['WARMUP'])
    cols=['fd','rss_kb','authority_pending','authority_room_pending','write_inflight','coord_jobs','coord_rpc','coord_wal','worker_a_jobs','worker_b_jobs','worker_a_peers','worker_b_peers','archive_controller_pending','archive_controller_bytes','archive_store_pending','archive_published_groups']
    result[label]={
        'name':name,'measurement_revisions':[lo+1,hi],'warmup_requests':warmline['requests'],
        'warmup_all_physical_loans_zero':all(int(warm[c])==0 for c in ['authority_pending','authority_room_pending','write_inflight','coord_jobs','coord_rpc','coord_wal','worker_a_jobs','worker_b_jobs','worker_a_peers','worker_b_peers','archive_controller_pending','archive_controller_bytes','archive_store_pending','archive_store_bytes']),
        'warmup_logical_total':sum(int(r['base_logical']) for r in rows),
        'warmup_per_room_logical':dict(collections.Counter(r['base_logical'] for r in rows)),
        'warmup_archive_published_groups':int(warm['archive_published_groups']),
        'warmup_archive_files':int(warm['archive_files']),
        'capture_durable':measurement['durable_logical'],'missing':measurement['missing'],
        'room_delta':dict(collections.Counter(r['durable_logical'] for r in rows)),
        'capture_pending_tick_inbox':state['cutoff_items'],
        'authority_rejected_cumulative_through_capture':state['rejected'],
        'co_rejected_cumulative_including_warmup':state['coord_rejected'],
        'co_rejected_measurement_delta':None,
        'measurement_WAL_frames':len(frames),'full_frames':sum(f['kind']=='full_core_meta' for f in frames),
        'room_only_frames':sum(f['kind']=='room_namespace_only' for f in frames),
        'apply_frames':len(apps),'apply_batch_mean':statistics.mean(apps),
        'apply_batch_median':statistics.median(apps),'apply_batch_max':max(apps),
        'typed_apply_total':sum(f['logical_advances'] for f in frames if f['kind']=='room_namespace_only'),
        'all_frame_bytes':sum(f['frame_bytes'] for f in frames),
        'core_meta_bytes':sum(f['core_bytes']+f['meta_bytes'] for f in frames),
        'measurement_resource_samples':len(measure),
        'measurement_sample_span_ns':int(measure[-1]['mono_ns'])-int(measure[0]['mono_ns']),
        'measurement_sample_peaks':{c:max(int(r[c]) for r in measure) for c in cols},
        'measurement_sample_medians':{c:statistics.median(int(r[c]) for r in measure) for c in cols},
        'warning_or_error_logs':sum(any(t in l for t in ['[warn]','[warning]','[error]']) for l in lines),
        'final_result':final,'final_loans_sample':closed,
        'close_not_measurement':{'WAL_final_logical_total':sum(f['logical_advances'] for f in wf),
            'WAL_final_tick_backlog':sum(f['admitted_advances']-f['logical_advances'] for f in wf)},
        'raw_clocks':json.loads((run/('diagnostic-summary.json' if label=='Co16' else 'evidence.json')).read_text()).get('native_raw_clock' if label=='Co16' else 'raw_clocks'),
        'status_origin_gap':'No per-method status/cause or warmup cumulative-reject snapshot saved. No Worker dropped/ops/bytes/computing series in resources. Cannot assert575 is2sRPC deadlines or Worker admission overload.',
    }
a=(root/'.cache/release66-diagnostic/release66-20261106-005457/native-release66-manual2s.cpp').read_bytes()
b=(root/'.cache/release66-diagnostic/co128-20261106-011732/native-release66-co128-manual2s.cpp').read_bytes()
assert b.replace(b'co.maxInflight=128',b'co.maxInflight=16')==a
data={
'scope':'OFFLINE READONLY comparison; same66a Release closure, same helpermaxBatch128. Service maxBatch64 is a separate scope; not formal automatic/hot/P99 acceptance.',
'source_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),
'actual_helper_only_change':{'reverse_patch_exact':True,'literal':'co.maxInflight=16 ->128',
'old_source_SHA':hashlib.sha256(a).hexdigest(),'new_source_SHA':hashlib.sha256(b).hexdigest()},
'results':result,
'interpretation':[
'H2 naive prediction (raising16 to128 alone grows canonical batches/throughput) is contradicted in these actual runs: batchmedian16->7, actualACK1847->705 while sampledRPC/FD balloon.',
'H2 physical-window effects are not mathematically disproved: higherconcurrency may mediate owner scheduling cost/native transport queueing and rejection, defeating batching. Status/lifetime origin is unmeasured; do not label it provenWorker/RPC overload.',
'Both warmup quiet loan snapshots zero but baseline logical/replay archive state differ due actualwarmup97 vs128pulses. SuccessfulApply batches remain actualnamespace-only in newrun, so regression is not legacy/Core reuse accidentally disabled.',
'41->39fullframes and5.425MB->5.161MBCore/meta are broadly similar fixed maintenance work. Byte volume is not CPUtime; this alone cannot identify slowerCo128.',
'Co.jobs counts running+transports (sourceRoomCoordinator410-425), so504/512 samples are not504/512distinctroom kernel mutations. Worker sampledjobs4/3max does not prove sustained32-job or4CPU-slot saturation.',
'Co rejected2->575 is cumulativeincludingwarmup and no status buckets; no measurementdelta available. Zero warn/error logs, zeroAuthorityreject, stableclock and0epochchurn do not reveal native callback statuses.',
'Never add shutdown logical4383/3623 to2scapture1847/705. Finalphysicalloans0 coexist with canonicalpendingtick991/1000. All40000offeredopportunities remain unmet; manualcoalescing is not durable automaticcohort debt.'],
'next_measurement_recommendations':[
{'priority':1,'action':'One sameRelease bounded owner stage timing, no parameter changes',
'points':'Co.pass schedule/eligible-worker-nodes scan; Authority canUse/full working-advance-freeze-encode vs roomOnly migration-plan/project/metadata; journal physicalcommit callback-toowner publication',
'format':'fixedstage count/sum/max nanoseconds, originalmonotonic clock, no perroom/eventvector/perACK IO; report ownerCPU vs writer/ACK wait separately',
'purpose':'Distinguish highrunning256 Co scan/strand starvation from Authority/fullmaintenance and physicalwriter bottleneck before structural edits.'},
{'priority':2,'action':'Fixed status/lifecycle buckets and coarse realWorkerstats in same diagnostic observer',
'points':'activate/execute immediateadmission vs deliveredcompletion, native-local error vs remoteResponse.status; actualmonotonic age vs inherited1000ms; Co stale-base/action rejection separately; warmup andmeasurement boundary counters',
'format':'bounded finitecounts+age sums/max, no IDlabels/percall retainedlist; coarse Worker dropped/pendingOperations/pendingBytes/computing/rpcActive/peers',
'purpose':'Test whether sampled256clientcalls with only~12serverpeers andfewworkerjobs are admission/deadline/owner-delivery backlog; current575cannot classify.'},
],
'no_new_native_no_source_edits':True,'formal_SLO':'NOTRUN; P99unavailable; same originalguards preserved',
}
(out/'co16-co128-comparison.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
table=[
['2s capture ACK /40000',result['Co16']['capture_durable'],result['Co128']['capture_durable']],
['delta 0/1/2 room counts',result['Co16']['room_delta'],result['Co128']['room_delta']],
['measurement WAL total/full/roomOnly','167/41/126','144/39/105'],
['Apply frames /mean /median /max',f"122 /{result['Co16']['apply_batch_mean']:.3f} /16 /25",f"98 /{result['Co128']['apply_batch_mean']:.3f} /7 /12"],
['typedApply /allApply','1824/1847','705/705'],
['captureCo rejected CUM inclwarm',2,575],
['measurementRPC sample median/peak','7/25','246/256'],
['measurementCo jobs sample median/peak','41/57','504/512'],
['measurementWorker a,b jobs sample median;peak','0,0;6,6','2,2;4,3'],
['measurementFD peak/RSSpeakKB','59/30488','291/30888'],
['warmup pulses /base logical /archivedgroups','97/2527/64','128/2910/411'],
['capture tick backlog /postclose backlog','961/991','994/1000'],
['FD/threads return','4->4 /1->1','4->4 /1->1']]
print(json.dumps({'path':str(out/'co16-co128-comparison.json'),'table':table,'no_native':True},ensure_ascii=False,indent=2))
