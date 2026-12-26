#!/usr/bin/env python3
"""Sealed ACK footer analysis only; no workload, signal, clock mutation or performance inference."""
from pathlib import Path
import argparse,csv,hashlib,json,re
C=Path(__file__).resolve().parent
MAX_U64=2**64-1;MAX_INSTANCES=32;MAX_ISSUES=64;MAX_LINE=65536
SCHEMA_KEYS={'schema','kind','scope','instance','begin_ns','end_ns','flags','rows'}
CLASSES={'AH':['closedIngress','pureBuilders','generic_including_bootstrap','zeroJobsTickOrMaintenance'],'Co':['Data','ControlAdmin'],'Worker':['create','stage','activate','freeze','retire','execute','bootstrap','Other']}
BIN_RANGES=[(0,0),(1,1),(2,2)]+[(2**n+1,2**(n+1)) for n in range(1,16)]+[(65537,MAX_U64)]
assert len(BIN_RANGES)==19

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def strict_json(raw):
    def pairs(values):
        result={}
        for k,v in values:
            if k in result:raise ValueError('duplicate JSON key')
            result[k]=v
        return result
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda x:(_ for _ in ()).throw(ValueError('nonfiniteJSON')))
def fields(line):
    result={}
    for token in line.split():
        if '=' in token:
            k,v=token.split('=',1)
            if k in result:raise ValueError('duplicate marker key')
            try:v=int(v)
            except ValueError:pass
            result[k]=v
    return result
ap=argparse.ArgumentParser();ap.add_argument('--bindings',type=Path,default=C/'analysis-bindings.json');ap.add_argument('--execute-offline-analysis',action='store_true');args=ap.parse_args()
if not args.execute_offline_analysis:raise SystemExit('PREPARED_ONLY: separate Root terminal/offline grant required')
binding=json.loads(args.bindings.read_text());assert binding['state']=='FROZEN_SEALED_ROOT_REVIEWED','UNBOUND: terminal hashes and Root review required'
required=['analyzer_sha256','source_commit','build_evidence','build_evidence_sha256','ELF','ELF_sha256','supervised_out','supervisor_evidence','supervisor_evidence_sha256','clock_evidence','clock_evidence_sha256','outer_evidence','outer_evidence_sha256','native_stdout','native_stdout_sha256','native_stdout_bytes','native_stderr','native_stderr_sha256','native_stderr_bytes','analysis_out']
assert all(binding.get(k) is not None and binding.get(k)!='' for k in required),'NULL future binding: refuse before reading runtime raw'
assert sha(__file__)==binding['analyzer_sha256']
source_inputs=binding['source_inputs'];assert source_inputs and all(sha(p)==h for p,h in source_inputs.items())
files={binding[path]:binding[digest] for path,digest in [('build_evidence','build_evidence_sha256'),('supervisor_evidence','supervisor_evidence_sha256'),('clock_evidence','clock_evidence_sha256'),('outer_evidence','outer_evidence_sha256'),('native_stdout','native_stdout_sha256'),('native_stderr','native_stderr_sha256')]}
assert all(sha(p)==h for p,h in files.items()),'Bound sealed input hash mismatch'
assert Path(binding['native_stdout']).stat().st_size==binding['native_stdout_bytes'] and Path(binding['native_stderr']).stat().st_size==binding['native_stderr_bytes']
if binding['perf']['requested']:
    assert binding['perf']['path'] and binding['perf']['sha256'],'Perf hash remainsNULL'
    assert sha(binding['perf']['path'])==binding['perf']['sha256'];files[binding['perf']['path']]=binding['perf']['sha256']
built=json.loads(Path(binding['build_evidence']).read_text());e=json.loads(Path(binding['supervisor_evidence']).read_text());clock=json.loads(Path(binding['clock_evidence']).read_text())
assert built['status']=='BUILT_DIAGNOSTIC_NOT_RUN' and built['source_commit']==e['source_commit']==binding['source_commit']
assert e.get('native_exit') is not None and not e.get('raw_files_may_still_grow') and e.get('all_processes_gone') and e.get('all_threads_gone') and e.get('group_gone'),'Native not sealed/closed'
assert clock.get('all_owned_gone') and clock.get('status')!='SUPERVISOR_RUNNING','Observers not sealed/closed'
assert built['ELF']==binding['ELF'] and built['ELF_sha256']==binding['ELF_sha256'] and sha(binding['ELF'])==binding['ELF_sha256']
assert e.get('actual_build_evidence_sha')==binding['build_evidence_sha256'] and e.get('actual_ELF_sha')==binding['ELF_sha256']
for key in ['native_stdout','native_stderr']:
    p=Path(binding[key]);record=e['raw_files'][p.name];assert record['sha256']==binding[key+'_sha256'] and record['bytes']==binding[key+'_bytes']
