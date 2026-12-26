#!/usr/bin/env python3
"""Bounded OFFLINE perf decode. No recording, attachment, workload or clock changes."""
from pathlib import Path
import argparse,collections,csv,hashlib,json,re,struct,subprocess,time,os,selectors,signal
BASE=Path(__file__).resolve().parent
PLAN=BASE/'analysis-plan.json'
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def exact_ns(text):
    seconds,fraction=text.split('.',1)
    if len(fraction)>9:raise ValueError('timestamp precision exceeds nanoseconds')
    return int(seconds)*1000000000+int(fraction.ljust(9,'0'))

def frame_symbol(line):
    match=re.match(r'^\s*([0-9a-f]+)\s+(.+)$',line)
    if not match:return None
    body=match[2].strip();name=body.rsplit(' (',1)[0] if body.endswith(')') else body
    dso=body[len(name)+2:-1] if name!=body else ''
    return {'ip':match[1],'symbol':name,'dso':dso}

PREFIXES={'AHState':'service::lobby::LobbyAuthority::State::',
          'CoState':'service::lobby::RoomCoordinator::State::',
          'Journal':'arena::persistence::AtomicJournal::State::','WorkerState':'service::room::RoomWorker::State::'}

def exact_role(symbol):
    return next((role for role,prefix in PREFIXES.items() if symbol.startswith(prefix)),None)

TARGET_PREFIXES={
 'AH.transact':('service::lobby::LobbyAuthority::State::transact(',),
 'AH.appendRoomCutoffs':('service::lobby::LobbyAuthority::State::appendRoomCutoffs(',),
 'Co.schedule':('service::lobby::RoomCoordinator::State::schedule(',),
 'Co.pass':('service::lobby::RoomCoordinator::State::pass(',),
 'Co.flush':('service::lobby::RoomCoordinator::State::flush(',),
 'Journal.process':('arena::persistence::AtomicJournal::State::process(',),
 'Codec.RoomWire':('service::room::wire::parseMessage(', 'service::room::wire::serializeMessage(', 'service::room::wire::(anonymous namespace)::known('),
 'Codec.Protobuf':('google::protobuf::',),
 'RPC.Client':('arena::internal_rpc::detail::Operation::', 'arena::internal_rpc::Client::'),
 'RPC.Server':('arena::internal_rpc::detail::ServerState::', 'arena::internal_rpc::detail::ServerPeer::'),
}
def target_roles(symbol):
    # Leading exact symbol families only; namespace text inside template args is not an owner frame.
    return {role for role,prefixes in TARGET_PREFIXES.items() if symbol.startswith(prefixes)}

