from pathlib import Path
root=Path.cwd();cache=root/'.cache/day35-fairness';s=(cache/'native-baseline.cpp').read_text();s=s.replace('#include <unistd.h>','#include <unistd.h>\n#include <sys/prctl.h>')
s=s.replace('h.open();h.bootstrap();h.warmup();result=h.measure();ran=true;', 'h.open();h.bootstrap();h.warmup();h.debugState();ran=false;')
s=s.replace('if(argc!=2)return 64;', 'if(argc!=2)return 64;std::cout<<"[DEBUG-day35-profile] ptracer_result="<<::prctl(PR_SET_PTRACER,PR_SET_PTRACER_ANY)<<std::endl;')
s=s.replace('auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;', 'auto deadline=Mono::now()+45s;auto due=Mono::now()+50ms;auto report=Mono::now()+1s;')
s=s.replace('while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();if(now>=due)', 'while(!allStarted()&&Mono::now()<deadline){auto now=Mono::now();if(now>=report){debugState();sample("profile_warmup");report=now+1s;}if(now>=due)')
s=s.replace('std::size_t inbox=0,cutoffs=0;', 'std::size_t inbox=0,cutoffs=0,started=0;for(const auto& [identity,image]:view->roomImages){(void)identity;started+=image->actor.tick>0;}')
s=s.replace('std::cout<<"ACTUAL_STATE revision="', 'auto wa=a->stats(),wb=b->stats();std::cout<<"[DEBUG-day35-profile] first_tick_rooms="<<started<<" healthy_workers="<<co.healthyWorkers<<" coord_pending="<<co.inflight<<" coord_rpc="<<co.rpcInflight<<" coord_wal="<<co.walInflight<<" worker_a_peers="<<wa.rpcPeers<<" worker_b_peers="<<wb.rpcPeers<<" worker_a_rpc_active="<<wa.rpcActive<<" worker_b_rpc_active="<<wb.rpcActive<<" worker_a_jobs="<<wa.activeJobs<<" worker_b_jobs="<<wb.activeJobs<<" worker_a_routes="<<wa.activeRoutes<<" worker_b_routes="<<wb.activeRoutes<<" ACTUAL_STATE revision="')
(cache/'native-profile.cpp').write_text(s)
s=(cache/'run-native-baseline.py').read_text();s=s.replace("'native-baseline-'+time.strftime", "'native-profile-'+time.strftime").replace("source=cache/'native-baseline.cpp'", "source=cache/'native-profile.cpp'")
s=s.replace("'native-baseline.cpp').write_bytes", "'native-profile.cpp').write_bytes")
s=s.replace("evidence['configuration']=dict(", "evidence['diagnostic_only']=True;evidence['configuration']=dict(")
needle=''' try:rc=child.wait(timeout=240)'''
replacement=''' ready_end=time.monotonic()+70
 while child.poll() is None and time.monotonic()<ready_end:
  if 'BOOTSTRAP_COMPLETE' in (out/'run.log').read_text():break
  time.sleep(.1)
 probes=[]
 if child.poll() is None and 'BOOTSTRAP_COMPLETE' in (out/'run.log').read_text():
  for label,cmd,budget in [
   ('perf-record',['/usr/local/bin/perf','record','-F','99','--call-graph','fp','-p',str(child.pid),'-o',str(out/'perf.data'),'--','sleep','8'],20),
   ('gdb-stacks',['/usr/bin/gdb','-q','-batch','-p',str(child.pid),'-ex','set pagination off','-ex','thread apply all bt 18','-ex','detach'],20)]:
   t=time.monotonic()
   with (out/(label+'.log')).open('w') as p_log:
    try:p=subprocess.run(cmd,stdout=p_log,stderr=subprocess.STDOUT,timeout=budget);probes.append(dict(label=label,command=cmd,exit_code=p.returncode,elapsed=time.monotonic()-t))
    except subprocess.TimeoutExpired:probes.append(dict(label=label,command=cmd,exit_code=124,elapsed=time.monotonic()-t))
  if (out/'perf.data').is_file() and (out/'perf.data').stat().st_size:
   cmd=['/usr/local/bin/perf','report','--stdio','--no-children','--sort','symbol','--percent-limit','1','-i',str(out/'perf.data')]
   with (out/'perf-report.log').open('w') as p_log:p=subprocess.run(cmd,stdout=p_log,stderr=subprocess.STDOUT,timeout=20)
 evidence['probes']=probes
 try:rc=child.wait(timeout=160)'''
assert needle in s;s=s.replace(needle,replacement)
s=s.replace("'ACTUAL_STATE '","'ACTUAL_STATE ','[DEBUG-day35-profile] '")
s=s.replace("raise SystemExit(0 if evidence['expected_structural_red_observed'] else 1)","raise SystemExit(0 if result.get('closed')==1 and evidence['native_pid_gone'] else 1)")
(cache/'run-native-profile.py').write_text(s)
print('cache-only profile helper and runner prepared; production TU unchanged')