assert Path(binding['native_stdout']).parent==Path(binding['native_stderr']).parent==Path(binding['supervised_out'])==Path(binding['supervisor_evidence']).parent
out=Path(binding['analysis_out']).resolve();assert out.is_relative_to(C) and not out.exists();out.mkdir()
files[str(args.bindings)]=sha(args.bindings);files[str(binding['ELF'])]=binding['ELF_sha256'];files.update(source_inputs)
issues=[];issue_count=0;checks={};footer_count=0;gap_count=0;invalid_count=0

def issue(kind,detail):
    global issue_count
    issue_count+=1
    if len(issues)<MAX_ISSUES:issues.append({'kind':kind,'detail':str(detail)[:300]})
def check(name,value):
    checks[name]=bool(value)
    if not value:issue('qualification',name)
def lines(path):
    with Path(path).open('rb') as f:
        number=0
        while True:
            raw=f.readline(MAX_LINE+1)
            if not raw:break
            number+=1
            if len(raw)>MAX_LINE:
                issue('oversized_log_line',str(path)+':'+str(number))
                while raw and not raw.endswith(b'\n'):raw=f.readline(MAX_LINE+1)
                continue
            yield number,raw

def histogram(hist,total):
    count=sum(hist);lower=sum(n*lo for n,(lo,hi) in zip(hist,BIN_RANGES));upper=sum(n*hi for n,(lo,hi) in zip(hist,BIN_RANGES))
    return {'bins':hist,'ACK_count':count,'recorded_value_sum':total,'minimum_possible_sum':lower,'maximum_possible_sum':upper,'sum_within_bin_bounds':lower<=total<=upper,'count_within_u64':count<=MAX_U64}
instances=[];seen=set()
for line_number,raw in lines(binding['native_stderr']):
    if b'[ACK-BATCH-DIAG-GAP]' in raw:gap_count+=1;issue('GAP_footer',line_number)
    if not raw.startswith(b'[ACK-BATCH-DIAG] '):continue
    footer_count+=1
    if footer_count>MAX_INSTANCES:issue('too_many_footer_instances',footer_count);continue
    try:
        assert len(raw)<=4096 and raw.endswith(b'\n'),'oversized or incomplete footer'
        x=strict_json(raw[len(b'[ACK-BATCH-DIAG] '):].decode('ascii'))
        assert set(x)==SCHEMA_KEYS and type(x['schema']) is int and x['schema']==1,'schema/keys'
        assert x['kind'] in CLASSES,'unknown kind'
        assert all(type(x[k]) is int and 0<=x[k]<=MAX_U64 for k in ['instance','begin_ns','end_ns','flags']),'integer fields'
        assert x['instance']>0 and x['begin_ns']>0 and x['end_ns']>=x['begin_ns'],'identity/clock'
        assert x['scope']==('ACK_OWNER_DRAINED' if x['kind']=='Worker' else 'OWNER_STOPPED'),'owner scope'
        assert x['instance'] not in seen,'duplicate process-global instance ordinal'
        seen.add(x['instance']);kind=x['kind'];width=42 if kind=='AH' else 21
        assert len(x['rows'])==len(CLASSES[kind]) and all(type(row) is list and len(row)==width for row in x['rows']),'matrix shape'
        assert all(type(v) is int and 0<=v<=MAX_U64 for row in x['rows'] for v in row),'row uint64'
        valid=x['flags']==0
        if not valid:issue('nonzero_footer_flags',{'instance':x['instance'],'flags':x['flags']})
        rows=[]
        for label,row in zip(CLASSES[kind],x['rows']):
            if kind=='AH':
                first=histogram(row[:19],row[38]);second=histogram(row[19:38],row[39]);same_population=first['ACK_count']==second['ACK_count'];commands=row[39];ticks=row[40];applies=row[41]
                constraints=first['sum_within_bin_bounds'] and second['sum_within_bin_bounds'] and first['count_within_u64'] and second['count_within_u64'] and same_population and ticks+applies<=commands
                rows.append({'class':label,'jobs_per_successful_AH_commit':first,'commands_per_successful_AH_commit':second,'jobs_sum':row[38],'commands_sum':commands,'TickAccepts_sum':ticks,'RoomApply_commands_sum':applies,'two_histograms_same_ACK_population':same_population,'constraints_valid':constraints})
            else:
                h=histogram(row[:19],row[19]);constraints=h['sum_within_bin_bounds'] and h['count_within_u64']
                rows.append({'class':label,'selected_actions_per_successful_submission_ACK' if kind=='Co' else 'KV_mutations_per_successful_durable_job_ACK':h,'selected_actions_sum' if kind=='Co' else 'KV_mutations_sum':row[19],'actual_emitted_commands_sum' if kind=='Co' else 'job_operations_sum':row[20],'constraints_valid':constraints})
            if not constraints:valid=False;issue('histogram_arithmetic',{'instance':x['instance'],'class':label})
        instances.append({'kind':kind,'instance':x['instance'],'scope':x['scope'],'begin_ns':x['begin_ns'],'end_ns':x['end_ns'],'flags':x['flags'],'source_line':line_number,'usable_whole_instance_counter':valid,'rows':rows,'worker_node_identity':None if kind=='Worker' else 'not_applicable'})
    except (AssertionError,ValueError,KeyError,TypeError,UnicodeError) as error:
        invalid_count+=1;issue('invalid_footer',{'line':line_number,'error':str(error)[:200]})

