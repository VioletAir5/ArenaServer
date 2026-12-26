"""CACHE-ONLY arithmetic reference model, not the native hot-path collector.

Python integer/dict operations do allocate; this model is for interval/membership
tests only. The actual C++ benchmark would preallocate uint64 bitmap words,
immutable rows, and 116 bins before arm; no Python callback is proposed.
No code in this file has been executed as validation.
"""
PERIOD_NS=50_000_000
FINITE_MAX_NS=655_360_000_000

def before(first_due, time, period=PERIOD_NS):
    """Number of positive ordinals whose due is STRICTLY before time."""
    if period<=0: raise ValueError("invalid period")
    if time<=first_due: return 0
    delta=time-first_due
    return delta//period + (delta%period != 0)

def bounds(first_due, start, end, period=PERIOD_NS):
    """Inclusive target ordinal range for due in [start,end)."""
    if end<=start: raise ValueError("empty/reversed interval")
    return before(first_due,start,period)+1, before(first_due,end,period)

class CohortModel:
    def __init__(self, expected_rows, start, end):
        self.start,self.end=start,end
        self.rows={}
        self.total=0
        for room,first_due in expected_rows:
            if room in self.rows or first_due>start:
                raise ValueError("duplicate room or no established warm origin")
            low,high=bounds(first_due,start,end)
            count=max(0,high-low+1)
            self.rows[room]=(first_due,low,high,self.total)
            self.total+=count
        self.bits=bytearray((self.total+7)//8)
        self.seen=0
        self.bins=[0]*116
        self.over10ms=0
        self.overflow=0
        self.errors=set()

    def record(self, room, first_due, ordinal, due, acknowledged):
        row=self.rows.get(room)
        if row is None:
            self.errors.add("unknown-room");return
        first,low,high,offset=row
        if first_due!=first:
            self.errors.add("generation");return
        if ordinal<1 or due!=first+(ordinal-1)*PERIOD_NS:
            self.errors.add("due-formula");return
        if not self.start<=due<self.end:
            return
        if not low<=ordinal<=high:
            self.errors.add("ordinal-bounds");return
        if acknowledged<due:
            self.errors.add("invalid-lag");return
        index=offset+ordinal-low
        mask=1<<(index%8)
        if self.bits[index//8]&mask:
            self.errors.add("duplicate");return
        self.bits[index//8]|=mask
        self.seen+=1
        lag=acknowledged-due
        if lag>10_000_000:self.over10ms+=1
        if lag>FINITE_MAX_NS:
            self.overflow+=1
            self.errors.add("overflow")
        else:
            bin_index=(0 if lag==0 else (lag-1)//100_000) if lag<=10_000_000 else (
                100+((lag-1)//10_000_000).bit_length()-1)
            self.bins[bin_index]+=1

    def final_valid(self):
        return self.total>0 and self.seen==self.total and not self.errors
