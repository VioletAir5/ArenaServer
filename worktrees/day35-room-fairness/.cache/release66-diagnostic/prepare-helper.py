from pathlib import Path
import hashlib,json
r=Path(__file__).resolve().parents[2];c=Path(__file__).resolve().parent
origin=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime/.cache/archive-component-baseline/native-stage3-manual2s.cpp')
s=origin.read_text()
s=s.replace('struct Metrics{','std::size_t taskCount(){std::size_t n=0;for(const auto& p:std::filesystem::directory_iterator("/proc/self/task")){(void)p;++n;}return n;}\nstruct Metrics{',1)
needle=' sample("physical_closed");'
assert needle in s
s=s.replace(needle,''' const auto au=authority?authority->stats():Authority::Stats{};
 const auto co=coordinator?coordinator->stats():RoomCoordinator::Stats{};
 const auto wa=a?a->stats():service::room::RoomWorker::Stats{};
 const auto wb=b?b->stats():service::room::RoomWorker::Stats{};
 const auto arCheck=archiver?archiver->stats():ReplayArchiver::Stats{};
 const auto stCheck=archive?archive->stats():ReplayArchiveStore::Stats{};
 const auto workerDrained=[](const auto& w){return w.stopped&&w.journalClosed&&!w.journalPending&&!w.activeJobs&&!w.computing&&!w.pendingOperations&&!w.pendingBytes&&!w.rpcPeers&&!w.rpcActive&&!w.completionFailed;};
 const bool physical=!au.pending&&!au.roomPending&&!au.writeInFlight&&au.journal.closed&&
   co.stopped&&!co.inflight&&!co.rpcInflight&&!co.walInflight&&!co.cacheHintInflight&&
   workerDrained(wa)&&workerDrained(wb)&&arCheck.stopped&&!arCheck.pending&&!arCheck.pendingBytes&&
   stCheck.closed&&!stCheck.pending&&!stCheck.pendingBytes&&!stCheck.reservedBytes&&!stCheck.reservedFiles;
 std::cout<<"PHYSICAL_BARRIER proven="<<physical<<" authority_pending="<<au.pending<<" authority_wal_closed="<<au.journal.closed
 <<" worker_a_jobs="<<wa.activeJobs<<" worker_a_computing="<<wa.computing<<" worker_a_ops="<<wa.pendingOperations<<" worker_a_bytes="<<wa.pendingBytes<<" worker_a_rpc="<<wa.rpcActive<<" worker_a_peers="<<wa.rpcPeers<<" worker_a_wal_closed="<<wa.journalClosed
 <<" worker_b_jobs="<<wb.activeJobs<<" worker_b_computing="<<wb.computing<<" worker_b_ops="<<wb.pendingOperations<<" worker_b_bytes="<<wb.pendingBytes<<" worker_b_rpc="<<wb.rpcActive<<" worker_b_peers="<<wb.rpcPeers<<" worker_b_wal_closed="<<wb.journalClosed<<std::endl;
 if(!physical)return false;
 sample("physical_closed");''',1)
s=s.replace('const auto before=fdCount();Metrics result;', 'const auto before=fdCount(),threadsBefore=taskCount();Metrics result;',1)
s=s.replace('const auto after=fdCount();std::cout<<"RESULT', 'const auto after=fdCount(),threadsAfter=taskCount();std::cout<<"RESULT',1)
s=s.replace('<<" fd_peak="<<peakFD', '<<" threads_before="<<threadsBefore<<" threads_after="<<threadsAfter<<" fd_peak="<<peakFD',1)
s=s.replace('!ran||!closed||before!=after?3:', '!ran||!closed||before!=after||threadsBefore!=threadsAfter?3:',1)
(c/'native-release66-manual2s.cpp').write_text(s)
report={'origin':str(origin),'origin_sha':hashlib.sha256(origin.read_bytes()).hexdigest(),'candidate_sha':hashlib.sha256((c/'native-release66-manual2s.cpp').read_bytes()).hexdigest(),'parameter_changes':False,'added_checks':['explicit physical queues/bytes/RPC/3journal closed before reset','FD/thread baseline after facade resets and io poll'],'active_routes_zero_required':False,'scope':'manual2s diagnostic only; no hot, no P99, no formal SLO','guards_unchanged':{'all1000_warm_s':45,'drain_s':30,'quiet_ms':100,'signals':40,'measurement_s':2,'expected_due':40000,'combined_close_s':60,'perphase_close_s':30}}
(c/'helper-plan.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))