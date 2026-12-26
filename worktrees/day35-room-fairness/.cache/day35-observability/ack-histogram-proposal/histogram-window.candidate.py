"""CACHE-ONLY conservative raw Stats delta consumer; not executed."""
KEYS=("sampleCount","over10ms","overflow","totalLagNanos","missingDue","invalidLag")
def p99_upper_bound(start,end,*,same_authority_instance,cohort_due_complete,
                    cohort_exactly_matches_histogram_delta):
    """External evidence must establish same instance and a fully drained cohort."""
    if not same_authority_instance: raise ValueError("different generation")
    if not cohort_due_complete: raise ValueError("incomplete measured due cohort")
    if not cohort_exactly_matches_histogram_delta:
        raise ValueError("ACK-window contains or omits due-cohort members")
    if start["failed"] or end["failed"]:
        raise ValueError("failed Authority invalidates the run")
    if start["saturationMask"] or end["saturationMask"]:
        raise ValueError("saturation prevents valid delta")
    if len(start["buckets"])!=116 or len(end["buckets"])!=116:
        raise ValueError("histogram schema mismatch")
    def diff(a,b):
        if not 0<=a<=b<2**64: raise ValueError("reset/regression/bad representation")
        return b-a
    d={k:diff(start[k],end[k]) for k in KEYS}
    bins=[diff(a,b) for a,b in zip(start["buckets"],end["buckets"])]
    total=diff(start["autoApplied"],end["autoApplied"])
    if sum(bins)+d["overflow"]!=d["sampleCount"]:
        raise ValueError("missing timed ACK samples")
    if d["sampleCount"]+d["missingDue"]+d["invalidLag"]!=total:
        raise ValueError("ACK/sample accounting mismatch")
    if sum(bins[100:])+d["overflow"]!=d["over10ms"]:
        raise ValueError("threshold accounting mismatch")
    if d["overflow"] or d["missingDue"] or d["invalidLag"]:
        raise ValueError("overflow or invalid/missing sample")
    n=d["sampleCount"]
    if not n: raise ValueError("zero samples")
    rank=n-n//100 # Exact ceil(0.99*N), no multiplication overflow.
    seen=0
    for i,value in enumerate(bins):
        seen+=value
        if seen>=rank:
            return {"sampleCount":n,"autoAckTotal":total,"over10ms":d["over10ms"],
                    "p99UpperBoundNanos":(i+1)*100_000 if i<100 else
                         10_000_000 << (i-100+1)}
    raise ValueError("unrepresented rank")