wanted={'SCOPE','AUTOMATIC_INSTANCE','BRIDGE_RESULT','COHORT_CAPTURE','HOT_CAPTURE','HOT_FINAL','OWNERS_BARRIER','PHYSICAL_BARRIER','COMPONENT_OWNER_FINAL','COMPONENT_WORKER_FINAL'};records={};errors=[]
for line_number,raw in lines(binding['native_stdout']):
    text=raw.decode('utf8',errors='replace');tag=text.split(' ',1)[0]
    if tag in wanted:
        rows=records.setdefault(tag,[])
        if len(rows)>=16:issue('excess_native_marker',tag);continue
        try:rows.append(fields(text))
        except ValueError as error:issue('invalid_native_marker',tag+':'+str(error))
    elif text.startswith(('BRIDGE_ERROR','CLOSE_FAILURE')):
        if len(errors)<16:errors.append(text.rstrip()[:300])
def one(tag):
    values=records.get(tag,[])
    return values[0] if len(values)==1 else {}
owner_finals=records.get('COMPONENT_OWNER_FINAL',[]);worker_finals=records.get('COMPONENT_WORKER_FINAL',[]);generations=[x.get('owner_generation') for x in owner_finals]
expected={'AH':None,'Co':None,'Worker':None};expected_proven=False
if owner_finals and len(generations)==len(set(generations)) and all(x.get(k) in (0,1) for x in owner_finals for k in ['authority_present','coordinator_present']):
    expected['AH']=sum(x['authority_present'] for x in owner_finals);expected['Co']=sum(x['coordinator_present'] for x in owner_finals)
