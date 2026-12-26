from pathlib import Path
import hashlib,json,subprocess,time
root=Path.cwd();path=root/'.cache/day35-fairness/run-current3ace-component.py';s=path.read_text()
old="phase=sys.argv[1];root=Path.cwd();base='3ace7e994c8b23d8d22314165ac4615ddee9283e';build=root/'build';cache=root/'.cache/day35-fairness';proposal=cache/'coalesced-pass-proposal'"
new="phase=sys.argv[1];root=Path.cwd();before_base='3ace7e994c8b23d8d22314165ac4615ddee9283e';after_base='4dea44f19aec45af86e4b544280e79e7a9aff2f9';base=before_base if phase=='before' else after_base;build=root/'build';cache=root/'.cache/day35-fairness';proposal=cache/'coalesced-pass-proposal'"
assert s.count(old)==1;s=s.replace(old,new)
s=s.replace("'HEAD not pinned3ace'","'HEAD not pinned authorized phase commit'")
marker="e['native_source_hashes_before']=checks;e['git_status_before']=subprocess.check_output(['git','status','--short'],text=True)\n"
addition="""if phase=='after':
 changed=subprocess.check_output(['git','diff','--name-only',before_base,after_base],text=True).splitlines()
 assert changed==[co],changed
 committed_co=subprocess.check_output(['git','show',after_base+':'+co])
 assert hashlib.sha256(committed_co).hexdigest()==expected_co
 e['only_source_difference_between_commits']=changed
 e['paired_source_commits']={'before':before_base,'after':after_base}
"""
assert s.count(marker)==1;s=s.replace(marker,marker+addition)
s=s.replace("before_proof['base_commit']==base and before_proof['phase']=='before'","before_proof['base_commit']==before_base and before_proof['phase']=='before'")
s=s.replace("('current3ace-'+phase+'-'+time.strftime", "(('current3ace-' if phase=='before' else 'current4dea-')+phase+'-'+time.strftime")
s=s.replace("'stage':'normal pinned3ace CMake closure -j2'","'stage':'normal pinned phase CMake closure -j2'")
path.write_text(s)
# The paired source diff and actual candidate pin are inspected before starting.
head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip();assert head=='4dea44f19aec45af86e4b544280e79e7a9aff2f9'
diff=subprocess.check_output(['git','diff','--name-only','3ace7e994c8b23d8d22314165ac4615ddee9283e',head],text=True).splitlines();assert diff==['services/lobby/src/RoomCoordinator.cpp']
co=root/diff[0];assert hashlib.sha256(co.read_bytes()).hexdigest()=='e42b06efbd5afff04d37bcc2b246f1455f7acc9efad056aef67e921d553616c0'
print(json.dumps({'head':head,'only_commit_difference':diff,'phase':'AFTER only; runner does not change source'}),flush=True)
