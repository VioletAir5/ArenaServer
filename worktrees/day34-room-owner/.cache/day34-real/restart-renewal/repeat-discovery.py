from pathlib import Path
p=Path('.cache/day34-real/restart-renewal/discovery-live.py');s=p.read_text()
s=s.replace("'observation_order=['native booleans captured while paused by GDB','HTTP config snapshots','independent health RPCs']", "'observation_order=['HTTP config snapshots','native booleans captured while paused by GDB','independent health RPCs']")
# Deliberately preserve the same three business-prefix cases before repeating the exact fourth contract.
s=s.replace('m.Acceptance.publish=wrapped\nraise SystemExit(m.main())', '''m.Acceptance.publish=wrapped
original_quiesce=m.Acceptance.no_ready_route_and_reversible_quiesce
def repeat_quiesce(test):
 results=[]
 for iteration in range(10):
  test.report['diagnostic_quiesce_iteration']=iteration+1
  result=original_quiesce(test)
  results.append(dict(iteration=iteration+1,**result))
 return dict(diagnostic_repeated_contracts=results,ordinary_acceptance=False)
m.Acceptance.no_ready_route_and_reversible_quiesce=repeat_quiesce
raise SystemExit(m.main())''')
p.write_text(s)
print('cache-only repeat diagnostic prepared')