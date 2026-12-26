#!/usr/bin/env python3
"""Private storage clue only: no production journal/config changes or SLO inference."""
from pathlib import Path
import argparse,ctypes,datetime,errno,hashlib,json,os,signal,subprocess,sys,time,traceback
ROOT=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');CACHE=Path(__file__).resolve().parent
WAL=ROOT/'.cache/day35-ingress-qos-formal-v15/supervised-formal-v15-20261107-053307/state/state/lobby/authority.wal'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,v):Path(p).write_text(json.dumps(v,indent=2)+'\n')
def resource():return {'fd':len(list(Path('/proc/self/fd').iterdir())),'threads':len(list(Path('/proc/self/task').iterdir()))}
def identity(pid):
    try:z=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split();return {'pid':pid,'starttoken':int(z[19]),'pgid':int(z[2])}
    except (OSError,ValueError,IndexError):return None
def clocks():return {'MONO':time.monotonic_ns(),'RAW':time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW),'THREAD_CPU':time.thread_time_ns()}
def measured(fn):
    a=clocks();err=None;value=None
    try:value=fn()
    except OSError as error:err={'errno':error.errno,'type':type(error).__name__}
    b=clocks();return {'before_ns':a,'after_ns':b,'delta_ns':{k:b[k]-a[k] for k in a},'errno':0 if err is None else err['errno'],'error':err,'return_value':value}
def mount(path):
    candidates=[]
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        a,b=line.split(' - ',1);fields=a.split();point=Path(fields[4].replace('\\040',' '));after=b.split()
        if path==point or path.is_relative_to(point):candidates.append({'mountpoint':str(point),'filesystem':after[0],'source':after[1]})
    return max(candidates,key=lambda x:len(x['mountpoint']))
def prepare():
    assert WAL.is_file();stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'-'+str(os.getpid());out=CACHE/('run-'+stamp)
    v={'status':'PREPARED_NOT_RUN','script_sha256':sha(__file__),'python':str(Path(sys.executable).resolve()),'python_sha256':sha(Path(sys.executable).resolve()),'libc':'/usr/lib/x86_64-linux-gnu/libc.so.6','libc_sha256':sha('/usr/lib/x86_64-linux-gnu/libc.so.6'),'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'out':str(out),'modes':['append','keep_size_append','fixed_eof_pwrite'],'sizes':[4096,65536],'iterations':64,'expected_sample_syncs':384,'payload':'fixedseed0x350037 nonzero repeating byte pattern plus16byte magic/size/iteration tag; identical iteration payload across modes; no external entropy','guard_seconds':60,'cleanup_grace_seconds':5,'wal_reference_path':str(WAL.resolve()),'wal_reference_device':WAL.stat().st_dev,'output_device':CACHE.stat().st_dev,'wal_mount':mount(WAL.resolve()),'output_mount':mount(CACHE.resolve()),'file_policy':'Six new private0600 O_EXCL files, never existing files; setup fdatasync excluded, then64write+sync pairs per mode/size; unlink only matching created inode/device in finally.','limits':'Synthetic fixed payload/ordinary Python timings only. FixedEOF layout is a future-format idealization, not current WAL. Independent clock domains; no constant-rate/CPU-MONO share, durability lower bound, causal/SLO claim or OS/cache/mount changes.'}
    assert v['wal_reference_device']==v['output_device'] and v['output_mount']['filesystem']=='ext4';p=CACHE/('plan-'+stamp+'.json');save(p,v);print(json.dumps({'plan':str(p),'plan_sha256':sha(p),'script_sha256':sha(__file__),'out':str(out),'sample_syncs':384},indent=2))
def worker(plan):
    out=Path(plan['out']);e={'status':'RUNNING','identity':identity(os.getpid()),'resource_before':resource(),'samples':[],'setups':[],'cleanup':[]};owned=[];fd=None;start=time.monotonic();deadline=start+plan['guard_seconds']
    def timed_out(*_):raise TimeoutError('Private diagnostic guard expired')
    signal.signal(signal.SIGALRM,timed_out);signal.signal(signal.SIGTERM,timed_out);signal.alarm(plan['guard_seconds'])
    libc=ctypes.CDLL(None,use_errno=True);libc.fallocate.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_longlong,ctypes.c_longlong];libc.fallocate.restype=ctypes.c_int
    try:
        for mode in plan['modes']:
            for size in plan['sizes']:
                path=out/(mode+'-'+str(size)+'.private');fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_EXCL|(0 if mode=='fixed_eof_pwrite' else os.O_APPEND),0o600);st=os.fstat(fd);owned.append((path,st.st_dev,st.st_ino));body=bytes(((i*37+(0x350037&255))%255)+1 for i in range(size));total=size*plan['iterations']
                if mode=='keep_size_append':
                    if libc.fallocate(fd,1,0,total)!=0:raise OSError(ctypes.get_errno(),'fallocate KEEP_SIZE failed')
                elif mode=='fixed_eof_pwrite':os.posix_fallocate(fd,0,total)
                setup_sync=measured(lambda:os.fdatasync(fd));initial=os.fstat(fd)
                e['setups'].append({'mode':mode,'bytes':size,'reserved_bytes':total,'initial_eof':initial.st_size,'initial_blocks512':initial.st_blocks,'setup_sync_excluded':setup_sync})
                assert not setup_sync['errno'] and initial.st_size==(total if mode=='fixed_eof_pwrite' else 0) and initial.st_mode&0o777==0o600
                for index in range(plan['iterations']):
                    if time.monotonic()>=deadline:raise TimeoutError('Private diagnostic guard expired')
                    payload=b'ARNASTOR'+size.to_bytes(4,'little')+index.to_bytes(4,'little')+body[16:]
                    def write_all():
                        done=0;calls=0
                        while done<size:
                            n=os.pwrite(fd,payload[done:],index*size+done) if mode=='fixed_eof_pwrite' else os.write(fd,payload[done:]);calls+=1
                            if not n:raise OSError(errno.EIO,'zero write')
                            done+=n
                        return {'bytes':done,'python_write_calls':calls}
                    wr=measured(write_all);sync=None if wr['errno'] else measured(lambda:os.fdatasync(fd));e['samples'].append({'mode':mode,'bytes':size,'index':index,'write':wr,'sync':sync})
                    if wr['errno'] or sync['errno']:raise OSError(wr['errno'] or sync['errno'],'Private diagnostic I/O failure')
                final=os.fstat(fd);assert final.st_size==total;e['setups'][-1].update(final_eof=final.st_size,final_blocks512=final.st_blocks);os.close(fd);fd=None
        e['status']='COMPLETE_STORAGE_CLUE_NOT_SLO'
    except BaseException as error:e['status']='FAILED_PRESERVED';e['failure_errno']=getattr(error,'errno',None);e['traceback']=traceback.format_exc()
    finally:
        signal.alarm(0)
        if fd is not None:os.close(fd)
        for path,dev,ino in owned:
            current=path.lstat();assert (current.st_dev,current.st_ino)==(dev,ino);path.unlink();e['cleanup'].append({'file':str(path),'device':dev,'inode':ino,'removed':not path.exists()})
        e['resource_after']=resource();e['elapsed_MONO_seconds']=time.monotonic()-start;e['sample_syncs']=sum(x['sync'] is not None for x in e['samples']);save(out/'samples.json',e)
    return 0 if e['status']=='COMPLETE_STORAGE_CLUE_NOT_SLO' and e['sample_syncs']==384 and e['resource_before']==e['resource_after'] else 1
