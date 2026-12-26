from pathlib import Path
import collections,hashlib,io,json,os,re,struct,sys,zlib
import ctypes

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def birth(pid):
    try:
        return int(Path('/proc',str(pid),'stat').read_text().rsplit(') ',1)[1].split()[19])
    except FileNotFoundError:
        return None

decode_lz4=ctypes.CDLL("liblz4.so.1").LZ4_decompress_safe
decode_lz4.restype=ctypes.c_int
decode_lz4.argtypes=(ctypes.c_char_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int)

def inspect_wal(path):
    size = path.stat().st_size
    result = collections.Counter()
    last = 0
    checkpoint_frames = 0
    with path.open('rb') as wal:
        first = wal.read(28)
        if first[:8]==b'ARLOBBY2':
            last = struct.unpack_from('>Q', first, 12)[0]
            checkpoint_frames = struct.unpack_from('>I', first, 20)[0]
            result['checkpoint_revision'] = last
        else:
            assert first[:8]==b'ARLOBBY1'
            wal.seek(16)
        while header:=wal.read(24):
            kind = header[:4]
            assert kind in (b'KVTX', b'KVSP', b'KVDS', b'KVMS', b'KVLC') and len(header)==24
            length,rev,payload_crc,header_crc = struct.unpack_from('>IQII',header,4)
            end = wal.tell()+length
            assert 0<length<=4*1024*1024 and end<=size
            stored=wal.read(length)
            assert zlib.crc32(header[:20])==header_crc and zlib.crc32(stored)==payload_crc
            if checkpoint_frames:
                assert kind==b'KVTX' and rev==last
                checkpoint_frames-=1
                frame='checkpoint'
            else:
                assert rev==last+1
                last=rev
                frame=kind.decode()
            result[frame+'_frames']+=1
            result[frame+'_bytes']+=24+length
            if kind==b'KVLC':
                decoded_size,mode=struct.unpack_from('>II',stored)
                assert length<decoded_size<=4*1024*1024 and mode<=3
                out=ctypes.create_string_buffer(decoded_size)
                assert decode_lz4(stored[8:],out,length-8,decoded_size)==decoded_size
                payload=out.raw
                kind=(b'KVTX',b'KVSP',b'KVDS',b'KVMS')[mode]
                result['KVLC_original_payload_bytes']+=decoded_size
                result['KVLC_original_'+kind.decode()+'_frames']+=1
            else:
                payload=stored
            record=io.BytesIO(payload)
            end=len(payload)
            payload_end=end-(4 if kind==b'KVMS' else 0)
            count, = struct.unpack('>I',record.read(4))
            assert 0<count<=65536
            spliced=0
            for _ in range(count):
                tag,k,v = struct.unpack('>BII',record.read(9))
                assert tag in (0,1,2) and 0<k<=256 and (tag or not v)
                assert record.tell()+k+v<=payload_end
                key = record.read(k)
                if key in (b'authority/meta',b'authority/core'):
                    label = 'meta' if key==b'authority/meta' else 'core'
                    if tag==2:
                        assert v>=12
                        base, prefix, suffix = struct.unpack('>III',record.read(12))
                        assert prefix+suffix<=base
                        result[label+'_splice_bytes']+=v
                        result[label+'_logical_put_bytes']+=prefix+suffix+v-12
                        result[label+'_splice_mutations']+=1
                        record.seek(v-12,os.SEEK_CUR)
                        spliced+=1
                    else:
                        result[label+'_full_'+frame+'_bytes']+=v
                        if frame!='checkpoint':result[label+'_logical_put_bytes']+=v
                        record.seek(v,os.SEEK_CUR)
                elif key.startswith(b'room-directory/room/') and tag == 2:
                    assert v>=12
                    base, prefix, suffix = struct.unpack('>III',record.read(12))
                    assert prefix+suffix<=base
                    result['room_splice_bytes']+=v
                    result['room_logical_put_bytes']+=prefix+suffix+v-12
                    result['room_splice_mutations']+=1
                    record.seek(v-12,os.SEEK_CUR)
                    spliced+=1
                else:
                    assert tag!=2
                    if tag and key.startswith(b'room-directory/room/'):
                        result['room_full_'+frame+'_bytes']+=v
                    record.seek(v,os.SEEK_CUR)
            assert record.tell()==payload_end
            if kind==b'KVMS':
                expected, = struct.unpack('>I',record.read(4))
                assert 3<=expected<=count and spliced==expected
            else:
                assert spliced=={b'KVSP':1,b'KVDS':2}.get(kind,0)
            assert record.tell()==end
        assert wal.tell()==size and not checkpoint_frames
    result['last_revision']=last
    return dict(result)

