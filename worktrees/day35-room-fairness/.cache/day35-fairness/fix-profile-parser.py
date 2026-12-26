from pathlib import Path
p=Path('.cache/day35-fairness/parse-current69-profile.py');s=p.read_text()
s=s.replace("symbol=m[2],dso=m[3]","symbol=re.sub(r'\\[abi:[^\\]]+\\]','',m[2]),dso=m[3]")
s=s.replace("leaf[s['frames'][0]['symbol']]+=s['period']","leaf[re.sub(r'\\+0x[0-9a-f]+$','',s['frames'][0]['symbol'])]+=s['period']")
marker="(out/'offline-profile-summary.json').write_text"
addition="""phase_prefixes=[prefixes[x] for x in ('authority_transact','coordinator_pass','scheduler_refresh','scheduler_ack')]
phase=[r for r in main if any(f['symbol'].startswith(tuple(phase_prefixes)) for f in r['frames'])]
summary['main_broad_phase_cycles_coverage_percent']=100*weighted(phase)/mtotal
for label,parent in [('append','service::lobby::LobbyAuthority::State::appendRoomCutoffs('),('reconcile','service::lobby::LobbyAuthority::State::reconcileTransports('),('freeze','service::lobby::LobbyAuthority::State::freeze(')]:
 rows=[r for r in main if any(f['symbol'].startswith(prefixes['registry_checkpoint']) for f in r['frames']) and any(f['symbol'].startswith(parent) for f in r['frames'])]
 summary.setdefault('checkpoint_caller_inclusive_lower_bounds',{})[label]=dict(samples=len(rows),percent_all=100*weighted(rows)/total)
"""
assert s.count(marker)==1;s=s.replace(marker,addition+marker);p.write_text(s)
