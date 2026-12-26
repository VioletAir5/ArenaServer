from pathlib import Path
import argparse,collections,csv,hashlib,io,json,os,re,signal,struct,subprocess,sys,tarfile,threading,time
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
CACHE=Path(__file__).resolve().parent
PLAN=json.loads((CACHE/'plan.json').read_text())
SHA=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def proc_start(pid):
    return int(Path(f'/proc/{pid}/stat').read_text().split(') ',1)[1].split()[19])
def group_gone(pid):
    try:os.killpg(pid,0);return False
    except ProcessLookupError:return True

def decode(path,owner,start,end):
    # Same sample/frame grammar actually decoded by the old 4dea script;
    # decimal time is converted to integer nanoseconds without float rounding.
    header=re.compile(r'^(.*?)\s+(\d+)\s+(\d+)\.(\d+):\s+(\d+)\s+(\S+):\s*$')
    frame=re.compile(r'\s*([0-9a-f]+)\s+(.*)\s+\((.*)\)\s*$')
    samples=[];current=None;lost_lines=[]
    for line in path.read_text().splitlines():
        m=header.match(line)
        if m:
            if current:samples.append(current)
            current={'tid':int(m[2]),'ns':int(m[3])*1_000_000_000+int(m[4].ljust(9,'0')[:9]),'period':int(m[5]),'event':m[6],'frames':[]}
        elif current and line.startswith('\t'):
            m=frame.match(line)
            if m:current['frames'].append({'ip':int(m[1],16),'symbol':m[2],'dso':m[3]})
        if 'LOST' in line:lost_lines.append(line)
    if current:samples.append(current)
    assert samples,'no actual decoded samples'
    assert all(x['period']>0 for x in samples),'invalid sample period'
    assert all(x['tid']==owner for x in samples),'unexpected sampled thread outside fixed owner TID'
    rules=[('native_rpc',('arena::internal_rpc::','service::lobby::RoomClient::')),
           ('authority',('service::lobby::LobbyAuthority::','service::lobby::RoomMigration::','arena::persistence::AtomicJournal::')),
           ('coordinator',('service::lobby::RoomCoordinator::',)),
           ('worker_owner',('service::room::RoomWorker::',)),
           ('archive',('service::lobby::ReplayArchiver::','service::lobby::ReplayArchiveStore::')),
           ('harness',('Harness::',))]
    def weight(rows):return sum(x['period'] for x in rows)
    def rank(counter,total):return [{'symbol':k,'period_weight':v,'percent_user_cycles':100*v/total if total else None} for k,v in counter.most_common(30)]
    def summarize(rows):
        total=weight(rows);leaf=collections.Counter();inclusive=collections.Counter();nearest=collections.Counter();known=0;rooted=0;bad=0;empty=0
        for sample in rows:
            frames=sample['frames'];period=sample['period']
            if not frames:empty+=1;leaf['[missing frame]']+=period;nearest['unknown_or_shared']+=period;continue
            leaf[frames[0]['symbol']]+=period
            for symbol in {f['symbol'] for f in frames}:inclusive[symbol]+=period
            known+=any(f['symbol'].startswith(('arena::','service::','Harness::')) for f in frames)
            rooted+=any(re.match(r'^(main|_start)(\+0x[0-9a-f]+)?$',f['symbol']) for f in frames)
            bad+=any(f['ip']<65536 or f['symbol'].startswith(('0x','[unknown]')) for f in frames)
            category='unknown_or_shared'
            for f in frames:
                hit=next((k for k,prefixes in rules if f['symbol'].startswith(prefixes)),None)
                if hit:category=hit;break
            nearest[category]+=period
        assert sum(leaf.values())==sum(nearest.values())==total
        return {'samples':len(rows),'user_cycle_period_weight':total,'first_ns':min((x['ns'] for x in rows),default=None),'last_ns':max((x['ns'] for x in rows),default=None),
                'missing_frame_samples':empty,'source_frame_samples':known,'main_or_start_rooted_samples':rooted,'unknown_or_low_frame_samples':bad,
                'leaf_disjoint':rank(leaf,total),'inclusive_overlap_never_add':rank(inclusive,total),'inclusive_project_or_typed_handler_overlap':rank(collections.Counter({k:v for k,v in inclusive.items() if any(q in k for q in ['arena::','service::','Harness::'])}),total),
                'nearest_project_ancestor_disjoint':dict(nearest),'sample_count_small':len(rows)<200}
    return {'decoded_samples':len(samples),'sampled_TIDs':sorted({x['tid'] for x in samples}),'lost_text':lost_lines,
            'all_recorded':summarize(samples),'pre_anchor_setup_warm':summarize([x for x in samples if x['ns']<start]),
            'derived_measure_anchor_to_capture_request':summarize([x for x in samples if start<=x['ns']<=end]),
            'after_capture_request_and_close':summarize([x for x in samples if x['ns']>end])}

