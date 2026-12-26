from pathlib import Path
import ast
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
old=root/'.cache/day35-observability/owner-phase-timing'
cache=root/'.cache/day35-observability/owner-phase-timing-11d8'
s=(old/'run-profile.py').read_text()
s=s.replace('parent=root/".cache/release66-diagnostic/release66-20261106-005457"\nprior=json.loads((parent/"build-audit.json").read_text())',
'''parent=root/".cache/co-optimized-release/optimized-11d8f0d-fixed"
pmeta=json.loads((parent/"evidence.json").read_text())''',1)
s=s.replace(''' assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()=="66a26858dd4a14df23fe5bf37a4d9c17e14be28a"''',
''' assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip()==plan["sourceHead"]''',1)
old_guard=''' for group in ("libraries","dependencies","external","binaries"):
  assert all(sha(p)==v for p,v in prior[group].items()),group
 for row in prior["translation_units"]:
  assert sha(row["source"])==row["source_sha"] and sha(row["object"])==row["object_sha"] and sha(row["dependency_file"])==row["dependency_sha"],row["source"]'''
new_guard=''' for path,value in pmeta["source_hashes"].items():assert sha(root/path)==value,path
 for path,value in plan["sourceSha256"].items():assert sha(root/path)==value,path
 for path,value in pmeta["artifacts"].items():assert sha(path)==value,path
 assert built["source_archive_verified_files"]==len(pmeta["source_hashes"])
 assert built["current_privateheader_actual_d_proved"]
 assert built["header_scope_hotpath_unchanged"]'''
assert s.count(old_guard)==1
s=s.replace(old_guard,new_guard,1)
s=s.replace('profile["coordinator_marker"]==0xd350c00000000001','profile["coordinator_marker"]==0xd350c00000000002',1)
s=s.replace('''  assert s["filled"] and not s["overflow"]''',
'''  assert s["filled"] and not s["overflow"]
  assert isinstance(s["owner_thread_cpu_ns"],int) and s["owner_thread_cpu_ns"]>=0''',1)
s=s.replace('''  assert right["mono_ns"]>=left["mono_ns"]''',
'''  assert right["mono_ns"]>=left["mono_ns"]
  assert right["owner_thread_cpu_ns"]>=left["owner_thread_cpu_ns"]''',1)
anchor=''' pre,post,closed=snapshots
'''
assert s.count(anchor)==1
s=s.replace(anchor,anchor+''' owner_cpu=post["owner_thread_cpu_ns"]-pre["owner_thread_cpu_ns"]
 owner_wall=post["mono_ns"]-pre["mono_ns"]
 assert owner_cpu>0 and owner_wall>0
 e["measurement_owner_thread_cpu_ns"]=owner_cpu
 e["measurement_snapshot_wall_ns"]=owner_wall
 e["owner_total_scope"]="Cold S1-S0 main/owner THREAD_CPUTIME; excludes Worker compute-thread CPU. This is post-measure-return window, not original driver snapshot. Inclusive parent/child CPU is never additive."
 e["cold_owner_thread_cpu_snapshots"]=[s["owner_thread_cpu_ns"] for s in snapshots]
''',1)
assert 'prior[' not in s
s=s.replace(''' e["measurement_phase_deltas"]=table''',''' e["measurement_phase_deltas"]=table
 e["inclusive_phase_owner_cpu_percent"]={r["phase"]:100*r["thread_cpu_ns"]/owner_cpu for r in table if "sampled_1_in_64" not in r["phase"]}
 e["inclusive_percent_warning"]="Individual shares against owner total; children overlap parents. Do not add all phase shares. Eligible sampled CPU is reported only as sampled and not scaled."''',1)
ast.parse(s)
(cache/'run-profile.py').write_text(s)
print(str(cache/'run-profile.py'))
