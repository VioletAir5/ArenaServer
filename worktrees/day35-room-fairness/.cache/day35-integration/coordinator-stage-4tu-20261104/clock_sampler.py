from pathlib import Path
import time,sys,csv
out=Path(sys.argv[1]);stop=Path(sys.argv[2]);origin=time.monotonic_ns();next_at=origin
with out.open('w') as f:
 w=csv.writer(f);w.writerow(['mono_ns','realtime_ns','raw_ns','real_minus_mono_ns','sample_span_ns'])
 while not stop.exists():
  a=time.clock_gettime_ns(time.CLOCK_MONOTONIC);r=time.clock_gettime_ns(time.CLOCK_REALTIME);b=time.clock_gettime_ns(time.CLOCK_MONOTONIC);raw=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW);mid=(a+b)//2
  w.writerow([mid,r,raw,r-mid,b-a]);next_at+=10000000
  time.sleep(max(0,(next_at-time.monotonic_ns())/1e9))
