from pathlib import Path
import argparse,csv,datetime,errno,hashlib,json,os,platform,re,resource,signal,subprocess,threading,time,traceback
CACHE=Path(__file__).resolve().parent
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def stat_value(text):
    end=text.rfind(')'); begin=text.find('('); fields=text[end+2:].split()
    if begin<0 or end<begin or len(fields)<20:raise ValueError('stat layout')
    return int(text[:begin].strip()),text[begin+1:end],int(fields[11]),int(fields[12]),int(fields[19])
def read_stat(path):
    before=time.monotonic_ns(); text=path.read_text(); after=time.monotonic_ns()
    tid,comm,user,system,start=stat_value(text)
    return dict(tid=tid,comm=comm,utime=user,stime=system,start_ticks=start,read_before_ns=before,read_after_ns=after)
def role_of(target,state):
    target=target.removesuffix(' (deleted)')
    if not target.startswith('/'):return ''
    path=Path(os.path.normpath(target))
    try:parts=path.relative_to(state).parts
    except ValueError:return ''
    if not parts:return ''
    if parts[0]=='room-a':return 'WorkerA_writer'
    if parts[0]=='room-b':return 'WorkerB_writer'
    if len(parts)>1 and parts[:2]==('lobby','archives'):return 'Store_writer'
    if len(parts)==2 and parts[0]=='lobby' and parts[1].startswith('authority.'):return 'Authority_writer'
    return ''
class Clocks:
    # Same external RT/MONO/RAW observation loop as the accepted parent runner.
    def __init__(self,out):self.done=threading.Event();self.rows=[];self.out=out
    def start(self):
        def loop():
            with self.out.open('w',newline='') as f:
                writer=csv.writer(f);writer.writerow(['realtime_ns','monotonic_ns','monotonic_raw_ns','rt_minus_mono_ns','mono_minus_raw_ns'])
                while not self.done.is_set():
                    r=time.clock_gettime_ns(time.CLOCK_REALTIME);m=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
                    row=[r,m,raw,r-m,m-raw];self.rows.append(row);writer.writerow(row);f.flush();self.done.wait(.01)
        self.thread=threading.Thread(target=loop);self.thread.start()
    def finish(self):
        self.done.set();self.thread.join(); a=self.rows
        return {'samples':len(a),'max_rt_mono_step_ns':max((abs(y[3]-x[3]) for x,y in zip(a,a[1:])),default=0),'max_mono_raw_step_ns':max((abs(y[4]-x[4]) for x,y in zip(a,a[1:])),default=0),'cumulative_rt_mono_change_ns':a[-1][3]-a[0][3] if a else None,'cumulative_mono_raw_change_ns':a[-1][4]-a[0][4] if a else None,'RAW_is_external_truth':False}
