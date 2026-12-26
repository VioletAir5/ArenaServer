#!/usr/bin/env python3
"""Root-authorized OFFLINE analysis only. Reject unverified clock domains.
Each perf tool timeout<=45s and saved output<=8MiB. No sampling/attach/workload.
"""
from pathlib import Path
import argparse,collections,hashlib,json,re,struct,subprocess,threading,time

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
          'Journal':'arena::persistence::AtomicJournal::State::'}

def exact_role(symbol):
    return next((role for role,prefix in PREFIXES.items() if symbol.startswith(prefix)),None)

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
    parser=argparse.ArgumentParser();parser.add_argument('--run-dir',required=True,type=Path);parser.add_argument('--out-dir',required=True,type=Path);args=parser.parse_args()
    run=args.run_dir.resolve();out=args.out_dir.resolve();out.mkdir(exist_ok=False)
    wrapper=json.loads((run/'evidence.json').read_text());native=json.loads((Path(wrapper['supervised_out'])/'evidence.json').read_text())
    assert wrapper['status']=='PROFILE_DIAGNOSTIC_TERMINAL_ORIGINAL_GATES_PRESERVED'
    assert all(wrapper['final_owned_gone'].values()),'wait for owned child cleanup before offline tools'
    target=next(x for x in wrapper['owned_children'] if x['role']=='native_owned_by_this_supervisor')
    auto=native['automatic_instance'];warm,T0,T1=(int(auto[k]) for k in ['warm_start_ns','T0_ns','T1_ns'])
    assert T0-warm==10000000000 and T1-T0==60000000000
    data=run/'perf.data';raw_sha=hashlib.sha256(data.read_bytes()).hexdigest()
    result={'status':'OFFLINE_STARTED','raw_sha':raw_sha,'native_identity':target,'windows_MONO_ns':auto,'commands':[],
      'original_result':native.get('result'),'original_hot_final':native.get('hot_final'),
      'original_capture':native.get('capture'),'original_hot_capture':native.get('hot_capture'),
      'profile_partial':wrapper.get('profile_partial'),'observer_gaps':wrapper.get('observer_gaps'),
      'no_sampling_or_business_execution':True}
    def save():(out/'analysis.json').write_text(json.dumps(result,indent=2)+'\n')
    def tool(label,argv):
        begin=time.monotonic();completed=subprocess.run(argv,capture_output=True,text=True,timeout=45)
        assert len(completed.stdout.encode())<=8*1024*1024 and len(completed.stderr.encode())<=8*1024*1024
        (out/(label+'.txt')).write_text(completed.stdout);(out/(label+'.stderr')).write_text(completed.stderr)
        result['commands'].append({'label':label,'argv':argv,'rc':completed.returncode,'elapsed_s':time.monotonic()-begin});save()
        assert completed.returncode==0,(label,completed.returncode);return completed.stdout
    header=tool('header',['/usr/local/bin/perf','report','--stdio','--header-only','-i',str(data)])
    evlist=tool('evlist-verbose',['/usr/local/bin/perf','evlist','-v','-i',str(data)])
    attrs=perf_attrs(data)
    ev_use=bool(re.search(r'\buse_clockid\s*[:=]\s*1\b',evlist))
    ev_id=bool(re.search(r'\bclockid\s*[:=]\s*1\b',evlist))
    header_clock_lines=[line for line in header.splitlines() if 'clockid' in line.lower() and not line.startswith('# missing features')]
    verified=bool(attrs and all(x['use_clockid'] and x['clockid']==1 for x in attrs) and ev_use and ev_id and header_clock_lines)
    result['clock_verification']={'attrs':attrs,'evlist_use_clockid1':ev_use,'evlist_clockid1':ev_id,'header_clock_lines':header_clock_lines,'verified':verified};save()
    if not verified:
        result['status']='CLOCK_DOMAIN_GAP_NO_T0_T1_FILTER_PERFORMED';save();return 1
    # Metadata/footer only; excludes children and all rows at<=100% while retaining sample/lost totals.
    footer=tool('sample-footer',['/usr/local/bin/perf','report','--stdio','--no-children','--percent-limit','100','--call-graph','none','-i',str(data)])
    result['sample_footer_lines']=[line for line in footer.splitlines() if any(k in line for k in ['Total Lost Samples','Samples:','Event count'])]
    phases=['bootstrap','warm','measurement','tail_close']
    counts=collections.Counter();periods=collections.Counter();leaf={k:collections.Counter() for k in phases};anc={k:collections.Counter() for k in phases};paths={k:collections.Counter() for k in phases};tids={k:collections.Counter() for k in phases}
    quality={k:collections.Counter() for k in phases};bounds={};lost=[];invalid_headers=[];cur=None;stack=[];all_samples=0;all_period=0;unknown_names={};truncated_symbols=0
    def classify(ns):return 'bootstrap' if ns<warm else 'warm' if ns<T0 else 'measurement' if ns<T1 else 'tail_close'
    def finish():
        nonlocal cur,stack,all_samples,all_period,truncated_symbols
        if cur is None:return
        phase=classify(cur['ns']);period=cur['period'];all_samples+=1;all_period+=period;counts[phase]+=1;periods[phase]+=period;tids[phase][cur['tid']]+=period
        bounds.setdefault(phase,[cur['ns'],cur['ns']]);bounds[phase][0]=min(bounds[phase][0],cur['ns']);bounds[phase][1]=max(bounds[phase][1],cur['ns'])
        quality[phase]['frames']+=len(stack);quality[phase]['empty_stacks']+=not stack;quality[phase]['at_decode_depth32']+=len(stack)>=32
        quality[phase]['unknown_frames']+=sum('[unknown]' in x['symbol'] for x in stack)
        quality[phase]['stacks_with_unknown']+=any('[unknown]' in x['symbol'] for x in stack)
        if stack:
            sym=stack[0]['symbol'];leaf[phase][(stack[0]['dso'],sym)]+=period
        methods=[];seen=set()
        for frame in stack:
            symbol=frame['symbol'];role=exact_role(symbol)
            if role:
                key=(role,symbol)
                if key not in seen:anc[phase][key]+=period;seen.add(key)
                methods.append(role+':'+symbol)
        if methods:paths[phase][tuple(methods)]+=period
        cur=None;stack=[]
    argv=['/usr/local/bin/perf','script','-i',str(data),'--max-stack','32','--show-lost-events','--ns','-F','comm,pid,tid,time,event,period,ip,sym,dso']
    begin=time.monotonic();expired=[False]
    with (out/'stream.stderr').open('w') as errors:
        proc=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=errors,text=True,start_new_session=True)
        def timeout():
            if proc.poll() is None:expired[0]=True;proc.kill()
        timer=threading.Timer(45,timeout);timer.start()
        try:
            for line in proc.stdout:
                if 'PERF_RECORD_LOST' in line and len(lost)<32:lost.append(line.strip()[:2048])
                if 'cpu-clock' in line:
                    finish();m=re.match(r'^\s*(.*?)\s+(\d+)\s*/\s*(\d+)\s+([0-9]+\.[0-9]+):\s*(\d+)\s+cpu-clock:u:',line)
                    if not m:
                        if len(invalid_headers)<8:invalid_headers.append(line.strip()[:1024])
                        continue
                    assert int(m[2])==target['pid'],'unexpectedPID'
                    cur={'tid':int(m[3]),'ns':exact_ns(m[4]),'period':int(m[5])}
                    first=frame_symbol(line[m.end():])
                    if first:stack.append(first)
                elif not line.strip():finish()
                elif cur is not None:
                    frame=frame_symbol(line)
                    if frame:
                        # Bound stored display names; full raw remains untouched.
                        if len(frame['symbol'])>16384:
                            truncated_symbols+=1;frame['symbol']=frame['symbol'][:16000]+'...[sha256='+hashlib.sha256(frame['symbol'].encode()).hexdigest()+']'
                        stack.append(frame)
            finish();rc=proc.wait(timeout=2)
        finally:timer.cancel()
        if proc.poll() is None:proc.kill();proc.wait(timeout=2)
    result['commands'].append({'label':'bounded_stack_stream','argv':argv,'rc':rc,'elapsed_s':time.monotonic()-begin,'stream_saved':False})
    assert rc==0 and not expired[0]
    result.update(total_decoded_samples=all_samples,total_decoded_period=all_period,lost_records=lost,invalid_headers=invalid_headers,symbol_name_truncations=truncated_symbols)
    result['partition']={}
    for phase in phases:
        den=periods[phase]
        result['partition'][phase]={'samples':counts[phase],'period':den,'sample_time_bounds_ns':bounds.get(phase),'quality':dict(quality[phase]),
          'leaf_self_top30':[{'dso':k[0],'symbol':k[1],'period':v,'self_percent':100*v/den if den else None} for k,v in leaf[phase].most_common(30)],
          'inclusive_ancestor_top30_DO_NOT_ADD':[{'role':k[0],'exact_symbol':k[1],'period':v,'inclusive_percent':100*v/den if den else None} for k,v in anc[phase].most_common(30)],
          'exact_method_chain_top30':[{'method_chain':list(k),'period':v,'percent_of_phase':100*v/den if den else None} for k,v in paths[phase].most_common(30)],
          'tid_periods':[{'tid':tid,'period':v,'percent':100*v/den if den else None} for tid,v in tids[phase].most_common()]}
    record=(run/'perf-record.log').read_text();reported=re.search(r'\((\d+) samples\)',record)
    result['record_log_reported_samples']=int(reported[1]) if reported else None
    result['gaps']=[]
    if invalid_headers:result['gaps'].append('unparsedsampleheaders')
    if reported and int(reported[1])!=all_samples:result['gaps'].append('sampletotalmismatch')
    if wrapper.get('profile_partial'):result['gaps'].append('samplercap/earlyexitpartial')
    if truncated_symbols:result['gaps'].append('display_symbol_names_truncated')
    if not counts['measurement']:result['gaps'].append('nomeasurementsamples')
    result['semantics']=['All decodedsamples partition once byverifiedMONOtimestamp; measurement uses[T0,T1) exactly, otherphases separate.','Leafselfperiods are exclusive. Inclusiveancestor counters count each exactfunctiononcepersample and overlap; neveraddthem or equateleafselfcost withinclusivecost.','Exactsymbolstartswith AHState/CoState/Journal prefix; signatures containinganothernamespace inparameter/templatearguments do not alterclassification.','Physicalfunctionstacksonly; omitted/inlined/unknownframes or decode32cap mayloseancestors. No inferzeroCPU forunresolvedfunctions.','Originalformalresult/gates remainunchanged; profilerCPU overheadnotmeasured, data do notestablishSLO orcausalsourceperformance.']
    result['raw_sha_after']=hashlib.sha256(data.read_bytes()).hexdigest();assert result['raw_sha_after']==raw_sha
    result['status']='VERIFIED_MONO_MEASUREMENT_PROFILE_COMPLETE_WITH_LIMITS'
    text=json.dumps(result,indent=2);assert len(text.encode())<=8*1024*1024;save()
    print(json.dumps({'status':result['status'],'out':str(out),'samples':all_samples,'measurement_samples':counts['measurement'],'gaps':result['gaps']}),flush=True)
    return 0

if __name__=='__main__':raise SystemExit(main())