else:issue('expected_owner_states_unproven','Missing/duplicate/invalid owner-generation final records')
if len(worker_finals)==1 and all(worker_finals[0].get(k) in (0,1) for k in ['worker_a_present','worker_b_present']):expected['Worker']=worker_finals[0]['worker_a_present']+worker_finals[0]['worker_b_present']
else:issue('expected_worker_states_unproven','No unique final present-state record; never infer node from ordinal')
actual={kind:sum(x['kind']==kind for x in instances) for kind in CLASSES};missing={kind:None if expected[kind] is None else max(0,expected[kind]-actual[kind]) for kind in CLASSES};extra={kind:None if expected[kind] is None else max(0,actual[kind]-expected[kind]) for kind in CLASSES}
check('expected_states_have_all_once_footers',all(expected[k] is not None and actual[k]==expected[k] for k in CLASSES))
check('footer_schema_flags_and_histograms_valid',footer_count==len(instances) and invalid_count==0 and gap_count==0 and all(x['usable_whole_instance_counter'] for x in instances))
check('native_metadata_records_match_evidence',owner_finals==e.get('component_owner_finals') and worker_finals==e.get('component_worker_finals') and one('AUTOMATIC_INSTANCE')==e.get('automatic_instance') and one('BRIDGE_RESULT')==e.get('result') and one('SCOPE')==e.get('actual_scope'))
auto=one('AUTOMATIC_INSTANCE');scope=one('SCOPE');capture=one('COHORT_CAPTURE');hotcap=one('HOT_CAPTURE');result=one('BRIDGE_RESULT');hot=one('HOT_FINAL')
check('full_source_constructed_state_chain',sorted(generations)==[1,2] and expected=={'AH':2,'Co':2,'Worker':2} and all(x.get('authority_present')==x.get('coordinator_present')==1 for x in owner_finals) and len(worker_finals)==1 and worker_finals[0].get('owner_generation')==2)
check('actual_automatic_instance_original_scope',auto.get('bound')==auto.get('worker_uuid_preserved')==1 and auto.get('T0_ns',0)-auto.get('warm_start_ns',0)==10000000000 and auto.get('T1_ns',0)-auto.get('T0_ns',0)==60000000000 and scope.get('normal_rooms')==1000 and scope.get('hot_rooms')==1 and scope.get('signed_players')==2002 and scope.get('formal_profile')==1)
barriers=records.get('OWNERS_BARRIER',[]);physical=records.get('PHYSICAL_BARRIER',[])
check('two_original_owner_barriers_closed',len(barriers)==2 and all(x.get('proven')==x.get('authority_wal_closed')==x.get('archive_closed')==1 and x.get('controller_pending')==x.get('store_pending')==0 for x in barriers))
check('original_physical_barrier_independent_of_worker_footer',len(physical)==1 and physical[0].get('proven')==1 and all(physical[0].get(k)==1 for k in ['authority_wal_closed','worker_a_wal_closed','worker_b_wal_closed']) and all(physical[0].get(k)==0 for k in ['worker_a_jobs','worker_b_jobs','worker_a_ops','worker_b_ops','worker_a_bytes','worker_b_bytes','worker_a_rpc','worker_b_rpc','worker_a_peers','worker_b_peers']))
check('recorded_input_hashes_and_observer_plan_stable',e.get('hashes_stable_before_after') is True and clock.get('observer_plan_stable') is True)
check('natural_closed_original_gates_not_redefined',e.get('forced') is False and not e.get('signals_sent') and not e.get('ungraceful_close') and e.get('native_physical_close_proven') and e.get('formal_slo') is False and e.get('diagnostic_not_SLO') is True and not clock.get('observer_gaps') and clock.get('sidecar_rc')==0)
full_tail_errors={'BRIDGE_ERROR cohort incomplete at original30s tail guard','BRIDGE_ERROR cohort completed beyond original tail guard'}
full_window=(capture.get('end_reached')==1 and bool(hotcap)) or bool(set(errors)&full_tail_errors)
check('original_window_attempt_reached_T1_or_original_tail',full_window)
check('all_bound_inputs_unchanged',all(sha(p)==h for p,h in files.items()))
full=all(checks.values()) and issue_count==0
report={'status':'FULL_ACK_DIAGNOSTIC_COMPLETE_ORIGINAL_GATE_VALUE_PRESERVED' if full else 'ACK_DIAGNOSTIC_GAP_AVAILABLE_COUNTS_ONLY','diagnostic_not_SLO':True,'formal_slo':False,'source_commit':binding['source_commit'],'analyzer_sha256':sha(__file__),'full_profile_diagnostic_complete':full,'checks':checks,'issue_count':issue_count,'issues_first64':issues,'issues_truncated':issue_count>len(issues),'footer_count':footer_count,'invalid_footer_count':invalid_count,'GAP_footer_count':gap_count,'expected_constructed_states':expected,'actual_footer_instances':actual,'missing_proven_states':missing,'extra_footer_instances':extra,'owner_generation_source_records':owner_finals,'worker_source_record':worker_finals,'instances':instances,'source_construction_contract':'Original unchangedhelper opensbootstrapAH+Co thenoneautomaticAH+Co; retainsactualtwoWorkerobjects/UUIDs. Presence+generation recordsqualifyexpectedstates; failedconstructors mayconsumeordinalwithoutfooter. No contiguous IDrequirement, no worker-a/b mapping.','whole_instance_only':True,'original_native_gates_met':e.get('native_original_gates_met'),'forced':e.get('forced'),'native_exit':e.get('native_exit'),'original_result':result,'original_capture':capture or None,'original_HOT_final':hot,'original_HOT_capture':hotcap or None,'native_errors':errors,'automatic_instance':auto,'barriers':{'owners':barriers,'physical':physical},'input_sha256':files,'nonclaims':['AHsuccessfulcommit/CoSubmissionACK/WorkerdurableJobACK aredistinctpopulations; neveraddthem asoneWAL/fdatasync count.','Co selectedactions mayincludeactionbuilderfalse; actualemittedcommands isseparate.','WorkerExecute compute-only jobs produce no durableACK bins. WorkerACK_OWNER_DRAINED footerdoesNOTproveStopped/diskclosed; physicalbarrier isindependent.','No T0/T1phasehistogram, request-finalACKlatency, fdatasyncsyscallsize, physicalparallelism, CPUcausality orSLOpassclaim.','Footeronlyordinal cannotidentifyWorker-a/b. IDholes arevalidwhenconstructorsfail.','Earlyfailure/unknownexpectedstates/flags/GAP/missingfooter yieldsdiagnosticgap; availableinstancecounts arelabelled, neverfakefullsuccess.','Boundouter/perfmetadata ishash-preserved only; thisanalyzerdoesnotdecodeperf orindependentlyauditouterprocessidentityschema.']}
encoded=(json.dumps(report,indent=2)+'\n').encode();assert len(encoded)<=1048576,'Bounded analysisoutput exceeded1MiB'
path=out/'ack-counts-analysis.json';path.write_bytes(encoded);print(json.dumps({'analysis':str(path),'sha256':sha(path),'status':report['status'],'full_profile_diagnostic_complete':full,'expected':expected,'actual':actual,'issues':issue_count,'native_original_gates_met':e.get('native_original_gates_met'),'forced':e.get('forced')},indent=2));raise SystemExit(0 if full else 1)
