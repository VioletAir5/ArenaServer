#!/usr/bin/env python3
"""Independent read-only adjtimex(modes=0) snapshots; never signals the target."""
import argparse,csv,ctypes,json,math,platform,time
from pathlib import Path

def positive(value):
    result=float(value)
    if not math.isfinite(result) or result<=0:
        raise argparse.ArgumentTypeError("must be finite and positive")
    return result

def identity(pid):
    try:
        root=Path("/proc",str(pid))
        status=(root/"status").read_text().splitlines()
        tgid=int(next(line.split()[1] for line in status if line.startswith("Tgid:")))
        stat=(root/"stat").read_text()
        fields=stat[stat.rindex(")")+2:].split()
        return {"pid":pid,"tgid":tgid,"starttoken":int(fields[19])}
    except (FileNotFoundError,ProcessLookupError):
        return None

class Timeval(ctypes.Structure):
    _fields_=[("tv_sec",ctypes.c_long),("tv_usec",ctypes.c_long)]
class Timex(ctypes.Structure):
    _fields_=[("modes",ctypes.c_uint),("offset",ctypes.c_long),
      ("freq",ctypes.c_long),("maxerror",ctypes.c_long),
      ("esterror",ctypes.c_long),("status",ctypes.c_int),
      ("constant",ctypes.c_long),("precision",ctypes.c_long),
      ("tolerance",ctypes.c_long),("time",Timeval),("tick",ctypes.c_long),
      ("ppsfreq",ctypes.c_long),("jitter",ctypes.c_long),("shift",ctypes.c_int),
      ("stabil",ctypes.c_long),("jitcnt",ctypes.c_long),("calcnt",ctypes.c_long),
      ("errcnt",ctypes.c_long),("stbcnt",ctypes.c_long),("tai",ctypes.c_int),
      ("padding",ctypes.c_int*11)]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--pid",type=int,required=True)
    parser.add_argument("--starttoken",type=int,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--max-seconds",type=positive,default=300)
    parser.add_argument("--interval",type=positive,default=1)
    args=parser.parse_args()
    if args.pid<=0 or args.starttoken<0:
        parser.error("positive pid and nonnegative starttoken required")
    if (platform.system(),platform.machine(),ctypes.sizeof(ctypes.c_long),ctypes.sizeof(Timex)) != ("Linux","x86_64",8,208):
        raise RuntimeError("unsupported platform/timex ABI: requires Linux x86_64 long8/timex208")
    if (Timex.freq.offset,Timex.status.offset,Timex.tick.offset,Timex.tai.offset)!=(16,40,88,160):
        raise RuntimeError("unexpected timex ABI offsets")
    libc=ctypes.CDLL(None,use_errno=True)
    query=libc.adjtimex
    query.argtypes=[ctypes.POINTER(Timex)]
    query.restype=ctypes.c_int
    started=time.monotonic()
    deadline=started+args.max_seconds
    count=errors=0
    reason="not_started"
    expected={"pid":args.pid,"tgid":args.pid,"starttoken":args.starttoken}
    # Exclusive creation preserves every earlier measurement.
    with args.out.open("x",newline="") as output:
        writer=csv.writer(output)
        writer.writerow(["event","pid","tgid","starttoken","mono_before_ns", "mono_after_ns",
          "adjtimex_return","errno","requested_modes","tick_us","freq_scaled_ppm", "freq_ppm",
          "status","offset","maxerror","esterror","tolerance_scaled_ppm","tai","reason"])
        while True:
            observed=identity(args.pid)
            if observed!=expected:
                reason="identity_gone" if observed is None else "identity_mismatch"
                break
            if time.monotonic()>=deadline:
                reason="max_duration"
                break
            snapshot=Timex()  # Zero-initialized each time; modes stays exactly zero.
            ctypes.set_errno(0)
            before=time.monotonic_ns()
            result=query(ctypes.byref(snapshot))
            after=time.monotonic_ns()
            error=ctypes.get_errno() if result<0 else 0
            count+=1
            errors+=int(result<0)
            writer.writerow(["snapshot",args.pid,args.pid,args.starttoken,before,after,
              result,error,0,snapshot.tick,snapshot.freq,snapshot.freq/65536.0,
              snapshot.status,snapshot.offset,snapshot.maxerror,snapshot.esterror,
              snapshot.tolerance,snapshot.tai,""])
            output.flush()
            remaining=deadline-time.monotonic()
            if remaining>0:
                time.sleep(min(args.interval,remaining))
        end=time.monotonic_ns()
        writer.writerow(["terminal",args.pid,"",args.starttoken,end,end,
          "","",0,"","","","","","","","","",reason])
        output.flush()
    print(json.dumps({"status":"SIDECAR_TERMINAL","reason":reason,"snapshots":count,
      "query_errors":errors,"pid":args.pid,"starttoken":args.starttoken,"out":str(args.out),
      "read_only_modes":0,"max_seconds":args.max_seconds,"interval":args.interval}),flush=True)
    return 1 if errors or reason=="identity_mismatch" else 0

if __name__=="__main__":
    raise SystemExit(main())