def execute(path):
    p=json.loads(path.read_text());assert sha(__file__)==p['script_sha256'] and sha(p['python'])==p['python_sha256'] and sha(p['libc'])==p['libc_sha256'] and WAL.stat().st_dev==p['wal_reference_device']==CACHE.stat().st_dev;out=Path(p['out']);out.mkdir();e={'plan':str(path),'plan_sha256':sha(path),'resource_before':resource(),'signals':[]}
    with (out/'worker.stdout.log').open('w') as log:
        child=subprocess.Popen([p['python'],str(Path(__file__).resolve()),'--worker','--plan',str(path)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True);e['worker_identity']=identity(child.pid);save(out/'invocation.json',e);print(json.dumps({'worker_identity':e['worker_identity'],'out':str(out)}),flush=True)
        try:e['exit_code']=child.wait(timeout=p['guard_seconds'])
        except subprocess.TimeoutExpired:
            now=identity(child.pid);e['guard_timeout']=True
            if now and now==e['worker_identity'] and os.getpgid(child.pid)==child.pid:os.killpg(child.pid,signal.SIGTERM);e['signals'].append(int(signal.SIGTERM))
            try:e['exit_code']=child.wait(timeout=p['cleanup_grace_seconds'])
            except subprocess.TimeoutExpired:e['exit_code']=None
    e['worker_gone']=identity(child.pid) is None;e['resource_after']=resource();e['script_stable']=sha(__file__)==p['script_sha256'];save(out/'invocation.json',e);print(json.dumps(e,indent=2));return 0 if e['exit_code']==0 and e['worker_gone'] and e['resource_before']==e['resource_after'] and e['script_stable'] else 1
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--execute',action='store_true');ap.add_argument('--worker',action='store_true');ap.add_argument('--plan',type=Path);a=ap.parse_args();assert sum([a.prepare,a.execute,a.worker])==1
    if a.prepare:prepare()
    elif a.worker:raise SystemExit(worker(json.loads(a.plan.read_text())))
    else:raise SystemExit(execute(a.plan.resolve()))
