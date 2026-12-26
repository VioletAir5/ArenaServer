from pathlib import Path
import ast,json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-observability/perf-owner-47eda';p=cache/'sample-once.py';s=p.read_text()
s=s.replace("'inclusive_overlap_never_add':rank(inclusive,total),", "'inclusive_overlap_never_add':rank(inclusive,total),'inclusive_project_or_typed_handler_overlap':rank(collections.Counter({k:v for k,v in inclusive.items() if any(q in k for q in ['arena::','service::','Harness::'])}),total),")
s=s.replace("assert measurement['actual_signals']==40 and measurement['expected_due']==40000", "e['physical_closed']=True\n        assert measurement['actual_signals']==40 and measurement['expected_due']==40000")
s=s.replace("        save();print(json.dumps({'state':e['state'],'out':str(out),'error':e.get('error')}),flush=True)", """        e['final_owned_native_pid_gone']=native is None or not Path(f'/proc/{native.pid}').exists()
        e['final_owned_perf_pid_gone']=perf is None or not Path(f'/proc/{perf.pid}').exists()
        e['final_owned_native_group_gone']=native is None or group_gone(native.pid)
        e['final_owned_perf_group_gone']=perf is None or group_gone(perf.pid)
        try:
            stable();e['source_and_parent_artifacts_stable']=True
        except Exception as exc:e['closure_after_error']=repr(exc)
        save();print(json.dumps({'state':e['state'],'out':str(out),'error':e.get('error')}),flush=True)""")
p.write_text(s);ast.parse(s)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
parent=root/'.cache/authority-wake-release/wake-47eda331';e=json.loads((parent/'evidence.json').read_text())
helper=next(Path(c[c.index('-c')+1]) for c in e['fresh_compile_commands'] if Path(c[c.index('-c')+1]).name=='native-release66-co128-manual2s.cpp')
plan={'state':'CACHE_ONLY_RUNNER_AST_PASS_NOT_RUN_NOT_ATTACHED','source_commit':'47eda331df669528728ebc2ec26149d21f54ca9a',
'parent_evidence':str(parent/'evidence.json'),'parent_evidence_sha_at_preparation':sha(parent/'evidence.json'),'parent_stage':e['stage'],
'helper_source':str(helper),'helper_source_sha256':sha(helper),'helper_elf':str(parent/'helper'),'helper_elf_sha256':sha(parent/'helper'),
'runner':str(p),'runner_sha256':sha(p),'perf_path':'/usr/local/bin/perf','perf_sha256':sha('/usr/local/bin/perf'),
'perf_command':['/usr/local/bin/perf','record','--no-buildid','--no-buildid-cache','--no-inherit','-e','cycles:u','-F','199','--clockid','mono','--call-graph','dwarf,8192','-t','OWNER_PID','-o','NEW_OUT/perf.data','--','python3','-c','bounded native-PID/starttime liveness monitor'],
'finalize':'Perf workload is an external tiny monitor that exits0 after the unchanged native helper exits; this makes record finish normally, then fixed60s finalization guard. No SIGINT/negative exit reclassification. Any event/attach/read failure is preserved, no fallback or retry.',
'window_definition':'start = due_signals[0].absolute_due_ns - 100000000, exactly the original measure() Clock::now() anchor sample, shortly AFTER before-snapshot load; end = last_due + 10000000 + MEASUREMENT observer_lateness_ns, exactly capturedAt clock sample immediately BEFORE final snapshot.load. No exact original phase coldS0/S1 exists in this unmodified helper; do not claim one.',
'intervals':['all_recorded','pre_anchor_setup_warm','derived_measure_anchor_to_capture_request inclusive bounds','after_capture_request_and_close includes CSV/debug bookkeeping, not solely shutdown'],
'unchanged_workload':'Exact existing helper ELF/source: manual autoTicks=false,Co128/maxBatch128,1000trusted unmanaged1player rooms,40manualpulse/2s40000due,45warm/30quiet/60combinedphysicalclose. No hot/formal60s or source modification; no compile.',
'guards':['Once.claim enforces one attempt including tool failure','gitHEAD/sourcearchive/fullparent1198artifact hash stability','noLD_PRELOAD','owner mainTID only/noinherit/all decodedTID equality','perf exit0 + normal header/record boundaries + no lost + perf script exit0/decodedcount match/targetwindow samples','no perf report due previous actualreader SIGSEGV','source/helper/archives never overwritten','actual native physical3WAL/Store/FD/thread/PID/group checks, native exit2 remains throughputfailure'],
'interpretation':['Leaf IP period weights are mutually exclusive USER CYCLES, not exact milliseconds; generated/inlined/unknown frames reported. Inclusive memberships overlap and never summed.','Nearest project ancestor categories assign each sample once, retaining unknown/shared; not equivalent to allocating all destructor cost to its original business owner.','No sample percentage multiplied by historical1778ms CPU. CLOCK_THREAD includes kernel but cycles:u does not; user-cycle fractions cannot explain kernel socket syscalls.','Record full/warm/derived-window/aftercapture separately, exact sample count and frame/source/root coverage, low-sample flag below200.','Raw RT/MONO/RAW every10ms and owner utime/stime ticks are external diagnostic observations only; do not replace clocks or call sampled tick boundaries exactCPU.','This changes diagnostic overhead; not SLO, not clean throughput speedup versus unprofiled run.'],
'historical_sources':{str(root/'.cache/day35-fairness/release-steady-profile-proposal-20261104/run.py'):sha(root/'.cache/day35-fairness/release-steady-profile-proposal-20261104/run.py'),str(root/'.cache/day35-fairness/release-steady-profile-proposal-20261104/parse-perf-script.py'):sha(root/'.cache/day35-fairness/release-steady-profile-proposal-20261104/parse-perf-script.py')},
'historical_scope':'4dea record375samples/0lost, script0/sourceframes322of352owner; report -11/toolgap preserved. Only decoder grammar reused; no old sampling ranking or source SHA carried as current.',
'preflight_only':{'perf_version':'6.18.40.1.g14794180686c','kernel':'6.18.54.1-microsoft-standard-WSL2','dwarf_unwind_build_support':True,'cycles_listed':True,'cycles_open_or_attach_new_pid_not_tested':True,'perf_event_paranoid':2,'ptrace_scope':1,'gprofng':None,'bpftrace':None,'bpftool':'wrapper exits2, no matchingkernelbinary','no_sysctl_install_or_attach_performed':True},
'no_native':True}
(cache/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
print(json.dumps({'runner_sha':sha(p),'plan_sha':sha(cache/'plan.json'),'helper_sha':plan['helper_source_sha256'],'elf_sha':plan['helper_elf_sha256'],'lines':len(s.splitlines()),'ast':'PASS','not_run':True},indent=2));print(subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True))