class Tasks:
    columns=['scan','tid','start_ticks','utime','stime','read_before_ns','read_after_ns','comm','role','syscall_nr','fd','state_path','probe_errno','probe_status']
    def __init__(self,pid,token,state,out,numbers):
        self.pid=pid;self.token=token;self.state=state;self.out=out;self.numbers=set(numbers.values());self.done=threading.Event();self.errors={};self.samples=0;self.rows=0;self.max_scan_ns=0;self.total_scan_ns=0;self.overflow=False;self.error=None;self.identity_changed=False
    def error_count(self,code):self.errors[str(code)]=self.errors.get(str(code),0)+1
    def probe(self,task,row):
        role='';nr='';fd='';target='';err='';status='not_write_syscall'
        try:
            first=(task/'syscall').read_text().strip(); fields=first.split()
            if first=='running':return role,nr,fd,target,err,'running'
            nr=int(fields[0]);
            if nr not in self.numbers:return role,nr,fd,target,err,status
            fd=int(fields[1],0); a=os.readlink(task/'fd'/str(fd)); second=(task/'syscall').read_text().strip(); b=os.readlink(task/'fd'/str(fd)); end=read_stat(task/'stat')
            if first!=second or a!=b or end['start_ticks']!=row['start_ticks']:return '',nr,fd,'','','unstable_probe'
            role=role_of(a,self.state)
            # Never persist paths outside the native helper state tree.
            target=a if role else '[non-state-or-unrecognized redacted]'
            return role,nr,fd,target,err,'stable_physical_fd' if role else 'unclassified_fd'
        except OSError as ex:
            self.error_count(ex.errno);return role,nr,fd,target,ex.errno,'syscall_or_fd_read_error'
        except (ValueError,IndexError):return role,nr,fd,target,'','unsupported_syscall_layout'
    def start(self):
        def loop():
            try:
                with self.out.open('w',newline='') as f:
                    writer=csv.writer(f);writer.writerow(self.columns)
                    while not self.done.is_set():
                        begin=time.monotonic_ns()
                        try:
                            if read_stat(Path('/proc')/str(self.pid)/'stat')['start_ticks']!=self.token:self.identity_changed=True;break
                            tasks=sorted((Path('/proc')/str(self.pid)/'task').iterdir(),key=lambda x:int(x.name))
                        except FileNotFoundError:break
                        if len(tasks)>128 or self.rows>=300000 or f.tell()>64*1024*1024:self.overflow=True;break
                        for task in tasks:
                            try:
                                row=read_stat(task/'stat');row['comm']=(task/'comm').read_text().rstrip('\n');role,nr,fd,path,err,status=self.probe(task,row)
                            except OSError as ex:self.error_count(ex.errno);continue
                            writer.writerow([self.samples,*[row[x] for x in ['tid','start_ticks','utime','stime','read_before_ns','read_after_ns','comm']],role,nr,fd,path,err,status]);self.rows+=1
                        f.flush();span=time.monotonic_ns()-begin;self.total_scan_ns+=span;self.max_scan_ns=max(self.max_scan_ns,span);self.samples+=1;self.done.wait(.01)
            except Exception:self.error=traceback.format_exc()
        self.thread=threading.Thread(target=loop);self.thread.start()
    def finish(self):
        self.done.set();self.thread.join();return dict(samples=self.samples,rows=self.rows,read_errors=self.errors,total_scan_wall_ns=self.total_scan_ns,max_scan_wall_ns=self.max_scan_ns,overflow=self.overflow,identity_changed=self.identity_changed,error=self.error,requested_wait_ns=10000000,actual_cadence_includes_scan_and_jitter=True)
def fields(lines,prefix):
    a=[line for line in lines if line.startswith(prefix)]
    if len(a)!=1:raise ValueError('missing or duplicate '+prefix)
    return {k:int(v) if re.fullmatch(r'-?\d+',v) else v for k,v in (x.split('=',1) for x in a[0].split()[1:] if '=' in x)}
