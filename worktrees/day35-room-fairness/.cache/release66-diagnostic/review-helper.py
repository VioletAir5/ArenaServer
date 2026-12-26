from pathlib import Path
import hashlib,json,difflib
c=Path(__file__).resolve().parent
origin=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime/.cache/archive-component-baseline/native-stage3-manual2s.cpp').read_text()
new=(c/'native-release66-manual2s.cpp').read_text();undo=new
start=undo.index('std::size_t taskCount()');end=undo.index('struct Metrics{',start);undo=undo[:start]+undo[end:]
close=undo.index(' bool close(){');start=undo.index(' const auto au=authority?authority->stats():Authority::Stats{};',close);end=undo.index(' sample("physical_closed");',start);undo=undo[:start]+undo[end:]
undo=undo.replace('const auto before=fdCount(),threadsBefore=taskCount();Metrics result;','const auto before=fdCount();Metrics result;',1).replace('const auto after=fdCount(),threadsAfter=taskCount();std::cout<<"RESULT','const auto after=fdCount();std::cout<<"RESULT',1).replace('<<" threads_before="<<threadsBefore<<" threads_after="<<threadsAfter','',1).replace('!ran||!closed||before!=after||threadsBefore!=threadsAfter?3:','!ran||!closed||before!=after?3:',1)
assert undo==origin,'Unreviewed helper modification remains'
(c/'helper.diff').write_text(''.join(difflib.unified_diff(origin.splitlines(True),new.splitlines(True),fromfile='native-stage3-manual2s.cpp',tofile='native-release66-manual2s.cpp')))
report={'helper_sha':hashlib.sha256((c/'native-release66-manual2s.cpp').read_bytes()).hexdigest(),'runner_sha':hashlib.sha256((c/'run-release66.py').read_bytes()).hexdigest(),'reverse_patch_exactly_restores_original':True,'all_named_guards_parameters_and_due_contract_unchanged':True,'only_changes':['physical shutdown gauges/assertion (no activeRoutes zero requirement)','post-facade-reset process thread baseline alongside existingFD baseline'],'native_executed':False,'source_product_edits':False}
(c/'preflight-review.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))