def perf_attrs(path):
    with path.open('rb') as source:
        header=source.read(104)
        if header[:8]!=b'PERFILE2':raise ValueError('unsupported perf magic/endian')
        header_size,attr_size,attr_offset,attr_section_size=struct.unpack_from('<QQQQ',header,8)
        if not 128<=attr_size<=4096 or attr_section_size%attr_size:raise ValueError('invalid perf attr section')
        if attr_section_size//attr_size>16:raise ValueError('unexpected event cardinality')
        result=[]
        for index in range(attr_section_size//attr_size):
            source.seek(attr_offset+index*attr_size);raw=source.read(attr_size)
            event_type,size=struct.unpack_from('<II',raw,0)
            if size<96 or size>len(raw)-16:raise ValueError('unsupported attr ABI size')
            flags=struct.unpack_from('<Q',raw,40)[0]
            result.append({'event_type':event_type,'attr_size':size,'flags_hex':hex(flags),
              'use_clockid':bool(flags&(1<<25)),'clockid':struct.unpack_from('<i',raw,92)[0]})
        return result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--execute-offline-analysis',action='store_true');ap.add_argument('--out-dir',required=True,type=Path);args=ap.parse_args()
    assert args.execute_offline_analysis,'Explicit Root offline grant required'
    plan=json.loads(PLAN.read_text());assert sha(__file__)==plan['script_sha256'];binding=plan['terminal_bindings'];assert all(binding.values()),'Actual terminal bindings required; future inputs unavailable'
    assert plan['status']=='ROOT_BOUND_SINGLE_OFFLINE_ANALYSIS_GRANTED' and plan['approved_offline_analysis'] is True,'Root single offline decode grant required'
    assert plan['diagnostic_only'] is True and plan['formal_slo'] is False
    assert sha(binding['terminal_seal'])==binding['terminal_seal_sha256'],'Root terminal seal pin drift'
    run=Path(binding['run']).resolve();native_path=Path(binding['native_evidence']).resolve();assert run.parent==BASE and native_path.parent.parent==Path(plan['native_cache'])
    plan['owner_tid']=int(binding['owner_tid']);out=args.out_dir.resolve()
    inputs=dict(plan['static_input_sha256']);inputs.update({str(run/'evidence.json'):binding['wrapper_evidence_sha256'],str(run/'perf.data'):binding['perf_data_sha256'],str(native_path):binding['native_evidence_sha256'],str(run/'perf-record.log'):binding['record_log_sha256'],str(native_path.parent/'native.log'):binding['native_log_sha256'],str(native_path.parent/'state/resources.csv'):binding['resources_sha256'],str(Path(binding['terminal_seal'])):binding['terminal_seal_sha256']})
    assert 0<(run/'perf.data').stat().st_size<=260*1024*1024,'raw bound260MiB'
    assert out.parent==BASE and not out.exists(),'Use a unique analysis directory directly under this cache'
    out.mkdir();result={'status':'OFFLINE_STARTED','commands':[],'gaps':[],'measurement_started':False,'no_business_execution':True,'diagnostic_only':True,'formal_slo':False,'instrumentation_overhead_unmeasured':True}
    def save():
        data=json.dumps(result,indent=2)+'\n';assert len(data.encode())<=8*1024*1024
        (out/'analysis.json').write_text(data)
    for path,wanted in inputs.items():assert sha(path)==wanted,('Bound input changed',path)
    wrapper=json.loads((run/'evidence.json').read_text());native=json.loads(native_path.read_text())
    assert wrapper['status']=='PROFILE_DIAGNOSTIC_TERMINAL_ORIGINAL_GATES_PRESERVED' and all(wrapper['final_owned_gone'].values())
    assert wrapper['diagnostic_only'] is True and wrapper['formal_slo'] is False and not wrapper.get('final_owned_group_members')
    assert not wrapper.get('native_signals_from_wrapper') and not native.get('forced') and not native.get('signals_sent')
    assert native['native_exit'] is not None and not native['raw_files_may_still_grow'] and native['all_processes_gone'] and native['all_threads_gone'] and native['group_gone']
    assert native['source_commit']==wrapper['source_commit']==plan['source_commit'],'bound source mismatch'
    target=next(x for x in wrapper['owned_children'] if x['role']=='native_owned_by_this_supervisor');assert target['pid']==plan['owner_tid']==native['native_identity']['pid']
    data=run/'perf.data';auto=native.get('automatic_instance');markers=[];errors=[]
    assert (native_path.parent/'native.log').stat().st_size<=64*1024*1024,'native log bound'
    for line in (native_path.parent/'native.log').read_text().splitlines():
        if line.startswith('AUTOMATIC_INSTANCE '):
            markers.append({k:int(v) for k,v in (x.split('=',1) for x in line.split()[1:])})
        if line.startswith(('BRIDGE_ERROR','CLOSE_FAILURE')):errors.append(line)
    assert markers==([auto] if auto is not None else [])
    assert (native_path.parent/'state/resources.csv').stat().st_size<=8*1024*1024,'resource CSV bound'
    with (native_path.parent/'state/resources.csv').open() as f:armed=[{k:row[k] for k in ['phase','mono_ns','owner_generation']} for row in csv.DictReader(f) if row['phase']=='armed']
    assert len(armed)<=1 and all(int(row['owner_generation'])==2 for row in armed),'unexpected armed resource markers'
    capture_proof=bool(native.get('capture'));hot_executed=int((native.get('hot_final') or {}).get('offered',0))>0
    measurement_started=bool((armed and hot_executed) or capture_proof)
    warm=T0=T1=None
    if auto:
        warm,T0,T1=(int(auto[k]) for k in ['warm_start_ns','T0_ns','T1_ns']);assert T0-warm==10000000000 and T1-T0==60000000000
    result.update(source_commit=native['source_commit'],native_identity=target,owner_tid=plan['owner_tid'],owner_tid_provenance=plan['owner_tid_provenance'],planned_windows_MONO_ns=auto,original_result=native.get('result'),original_capture=native.get('capture'),original_hot_capture=native.get('hot_capture'),original_hot_final=native.get('hot_final'),error_lines=errors,collector_errors_semantics='Original bitmask retained: Arm bit512 is not a count of512 errors.',profile_partial=wrapper.get('profile_partial'),observer_gaps=wrapper.get('observer_gaps'),input_sha256=inputs)
    result['measurement_started']=measurement_started
    result['measurement_stage_evidence']={'armed_resource_rows':armed,'HOT_offered_positive':hot_executed,'actual_cohort_capture_present':capture_proof,'capture_null_does_not_imply_unstarted':True}
    if not auto:
        assert not armed and not hot_executed and not capture_proof,'Phase evidence exists without AUTO; do not fabricate boundaries'
    result['attribution_scope']='ALL_PLANNED_PHASES_WITH_ACTUAL_START_EVIDENCE' if measurement_started else 'BOOTSTRAP_AND_WARM_ONLY_NO_MEASUREMENT_DATA' if auto else 'BOOTSTRAP_WHOLE_LIFETIME_ONLY'
    result['no_AUTO_qualification']='No warm/T0/T1 attribution; one whole-recording bucket includes bootstrap and actual shutdown/close. Not Ready-only samples or a completed measurement.' if not auto else None
    observed_births=collections.defaultdict(set)
    for row in native.get('observed_threads',[]):observed_births[int(row['pid'])].add(int(row['starttoken']))
    ambiguous_tids={tid for tid,births in observed_births.items() if len(births)>1}
    # Every child runs in its own group; caps apply while reading, not after buffering.
    def tool(label,argv,consume=None,max_stdout=8*1024*1024):
        begin=time.monotonic();p=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        def birth(pid):
            try:return Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[19]
            except OSError:return None
        token=birth(p.pid);sel=selectors.DefaultSelector();sel.register(p.stdout,selectors.EVENT_READ,'stdout');sel.register(p.stderr,selectors.EVENT_READ,'stderr')
        sizes=collections.Counter();chunks={'stdout':bytearray(),'stderr':bytearray()};pending=bytearray();failure=None;lines=0
        try:
            while sel.get_map():
                if time.monotonic()-begin>45:raise RuntimeError('decoder_timeout45s')
                for key,_ in sel.select(.1):
                    block=os.read(key.fileobj.fileno(),65536)
                    if not block:sel.unregister(key.fileobj);continue
                    name=key.data;sizes[name]+=len(block)
                    if sizes[name]>(max_stdout if name=='stdout' else 2*1024*1024):raise RuntimeError('decoder_output_bound_'+name)
                    if name=='stdout' and consume:
                        pending.extend(block)
                        while b'\n' in pending:
                            line,_,pending=pending.partition(b'\n');assert len(line)<=65536,'decoder_line_bound64KiB';consume(line.decode('utf-8','replace'));lines+=1
                        assert len(pending)<=65536,'decoder_line_bound64KiB'
                    else:chunks[name].extend(block)
            if pending:consume(pending.decode('utf-8','replace'));lines+=1
            rc=p.wait(timeout=max(.1,45-(time.monotonic()-begin)));assert rc==0,(label,rc)
        except BaseException as exc:
            failure=repr(exc)
            # Signal only the still-owned decoder process group, never native/service groups.
            if p.poll() is None and token is not None and birth(p.pid)==token and os.getpgid(p.pid)==p.pid:os.killpg(p.pid,signal.SIGKILL)
            p.wait(timeout=3);raise
        finally:
            sel.close();p.stdout.close();p.stderr.close()
            for name,body in chunks.items():(out/(label+'.'+name)).write_bytes(body)
            result['commands'].append({'label':label,'argv':argv,'pid':p.pid,'starttoken':token,'pgid':p.pid,'rc':p.returncode,'elapsed_s':time.monotonic()-begin,'bytes':dict(sizes),'decoded_lines':lines,'failure':failure,'child_reaped':p.poll() is not None});save()
        return bytes(chunks['stdout']).decode('utf-8','replace')
    try:
        perf=plan['perf'];attrs=perf_attrs(data)
        header=tool('header',[perf,'report','--stdio','--header-only','-i',str(data)])
        evlist=tool('evlist',[perf,'evlist','-v','-i',str(data)])
        header_clock=[x for x in header.splitlines() if 'clockid' in x.lower() and not x.startswith('# missing features')]
        verified=bool(attrs and all(x['event_type']==1 and x['use_clockid'] and x['clockid']==1 for x in attrs) and re.search(r'\buse_clockid\s*[:=]\s*1\b',evlist) and re.search(r'\bclockid\s*[:=]\s*1\b',evlist) and header_clock)
        result['clock_verification']={'attrs':attrs,'header_clock_lines':header_clock,'verified':verified};save()
        assert verified,'CLOCK_DOMAIN_UNVERIFIED_NO_PHASE_FILTER_ALLOWED'
        footer=tool('sample-footer',[perf,'report','--stdio','--no-children','--percent-limit','100','--call-graph','none','-i',str(data)])
        result['sample_footer_lines']=[x for x in footer.splitlines() if any(y in x for y in ['Total Lost Samples','Samples:','Event count'])]
        phases=['bootstrap','warm','planned_measure_window','tail_close'] if auto else ['bootstrap_whole_lifetime_no_AUTO']
        def empty_scope():
            return {p:{'samples':0,'period':0,'leaf':collections.Counter(),'ancestor_period':collections.Counter(),'ancestor_samples':collections.Counter(),'quality':collections.Counter(),'tids':collections.Counter(),'tid_samples':collections.Counter(),'role_period':collections.Counter(),'role_samples':collections.Counter(),'target_period':collections.Counter(),'target_samples':collections.Counter(),'target_leaf_period':collections.Counter(),'bounds':None} for p in phases}
        groups={s:empty_scope() for s in ['all_TGID','owner_TID','other_TIDs']}
        sampled_tids=set()
        cur=None;stack=[];total=0;total_period=0;frames=0;lost_count=0;lost=[];invalid=[];symbols=set();name_truncations=0;writer_tid_evidence=collections.Counter()
        def phase(ns):return 'bootstrap_whole_lifetime_no_AUTO' if not auto else 'bootstrap' if ns<warm else 'warm' if ns<T0 else 'planned_measure_window' if ns<T1 else 'tail_close'
        def finish():
            nonlocal cur,stack,total,total_period,frames
            if cur is None:return
            total+=1;total_period+=cur['period'];frames+=len(stack);assert total<=65536 and frames<=2097152,'sample/frame analysis bound'
            if any(x['symbol'].startswith(PREFIXES['Journal']+'run(') for x in stack):writer_tid_evidence[cur['tid']]+=1
            sampled_tids.add(cur['tid']);assert len(sampled_tids)<=128,'sampled TID cardinality bound128'
            tid_scope='TID_'+str(cur['tid'])
            if tid_scope not in groups:groups[tid_scope]=empty_scope()
            for scope in ['all_TGID',tid_scope]+(['owner_TID'] if cur['tid']==plan['owner_tid'] else ['other_TIDs']):
                g=groups[scope][phase(cur['ns'])];g['samples']+=1;g['period']+=cur['period'];g['tids'][cur['tid']]+=cur['period'];g['tid_samples'][cur['tid']]+=1
                g['bounds']=[cur['ns'],cur['ns']] if g['bounds'] is None else [min(g['bounds'][0],cur['ns']),max(g['bounds'][1],cur['ns'])]
                q=g['quality'];q['empty_stacks']+=not stack;q['at_decode_depth32']+=len(stack)>=32;q['unknown_frames']+=sum('[unknown]' in x['symbol'] for x in stack);q['stacks_with_unknown']+=any('[unknown]' in x['symbol'] for x in stack)
                if stack:g['leaf'][(stack[0]['dso'],stack[0]['symbol'])]+=cur['period']
                for k in {(x['dso'],x['symbol']) for x in stack}:g['ancestor_period'][k]+=cur['period'];g['ancestor_samples'][k]+=1
                for role in {exact_role(x['symbol']) for x in stack}-{None}:g['role_period'][role]+=cur['period'];g['role_samples'][role]+=1
                observed_targets=set().union(*(target_roles(x['symbol']) for x in stack)) if stack else set()
                for role in observed_targets:g['target_period'][role]+=cur['period'];g['target_samples'][role]+=1
                if stack:
                    for role in target_roles(stack[0]['symbol']):g['target_leaf_period'][role]+=cur['period']
            cur=None;stack=[]
        def add_frame(frame):
            nonlocal name_truncations
            if frame:
                for field in ['symbol','dso']:
                    if len(frame[field])>4096:name_truncations+=1;frame[field]=frame[field][:4000]+'...[sha256='+hashlib.sha256(frame[field].encode()).hexdigest()+']'
                symbols.add((frame['dso'],frame['symbol']));assert len(symbols)<=8192,'distinct symbol bound';stack.append(frame);assert len(stack)<=64,'unexpected decoded stackdepth beyond bounded header-plus-callchain'
        def consume(line):
            nonlocal cur,lost_count
            if 'PERF_RECORD_LOST' in line:
                lost_count+=1
                if len(lost)<32:lost.append(line[:2048])
            if 'cpu-clock' in line:
                finish();m=re.match(r'^\s*(.*?)\s+(\d+)\s*/\s*(\d+)\s+([0-9]+\.[0-9]+):\s*(\d+)\s+cpu-clock:u:',line)
                if not m:
                    if len(invalid)<16:invalid.append(line[:2048])
                    return
                assert int(m[2])==target['pid'],'Unexpected TGID'
                cur={'tid':int(m[3]),'ns':exact_ns(m[4]),'period':int(m[5])};assert cur['period']>=0
                add_frame(frame_symbol(line[m.end():]))
            elif not line.strip():finish()
            elif cur is not None:add_frame(frame_symbol(line))
        tool('stack-stream',[perf,'script','-i',str(data),'--max-stack','32','--show-lost-events','--ns','-F','comm,pid,tid,time,event,period,ip,sym,dso'],consume,256*1024*1024);finish()
        partitions={}
        for scope,pp in groups.items():
            partitions[scope]={}
            for name,g in pp.items():
                den=g['period'];percent=lambda v:100*v/den if den else None
                partitions[scope][name]={'samples':g['samples'],'period':den,'time_bounds_ns':g['bounds'],'quality':dict(g['quality']),'leaf_self_top30':[{'dso':k[0],'symbol':k[1],'period':v,'percent_within_this_scope_phase':percent(v)} for k,v in g['leaf'].most_common(30)],'overlap_ancestor_top30_DO_NOT_ADD':[{'dso':k[0],'symbol':k[1],'role':exact_role(k[1]),'sample_count':g['ancestor_samples'][k],'period':v,'percent_within_this_scope_phase':percent(v)} for k,v in g['ancestor_period'].most_common(30)],'tid_periods':dict(g['tids']),'tid_samples':dict(g['tid_samples']),'overlap_roles_DO_NOT_ADD':{role:{'period':v,'samples':g['role_samples'][role],'percent':percent(v)} for role,v in g['role_period'].items()}}
                partitions[scope][name]['overlap_target_inclusive_DO_NOT_ADD']={role:{'samples':g['target_samples'][role],'period':g['target_period'][role],'percent_within_this_scope_phase':percent(g['target_period'][role]),'exclusive_leaf_period':g['target_leaf_period'][role]} for role in TARGET_PREFIXES}
                if auto and not measurement_started and name not in ['bootstrap','warm']:
                    partitions[scope][name].update(leaf_self_top30=[],overlap_ancestor_top30_DO_NOT_ADD=[],overlap_roles_DO_NOT_ADD={},overlap_target_inclusive_DO_NOT_ADD={},attribution_omitted='No actual measurement start: retain disjoint timestamp counts only; failure close is not measurement CPU.')
        writer_tids=set(writer_tid_evidence)-ambiguous_tids-{plan['owner_tid']}
        result['writer_tid_evidence']={'exact_prefix':PREFIXES['Journal']+'run(','sampled_exact_run_stack_counts':dict(writer_tid_evidence),'unambiguous_writer_tids':sorted(writer_tids),'ambiguous_observed_tid_reuse':sorted(ambiguous_tids),'meaning':'Writer TID identified only by an exact Journal::State::run stack frame, never a namespace inside template arguments. Other TIDs remain unclassified, not proven nonwriters.'}
        result['all_TGID_tid_shares']={}
        for name,g in groups['all_TGID'].items():
            den=g['period'];rows=[]
            for tid,v in g['tids'].most_common():rows.append({'tid':tid,'sample_count':g['tid_samples'][tid],'period':v,'percent_all_TGID_this_phase':100*v/den if den else None,'class':'owner' if tid==plan['owner_tid'] else 'sampled_Journal_writer' if tid in writer_tids else 'other_unclassified'})
            result['all_TGID_tid_shares'][name]={'rows':rows,'owner_period':g['tids'][plan['owner_tid']],'sampled_writer_period':sum(g['tids'][tid] for tid in writer_tids),'other_unclassified_period':sum(v for tid,v in g['tids'].items() if tid not in writer_tids and tid!=plan['owner_tid']),'denominator_all_TGID_period':den}
            assert sum(row['period'] for row in rows)==den
        result['original_window_sample_bounds']={'first_by_phase':{name:g['bounds'] for name,g in groups['all_TGID'].items()},'planned_T0':T0,'planned_T1':T1,'recording_start_bracket':wrapper.get('perf_start_bracket_ns'),'sampling_does_not_prove_continuous_clock_coverage':True}
        assert (run/'perf-record.log').stat().st_size<=2*1024*1024,'recorder log bound2MiB'
        record=(run/'perf-record.log').read_text();reported=re.search(r'\((\d+) samples\)',record)
        result.update(total_decoded_samples=total,total_decoded_period=total_period,record_reported_samples=int(reported[1]) if reported else None,partition=partitions,lost_record_count=lost_count,lost_examples=lost,invalid_header_examples=invalid,display_name_truncations=name_truncations,decoded_frame_count=frames)
        if invalid:result['gaps'].append('unparsed_sample_headers')
        if not reported or int(reported[1])!=total:result['gaps'].append('reported_sample_total_unavailable_or_mismatch')
        if lost_count or not any(re.search(r'Total Lost Samples:\s*0\b',x) for x in result['sample_footer_lines']):result['gaps'].append('lost_samples_present_or_zero_not_verified')
        if wrapper.get('profile_partial'):result['gaps'].append('recording_partial')
        if name_truncations:result['gaps'].append('display_name_truncations')
        assert sum(x['samples'] for x in partitions['all_TGID'].values())==total
        assert all(sha(p)==h for p,h in inputs.items()),'Original bound inputs changed'
        result['semantics']=['With AUTO, original planned MONO boundaries partition samples once; planned-window samples do not prove armed/completed measurement. Without AUTO, only BOOTSTRAP_WHOLE_LIFETIME_ONLY attribution is available: includes shutdown/close; warm/measurement unavailable.','Owner, other-TIDs, per-TID and all-TGID tables use their own denominators; owner+other partition total but all-TGID and per-TID views overlap and must not be added to total again.','Leaf periods are exclusive. Each exact ancestor/target family is deduplicated once per sample; inclusive AH.transact/cutoff/Co.schedule/Journal.process/codec families overlap and cannot be summed as totalCPU. Zero samples can reflect inline/missing frames; not proof a function did no work.','cpu-clock:u samples provide user on-CPU statistical attribution only; no offCPU, fdatasync wall-wait duration, exact operation costs, CPU/MONO ratio or latency lower bound.','Unknown/inlined/missing/depth32 DWARF frames limit attribution; depth32 is a truncation candidate, not proof of complete callchains.','Collector512 is original Arm bitmask, not512 error events. Full1.2M/6M/finalACK/SLO unchanged; actualmeasurement start comes from armed+HOT or capture, not from successfulSLO. Profiler overhead unmeasured.']
        result['status']='VERIFIED_MONO_OFFLINE_PROFILE_WITH_LIMITS';save()
        print(json.dumps({'status':result['status'],'out':str(out),'samples':total,'warm_owner_samples':partitions['owner_TID'].get('warm',{}).get('samples'),'warm_all_TGID_samples':partitions['all_TGID'].get('warm',{}).get('samples'),'attribution_scope':result['attribution_scope'],'diagnostic_only':True,'formal_slo':False,'gaps':result['gaps']}));return 0
    except BaseException as exc:
        result['status']='OFFLINE_ANALYSIS_FAILED_PRESERVED';result['failure']=repr(exc);save();raise
if __name__=='__main__':raise SystemExit(main())