def thread_summary(path,start,end,pid,hz):
    # O(number of observed thread lifetimes), no event vector or interpolation.
    all_threads={}
    for row in csv.DictReader(path.open()):
        for name in ['tid','start_ticks','utime','stime','read_before_ns','read_after_ns']:row[name]=int(row[name])
        key=(row['tid'],row['start_ticks'])
        if key not in all_threads and len(all_threads)>=4096:raise ValueError('thread lifetime summary capacity')
        item=all_threads.setdefault(key,{'first':row,'last':row,'roles':{},'count':0,'before_start':None,'after_start':None,'before_end':None,'after_end':None})
        item['last']=row;item['count']+=1
        if row['role']:
            proof=item['roles'].setdefault(row['role'],{'observations':0,'first':row,'last':row});proof['observations']+=1;proof['last']=row
        for name,bound in [('start',start),('end',end)]:
            if row['read_after_ns']<=bound:item['before_'+name]=row
            if row['read_before_ns']>=bound and item['after_'+name] is None:item['after_'+name]=row
    def delta(a,b):
        if not a or not b or a['read_after_ns']>b['read_before_ns']:return None
        u=b['utime']-a['utime'];s=b['stime']-a['stime']
        if u<0 or s<0:raise ValueError('nonmonotonic per-lifetime CPU counters')
        return dict(utime_ticks=u,stime_ticks=s,total_ticks=u+s,HZ=hz,CPU_seconds=(u+s)/hz,first=a,last=b)
    rows=[]
    for (tid,token),item in all_threads.items():
        roles=list(item['roles']);role='owner_leader' if tid==pid else roles[0] if len(roles)==1 else 'unknown' if not roles else 'mixed_physical_evidence'
        rows.append(dict(tid=tid,start_ticks=token,comm=item['first']['comm'],role=role,physical_role_evidence=item['roles'],observations=item['count'],total_observed=delta(item['first'],item['last']),warm_observed=delta(item['first'],item['before_start']),measure_cover=delta(item['before_start'],item['after_end']),measure_inner=delta(item['after_start'],item['before_end']),post_observed=delta(item['after_end'],item['last']),boundary_brackets={name:{'boundary_ns':bound,'before':item['before_'+name],'after':item['after_'+name],'before_gap_ns':bound-item['before_'+name]['read_after_ns'] if item['before_'+name] else None,'after_gap_ns':item['after_'+name]['read_before_ns']-bound if item['after_'+name] else None} for name,bound in [('start',start),('end',end)]}))
    return rows

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--run',action='store_true',required=True);parser.parse_args()
    plan=json.loads((CACHE/'plan.json').read_text());parent_path=Path(plan['parent_evidence']);parent=json.loads(parent_path.read_text());out=CACHE/('run-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S'));out.mkdir();e={'state':'PREFLIGHT','out':str(out),'formal_slo':False,'forced':False,'runner_sha':sha(__file__),'parent_sha':sha(parent_path),'plan_sha':sha(CACHE/'plan.json')};save=lambda:(out/'evidence.json').write_text(json.dumps(e,indent=2)+'\n')
    def stable():
        assert not os.environ.get('LD_PRELOAD') and not any(v for k,v in os.environ.items() if k.startswith(('ARENA_TEST_CLOCK','ARENA_CLOCK_')))
        assert sha(__file__)==plan['runner_sha'] and sha(parent_path)==e['parent_sha'] and sha(plan['syscall_header'])==plan['syscall_header_sha']
        assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==plan['source_commit']
        assert not subprocess.check_output(['git','status','--porcelain=v1','--untracked-files=all'],cwd=ROOT,text=True).strip()
        assert parent['source_commit']==plan['source_commit'] and parent['physical_closed'] and parent['pid_gone'] and not parent['forced'] and 'terminal' in parent['stage']
        assert sha(plan['ELF'])==plan['ELF_sha']
        for p,v in parent['source_hashes'].items():assert sha(ROOT/p)==v,p
        for p,v in parent['artifacts'].items():assert sha(p)==v,p
    child=None;clock=None;tasks=None;log=None
    try:
        stable();assert platform.machine()==plan['machine']=='x86_64';numbers={k:int(v) for k,v in re.findall(r'^#define __NR_(pwrite64|fdatasync|fsync)\s+(\d+)\s*$',Path(plan['syscall_header']).read_text(),re.M)};assert numbers==plan['syscall_numbers'];e['HZ']=os.sysconf('SC_CLK_TCK');e['FD_before']=len(list(Path('/proc/self/fd').iterdir()));e['threads_before']=len(list(Path('/proc/self/task').iterdir()));cpu0=time.process_time_ns()
        with (CACHE/'once.claim').open('x') as f:f.write(str(out)+'\n')
        state=out/'measurement';state.mkdir();log=(out/'native.log').open('w')
        def no_core():resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        # Spawn before either sampling thread: no Python preexec_fn in a multithreaded parent.
        child=subprocess.Popen([plan['ELF'],str(state)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,preexec_fn=no_core)
        e.update(native_pid=child.pid,native_pgid=os.getpgid(child.pid),native_argv=[plan['ELF'],str(state)],spawn_observed_mono_ns=time.monotonic_ns());initial=read_stat(Path('/proc')/str(child.pid)/'stat');e['native_start_ticks']=initial['start_ticks'];e['initial_process_stat']=initial;save();print(json.dumps({'pid':child.pid,'pgid':e['native_pgid'],'start_ticks':e['native_start_ticks'],'out':str(out)}),flush=True)
        clock=Clocks(out/'raw-clocks.csv');tasks=Tasks(child.pid,e['native_start_ticks'],(state/'state').resolve(),out/'thread-cpu.csv',numbers);clock.start();tasks.start()
        try:rc=child.wait(timeout=600)
        except subprocess.TimeoutExpired:
            e['forced']=True;os.killpg(child.pid,signal.SIGTERM)
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
            rc=124
        e['task_sampler']=tasks.finish();tasks=None;e['raw_clocks']=clock.finish();clock=None;log.close();e['native_rc']=rc;e['parent_observer_CPU_ns']=time.process_time_ns()-cpu0;e['pid_gone']=not Path('/proc',str(child.pid)).exists()
        try:os.killpg(child.pid,0);e['group_gone']=False
        except ProcessLookupError:e['group_gone']=True
        lines=(out/'native.log').read_text().splitlines();measurement=fields(lines,'MEASUREMENT ');result=fields(lines,'RESULT ');physical=fields(lines,'PHYSICAL_BARRIER ');archive=fields(lines,'ARCHIVE_CLOSED ');e['result']=result;e['measurement']=measurement
        assert physical['proven']==1 and all(physical[k]==0 for k in ['authority_pending','worker_a_jobs','worker_a_computing','worker_a_ops','worker_a_bytes','worker_a_rpc','worker_a_peers','worker_b_jobs','worker_b_computing','worker_b_ops','worker_b_bytes','worker_b_rpc','worker_b_peers']) and all(physical[k]==1 for k in ['authority_wal_closed','worker_a_wal_closed','worker_b_wal_closed'])
        assert archive['controller_pending']==archive['controller_bytes']==archive['store_pending']==archive['store_bytes']==0 and archive['controller_stopped']==archive['closed']==1
        assert result['closed']==1 and result['fd_before']==result['fd_after'] and result['threads_before']==result['threads_after'];e['physical_closed']=True
        due=list(csv.DictReader((state/'due-signals.csv').open()));assert len(due)==40 and [int(x['ordinal']) for x in due]==list(range(1,41));assert all(int(y['absolute_due_ns'])-int(x['absolute_due_ns'])==50000000 for x,y in zip(due,due[1:]));assert measurement['expected_due']==40000 and measurement['actual_signals']==40
        start=int(due[0]['absolute_due_ns'])-100000000;end=int(due[-1]['absolute_due_ns'])+10000000+measurement['observer_lateness_ns'];assert end>start;e['derived_window']={'start_ns':start,'end_ns':end,'definition':'[firstDue-100ms, lastDue+10ms+observer_lateness]; derived anchor, NOT exact S0/S1 snapshot capture','native_parameters_unchanged':True}
        rows=thread_summary(out/'thread-cpu.csv',start,end,child.pid,e['HZ']);(out/'thread-summary.json').write_text(json.dumps({'window':e['derived_window'],'threads':rows,'scope':'Observed per-thread CPU ticks only. Cover/inner use actual nearest two-sided read intervals, no interpolation. Short-lived/unseen threads and first/last residual are not inferred. Physical writer roles require observed stable syscall+state FD evidence; comm/create order never assigns role.'},indent=2)+'\n');e['observed_thread_lifetimes']=len(rows);e['roles']={x['role']:sum(y['role']==x['role'] for y in rows) for x in rows}
        assert e['task_sampler']['rows']>1 and e['raw_clocks']['samples']>1
        stable();e['source_parent_ELF_deps_DSO_stable']=True;e['FD_after']=len(list(Path('/proc/self/fd').iterdir()));e['threads_after']=len(list(Path('/proc/self/task').iterdir()));assert e['FD_before']==e['FD_after'] and e['threads_before']==e['threads_after'];assert rc in (0,2) and not e['forced'] and e['pid_gone'] and e['group_gone'];assert not e['task_sampler']['overflow'] and not e['task_sampler']['identity_changed'] and not e['task_sampler']['error'];e['state']='OBSERVED_DIAGNOSTIC_NOT_SLO'
    except Exception as ex:e.update(state='FAILURE_PRESERVED_NO_RETRY',error=repr(ex));(out/'error.log').write_text(traceback.format_exc())
    finally:
        if child is not None and child.poll() is None:
            e['forced']=True
            try:os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                child.wait()
            e['exception_cleanup_native_rc']=child.returncode
        if log is not None and not log.closed:log.close()
        if tasks is not None:e['task_sampler']=tasks.finish()
        if clock is not None:e['raw_clocks']=clock.finish()
        save();print(json.dumps({'state':e['state'],'out':str(out),'result':e.get('result'),'error':e.get('error')}),flush=True)
if __name__=='__main__':main()