def audit(run, root):
    ev=run/'evidence.json'
    e=json.loads(ev.read_text())
    assert e['status']=='controller_exited_requires_evidence_audit'
    final=max(root.glob('binding-*.json'), key=lambda p:int(p.stem.split('-')[1]))
    b=json.loads(final.read_text())
    assert b['closed'] and not b['cleanup_errors'] and not b['attestation_failed']
    known=(*b['processes'],*b['roles'].values())
    assert all(birth(item['pid'])!=item['birth'] for item in known)
    assert not e.get('controller_birth_remaining')
    gateway=next((root/'logs').glob('gateway-*.log'))
    lobby=next((root/'logs').glob('lobby-*.log'))
    end=collections.Counter()
    admission=None
    gateway_input=[]
    gateway_mux=[]
    room_log_summary=[]
    pattern=re.compile(r'event=request_end [^\n]*?msg_id=(\d+) code=(\d+)')
    with gateway.open() as lines:
        for line in lines:
            if match:=pattern.search(line):
                end[tuple(map(int,match.groups()))]+=1
            if line.startswith('{"schema_version":1,"service":"gateway","event":"gateway_room_input_log_summary"'):
                room_log_summary.append(json.loads(line))
            if line.startswith('connection_admission '):
                admission=line.strip()
            if line.startswith('gateway_room_input_admission '):
                gateway_input.append({k:int(n) for k,n in
                    (field.split('=',1) for field in line.split()[1:])})
            if line.startswith('gateway_room_input_mux '):
                gateway_mux.append({k:int(n) for k,n in
                    (field.split('=',1) for field in line.split()[1:])})
    assert admission is not None and len(gateway_input)==len(gateway_mux)==1
    summary, = room_log_summary
    assert summary['drained'] and summary['pending']==0
    assert summary['started']==summary['ended']==sum(summary['replied'].values())+sum(summary['cancelled'].values())
    assert summary['handler_events'] <= summary['started']
    assert summary['retained_pairs']+summary['suppressed_pairs']==summary['ended']
    assert not any(summary[k] for k in ('invalid_events','log_failures','late_events','overflow'))
    assert sum(n for (msg,_),n in end.items() if msg==50)==summary['retained_pairs']
    for msg_code in [key for key in end if key[0]==50]:
        del end[msg_code]
    for code in summary['replied']:
        n=summary['replied'][code]+summary['cancelled'][code]
        if n: end[(50,int(code))]=n
    gm=gateway_mux[0]
    assert gm['enabled']==1 and gm['window']==256 and gm['stopped']==1
    assert gm['requests']>=gm['admitted']==gm['completions']>=gm['replies']
    assert gm['inflight']==gm['connector_pending']==0
    assert set(gateway_input[0])=={'pending_limit','rpc_admission_overloaded',
        'rpc_completion_overloaded','rpc_physical_connection_overloaded'}
    assert all(n>=0 for n in gateway_input[0].values())
    phase=collections.Counter()
    formation=[]
    lobby_input=[]
    lobby_mux=[]
    stopped=[]
    pattern=re.compile(r'event=room_phase [^\n]*?phase=(\w+)')
    with lobby.open() as lines:
        for line in lines:
            if match:=pattern.search(line):
                phase[match[1]]+=1
            if line.startswith('{"service":"lobby","event":"formation_timing"'):
                formation.append(json.loads(line))
            if line.startswith('{"service":"lobby","event":"lobby_room_input_admission"'):
                entry=json.loads(line)
                lobby_input.append({k:val for k,val in entry.items() if k not in ('service','event')})
            if line.startswith('{"service":"lobby","state":"stopped"'):
                stopped.append(json.loads(line))
            if line.startswith('{"service":"lobby","event":"lobby_room_input_mux"'):
                lobby_mux.append(json.loads(line))
    assert len(formation)==len(stopped)==len(lobby_input)==len(lobby_mux)==1
    lm=lobby_mux[0]
    assert lm['accepted']==lm['completed'] and lm['active']==0 and lm['stopped']
    assert set(lobby_input[0])=={'service_overloaded','rpc_active_overloaded','inputs_on_publication'}
    assert all(type(n)==int and n>=0 for n in lobby_input[0].values())
    assert not any(stopped[0][k] for k in ('active','coordinator_pending','journal_pending','owner_pending'))
    tf=run/'lobby-thread-samples.json'
    assert sha(tf)==e['external_lobby_thread_samples']['sha256']
    profile=json.loads(tf.read_text());samples=profile['samples'];per_tid={}
    if samples:
        first,last=samples[0],samples[-1]
        for tid,row in last['threads'].items():
            start=first['threads'].get(tid)
            if start and start['birth']==row['birth']:
                per_tid[tid]={'main':int(tid)==first['pid'],'write_bytes_delta':row['write_bytes']-start['write_bytes'],'cpu_ns_delta':row['cpu_ns']-start['cpu_ns']}
    ref={'evidence_sha256':sha(ev),'all_known_owned_births_gone':True,'fixture_closed':True,'elapsed_seconds':e['elapsed_seconds'],'public_requests':[{'msg':msg,'code':code,'count':n} for (msg,code),n in sorted(end.items())],'phase_counts':dict(phase),'profile_sample_count':len(samples),'profile_errors':profile['errors'],'per_tid':per_tid,'gateway_admission':admission,'wal_headers_only_no_business_values':inspect_wal(root/'state/lobby/authority.wal'),'public_result':e['public_result'],'formation_timing':formation[0],'lobby_stop':stopped[0]}
    ref['room_input_admission']={'gateway':gateway_input[0],'lobby':lobby_input[0],
        'scope':'RoomInput-specific except Client physical connection and native Server active limits, which cover all methods. Native async completion may overlap upstream observability; transport timeout may suppress a reply.'}
    ref['room_input_mux']={'gateway':gm,'lobby':lm}
    ref['room_input_log_summary']=summary
    timing=ref['formation_timing']
    bounds=timing['inclusive_upper_ms']
    assert bounds==[1,5,10,25,50,100,250,500,1000]
    summaries={}
    def summarize(name, h):
        n=h['count']; counts=h['buckets']
        assert len(counts)==len(bounds)+1 and sum(counts)==n
        rank=(n*99+99)//100
        from itertools import accumulate
        bound=next((bound for bound,total in zip([*bounds,None],accumulate(counts)) if total>=rank),None) if n else None
        summaries[name]={'count':n,'p99_upper_ms':bound,'max_ms':h['max_ns']/1e6,
                         'over_10ms':sum(counts[3:]),'over_100ms':sum(counts[6:])}
    for name in ('ready_wait_completed','ready_wait_abandoned'):
        summarize(name,timing[name])
    for group,onset in timing['authority_jobs'].items():
        summarize('job.'+group,onset['queued_to_selected'])
    authority_commits=0
    for group,batch in timing['authority_batches'].items():
        fields=('build','journal_round_trip','publication','callbacks')
        assert len({batch[field]['count'] for field in fields})==1
        count=batch['build']['count']
        authority_commits+=count
        assert all(batch[k]<=count for k in ('with_applies','with_cutoffs','with_maintenance'))
        for field in fields:
            summarize('batch.'+group+'.'+field,batch[field])
    match_pump={}
    for name in ('match_status','match_control'):
        group=timing['authority_batches'][name]
        batches=group['build']['count']
        jobs=group['committed_jobs']
        mixed=group['mixed_match_control']
        assert batches<=jobs<=4*batches and 0<=mixed<=batches
        assert name!='match_status' or mixed==0
        match_pump[name]={'transactions':batches,'jobs':jobs,'mixed_commits':mixed,'jobs_per_tx':jobs/batches if batches else None}
    ref['match_pump']=match_pump
    disk=timing['journal']
    assert disk['committed']>0 and disk['checkpoint']['count']==disk['compactions']
    for field in ('writer_preparation','append_write','append_sync'):
        assert disk[field]['count']==disk['committed']
    assert authority_commits<=disk['committed']
    for field in ('worker_queue','writer_preparation','append_write','append_sync','checkpoint','owner_delivery'):
        summarize('journal.'+field,disk[field])
    assert timing['data_bytes']==0 and all(timing[k]>=0 for k in ('ready_dispatch_advances','first_roster_dispatch_advances','room_queries_on_publication','match_statuses_on_publication'))
    ref['bound_histogram_summary']={'scope':'Descriptive stage histogram percentiles, not original scheduled-to-durable-ACK P99. Batch histograms are correlated aggregate stages and must not be summed.',
                                         'samples':summaries}
    out=run/'runtime-audit-formation.json';out.write_text(json.dumps(ref,indent=2)+'\n')
    print(json.dumps({'audit':str(out),'sha256':sha(out),'phase_counts':ref['phase_counts'],
                       'public_result':{k:v for k,v in ref['public_result'].items() if k in
                       ('cleanup_errors','failure_kind','full_day35_acceptance','observer_heap_qualified','original_load_gates','phases',
                        'setup_timeout_retries','setup_playing_workers','setup_profile','setup_guard_seconds','whole_guard_seconds','cohort_elapsed_ns',
                        'takeover_elapsed_ns','pre_arm_elapsed_ns','normal_warm_status','normal_p99_upper_nanos','normal_seen')},'data':{k:timing[k] for k in ('data_bytes','data_bytes_peak','data_byte_rejected','ready_dispatch_advances','first_roster_dispatch_advances','room_queries_on_publication','match_statuses_on_publication')},
                      'match_pump':match_pump,'stage_summary':summaries},indent=2))

if __name__=='__main__':
    audit(*map(Path,sys.argv[1:]))