def records(path):
    data=path.read_bytes();assert data[:8]==b'PERFILE2','missing finalized normal perf header'
    offset,size=struct.unpack_from('<QQ',data,40);assert size>0 and offset+size<=len(data)
    cursor=offset;end=offset+size;counts=collections.Counter();lost=[]
    while cursor<end:
        kind,misc,length=struct.unpack_from('<IHH',data,cursor);assert length>=8 and cursor+length<=end
        counts[kind]+=1
        if kind==2:lost.append(struct.unpack_from('<Q',data,cursor+16)[0])
        if kind==13:lost.append(struct.unpack_from('<Q',data,cursor+8)[0])
        cursor+=length
    assert cursor==end and counts[9]>0
    return {'bytes':len(data),'offset':offset,'size':size,'sample_records':counts[9],'record_counts':dict(counts),'lost':lost,'lost_total':sum(lost),'ends_on_record_boundary':True}

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--run',action='store_true',required=True);ap.parse_args()
    # No compile, source mutation, alternate clock, event fallback or retry.
    assert not os.environ.get('LD_PRELOAD')
    assert SHA(__file__)==PLAN['runner_sha256']
    parent_path=Path(PLAN['parent_evidence']);parent=json.loads(parent_path.read_text());parent_sha=SHA(parent_path)
    assert parent['source_commit']==PLAN['source_commit'] and 'terminal' in parent['stage']
    assert not parent['forced'] and parent['physical_closed'] and parent['pid_gone']
    assert SHA(PLAN['helper_source'])==PLAN['helper_source_sha256']
    def stable():
        assert SHA(parent_path)==parent_sha
        assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==PLAN['source_commit']
        assert not subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip()
        assert SHA(PLAN['helper_elf'])==PLAN['helper_elf_sha256']
        assert all(SHA(ROOT/k)==v for k,v in parent['source_hashes'].items())
        assert all(SHA(k)==v for k,v in parent['artifacts'].items())
    stable()
    with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['git','archive','HEAD'],cwd=ROOT))) as tar:
        assert all(hashlib.sha256(tar.extractfile(k).read()).hexdigest()==v for k,v in parent['source_hashes'].items())
    (CACHE/'once.claim').open('x').write('One authorized sampling attempt, including any tool failure; no automatic retry.\n')
    out=CACHE/('sample-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime()));out.mkdir();state=out/'state';state.mkdir()
    e={'state':'STARTED','source_commit':PLAN['source_commit'],'plan_sha':SHA(CACHE/'plan.json'),'runner_sha':SHA(__file__),'parent_evidence':str(parent_path),'parent_evidence_sha':parent_sha,'formal_slo':False,'forced':False,'commands':[],'out':str(out)}
    def save():(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
    native=None;perf=None;stop=threading.Event();raw=[];sampler=None;native_log=None;perf_log=None
    def clock_observer():
        while not stop.is_set():
            mono=time.monotonic_ns();ticks=None
            try:
                fields=Path(f'/proc/{native.pid}/task/{native.pid}/stat').read_text().split(') ',1)[1].split()
                ticks=[int(fields[11]),int(fields[12])]
            except FileNotFoundError:pass
            raw.append((mono,time.time_ns(),time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW),*(ticks or [None,None])))
            stop.wait(.01)
    def finish_process(process,timeout,label):
        try:return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            e['forced']=True;e.setdefault('guard_failures',[]).append(label)
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
            return 124
    try:
        save();native_log=(out/'native.log').open('w');perf_log=(out/'perf-record.log').open('w')
        native=subprocess.Popen([PLAN['helper_elf'],str(state)],cwd=ROOT,stdout=native_log,stderr=subprocess.STDOUT,start_new_session=True)
        e.update(native_pid=native.pid,native_started_mono_ns=time.monotonic_ns());save()
        sampler=threading.Thread(target=clock_observer);sampler.start()
        token=proc_start(native.pid)
        # A tiny sibling workload exits normally when the original helper ends.
        # This lets perf finalize with exit0; no SIGINT success reclassification.
        monitor="from pathlib import Path;import sys,time;p=Path('/proc/'+sys.argv[1]+'/stat');token=int(sys.argv[2]);end=time.monotonic()+180\nwhile p.exists() and time.monotonic()<end:\n try:\n  if int(p.read_text().split(') ',1)[1].split()[19])!=token:break\n except FileNotFoundError:break\n time.sleep(.02)\n"
        command=['/usr/local/bin/perf','record','--no-buildid','--no-buildid-cache','--no-inherit','-e','cycles:u','-F','199','--clockid','mono','--call-graph','dwarf,8192','-t',str(native.pid),'-o',str(out/'perf.data'),'--',sys.executable,'-c',monitor,str(native.pid),str(token)]
        perf=subprocess.Popen(command,cwd=ROOT,stdout=perf_log,stderr=subprocess.STDOUT,start_new_session=True)
        e.update(perf_pid=perf.pid,perf_command=command,perf_start_request_mono_ns=time.monotonic_ns());save()
        print(json.dumps({'stage':'single sampling diagnostic started','native_pid':native.pid,'perf_pid':perf.pid,'out':str(out)}),flush=True)
        e['native_exit']=finish_process(native,180,'native_original_guard')
        e['native_end_observed_mono_ns']=time.monotonic_ns()
        e['perf_exit']=finish_process(perf,60,'perf_finalize_guard')
        stop.set();sampler.join();native_log.close();perf_log.close();native_log=perf_log=None
        with (out/'raw-clocks-owner-ticks.csv').open('w') as f:
            writer=csv.writer(f);writer.writerow(['mono_ns','realtime_ns','raw_ns','owner_utime_ticks','owner_stime_ticks']);writer.writerows(raw)
        e.update(native_pid_gone=not Path(f'/proc/{native.pid}').exists(),native_group_gone=group_gone(native.pid),perf_pid_gone=not Path(f'/proc/{perf.pid}').exists(),perf_group_gone=group_gone(perf.pid))
        text=(out/'native.log').read_text()
        def one(prefix):
            rows=[x for x in text.splitlines() if x.startswith(prefix+' ')];assert len(rows)==1,(prefix,rows)
            return {k:int(v) if v.isdigit() else v for k,v in [t.split('=',1) for t in rows[0].split()[1:] if '=' in t]}
        result=one('RESULT');measurement=one('MEASUREMENT');physical=one('PHYSICAL_BARRIER');archive=one('ARCHIVE_CLOSED')
        e.update(result=result,measurement=measurement,physical=physical,archive=archive)
        assert 'WARMUP ' in text and 'BOOTSTRAP_COMPLETE ' in text and result['ran']==1
        assert e['native_exit'] in [0,2] and result['closed']==physical['proven']==archive['closed']==1
        assert result['fd_before']==result['fd_after'] and result['threads_before']==result['threads_after']
        e['physical_closed']=True
        assert measurement['actual_signals']==40 and measurement['expected_due']==40000
        rows=list(csv.DictReader((state/'due-signals.csv').open()));assert len(rows)==40
        due=[int(x['absolute_due_ns']) for x in rows];assert all(due[i]-due[i-1]==50_000_000 for i in range(1,40))
        start=due[0]-100_000_000;end=due[-1]+10_000_000+measurement['observer_lateness_ns']
        e['derived_window']={'start_ns':start,'end_ns':end,'definition':PLAN['window_definition'],'not_original_cold_S0_S1':True}
        assert not e['forced'] and all(e[k] for k in ['native_pid_gone','native_group_gone','perf_pid_gone','perf_group_gone'])
        assert e['perf_exit']==0,'perf tool did not finalize with exit0; no event fallback/retry'
        path=out/'perf.data';e['record_sha256']=SHA(path);e['record_structure']=records(path)
        command=['/usr/local/bin/perf','script','--ns','--show-lost-events','-F','+period','-i',str(path)]
        with (out/'perf-script.log').open('w') as log:
            reader=subprocess.Popen(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            rc=finish_process(reader,60,'perf_script_guard')
        e['script_command']=command;e['script_exit']=rc;e['script_pid_gone']=not Path(f'/proc/{reader.pid}').exists();e['script_group_gone']=group_gone(reader.pid)
        assert rc==0 and e['script_pid_gone'] and e['script_group_gone']
        assert SHA(path)==e['record_sha256'],'record mutated during normal read'
        summary=decode(out/'perf-script.log',native.pid,start,end)
        assert summary['decoded_samples']==e['record_structure']['sample_records']
        assert not e['record_structure']['lost_total'] and not summary['lost_text']
        assert summary['derived_measure_anchor_to_capture_request']['samples']>0,'no target-window samples'
        (out/'sample-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        e['sample_summary_sha']=SHA(out/'sample-summary.json');stable()
        e.update(state='SCRIPT_DECODED_SAMPLING_DIAGNOSTIC_NOT_SLO',source_and_parent_artifacts_stable=True,physical_closed=True)
    except Exception as exc:
        e.update(state='TOOL_OR_DIAGNOSTIC_GAP_NO_RETRY',error=repr(exc))
        import traceback
        (out/'error.log').write_text(traceback.format_exc())
    finally:
        if native is not None and native.poll() is None:finish_process(native,180,'native_cleanup_guard')
        if perf is not None and perf.poll() is None:finish_process(perf,60,'perf_cleanup_guard')
        stop.set()
        if sampler is not None:sampler.join(timeout=2)
        if native_log is not None:native_log.close()
        if perf_log is not None:perf_log.close()
        e['final_owned_native_pid_gone']=native is None or not Path(f'/proc/{native.pid}').exists()
        e['final_owned_perf_pid_gone']=perf is None or not Path(f'/proc/{perf.pid}').exists()
        e['final_owned_native_group_gone']=native is None or group_gone(native.pid)
        e['final_owned_perf_group_gone']=perf is None or group_gone(perf.pid)
        try:
            stable();e['source_and_parent_artifacts_stable']=True
        except Exception as exc:e['closure_after_error']=repr(exc)
        save();print(json.dumps({'state':e['state'],'out':str(out),'error':e.get('error')}),flush=True)
    return 0 if e['state']=='SCRIPT_DECODED_SAMPLING_DIAGNOSTIC_NOT_SLO' else 1
if __name__=='__main__':raise SystemExit(main())
