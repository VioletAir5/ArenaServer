from pathlib import Path
p=Path('.cache/day35-fairness/audit-co-status-wal.py');s=p.read_text()
s=s.replace("seenkeys=set()\n","seenkeys=set();phase_transitions=collections.Counter();owner_name_changes=0;receipt_shrinks=0;receipt_items_removed=0\n")
old="old=records.get(key);h=current['handoff'];prior=old and old['handoff']\n"
new=old+"""  if old:
   if old['owner']!=current['owner']:owner_name_changes+=1
   if current['receipts']<old['receipts']:
    receipt_shrinks+=1;receipt_items_removed+=old['receipts']-current['receipts']
   if h and prior and h['id']==prior['id'] and h['phase']!=prior['phase']:
    phase_transitions[str(prior['phase'])+'->'+str(h['phase'])]+=1
"""
assert s.count(old)==1;s=s.replace(old,new)
s=s.replace("owner_epoch_changes=changes,logical_advances_in_retained_history", "owner_epoch_changes=changes,actual_owner_name_changes=owner_name_changes,handoff_phase_transitions=dict(phase_transitions),receipt_shrink_writes=receipt_shrinks,receipt_items_removed=receipt_items_removed,logical_advances_in_retained_history")
s=s.replace("print(json.dumps(summary,indent=2))","print(json.dumps({k:v for k,v in summary.items() if k not in ('first_events','last_events')},indent=2))")
p.write_text(s)
