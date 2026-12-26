from pathlib import Path
import json,hashlib,subprocess,difflib,re
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
old=root/'.cache/day35-observability/owner-phase-timing'
out=root/'.cache/day35-observability/owner-phase-timing-11d8'
assert not (out/'plan.json').exists()
out.mkdir(exist_ok=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
assert head=='11d8f0d9cf9f3ba35e56ff1a6af9afc8072f3d28'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
parent=root/'.cache/co-optimized-release/optimized-11d8f0d-fixed'
e=json.loads((parent/'evidence.json').read_text())
oldplan=json.loads((old/'plan.json').read_text())
authority='services/lobby/src/LobbyAuthority.cpp'
assert sha(root/authority)==oldplan['sourceSha256'][authority]
oldfiles=[old/'PhaseTiming.hpp',old/'LobbyAuthority.phase.cpp',old/'native-co128-phase.cpp',old/'RoomCoordinator.phase.cpp',old/'build-variant.py',old/'run-profile.py']
oldsha={str(p):sha(p) for p in oldfiles}
for name in ['PhaseTiming.hpp','LobbyAuthority.phase.cpp','native-co128-phase.cpp']:
    (out/name).write_bytes((old/name).read_bytes())
assert sha(parent/'native-release66-co128-manual2s.cpp')==oldplan['baselineHelperSha256']
current=root/'services/lobby/src/RoomCoordinator.cpp'
base=current.read_text()
s=base
ops=[]
def replace(oldtext,newtext,label):
    global s
    assert s.count(oldtext)==1,(label,s.count(oldtext))
    s=s.replace(oldtext,newtext,1)
    ops.append((newtext,oldtext,label))
prefix='''#include "PhaseTiming.hpp"
extern "C" std::uint64_t day35_coordinator_phase_variant_marker() noexcept
{
    return 0xd350c00000000002ULL;
}
'''
s=prefix+s
def scope(phase):
    return '        ::arena::day35_phase::Scope day35Scope{\\n            ::arena::day35_phase::Phase::'+phase+'};\\n'
# Use actual newline spelling, never a string literal in the C++ source.
def scope(phase):
    return '        ::arena::day35_phase::Scope day35Scope{\n            ::arena::day35_phase::Phase::'+phase+'};\n'
replace('    void flush()\n    {\n','    void flush()\n    {\n'+scope('CoordinatorFlush'),'flush')
eligible='''    bool eligible(
        RoomIdentity id,
        Lane lane = Lane::Control,
        std::string owner = {},
        std::uint64_t epoch = 0
    )
    {
'''
entry=scope('CoordinatorEligible')+'''        ::arena::day35_phase::count(
            ::arena::day35_phase::Counter::EligibleRunningSum, running.size()
        );
        ::arena::day35_phase::maximum(
            ::arena::day35_phase::counters[static_cast<unsigned>(
                ::arena::day35_phase::Counter::EligibleRunningMax
            )], running.size()
        );
'''
replace(eligible,eligible+entry,'eligible entry')
conditions=[
('''        if (running.contains(key))
            return false;''','EligibleDuplicate'),
('''        if (running.size(lane) >= (lane == Lane::Data
                                       ? 2 * config.maxInflight
                                       : config.maxInflight))
            return false;''','EligibleCapacity'),
('''        if (found != retry.end() && Mono::now() < found->second)
            return false;''','EligibleRetry'),
('''        if (nextToken == UINT64_MAX)
            return false;''','EligibleToken')]
for oldtext,counter in conditions:
    pos=oldtext.index('            return false;')
    newtext=oldtext[:pos]+'''        {
            ::arena::day35_phase::count(
                ::arena::day35_phase::Counter::'''+counter+'''
            );
            return false;
        }'''
    replace(oldtext,newtext,counter)
replace('''        currentJob = nextToken = token;
        return true;''','''        currentJob = nextToken = token;
        ::arena::day35_phase::count(
            ::arena::day35_phase::Counter::EligibleAccepted
        );
        return true;''','eligible accepted')
schedule='''    void schedule(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
'''
replace(schedule,schedule+scope('CoordinatorSchedule'),'schedule')
replace('''    void pass() noexcept
    {
''','''    void pass() noexcept
    {
'''+scope('CoordinatorPass'),'pass')
# Deterministic reverse proof before formatting: all added probes undo exactly.
reverse=s
for newtext,oldtext,label in reversed(ops):
    assert reverse.count(newtext)==1,label
    reverse=reverse.replace(newtext,oldtext,1)
assert reverse==prefix+base
assert 'for (const auto& [token, job] : running)' not in s
for expression in ['running.contains(key)','running.size(lane)','running.insert(token, std::move(key))','retry.erase(*running.find(token))','currentJob = nextToken = token']:
    assert expression in s
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
    '--assume-filename='+str(current)],input=s,text=True,capture_output=True,check=True).stdout
(out/'RoomCoordinator.phase.cpp').write_text(formatted)
# Preserve the fully reviewed Authority/helper/metrics bytes, not reformat them.
paths=[authority,'services/lobby/src/RoomCoordinator.cpp','services/lobby/src/RoomJobIndex.h','tests/lobby/RoomCoordinatorTest.cpp']
sourceguard={p:sha(root/p) for p in paths}
assert all(e['source_hashes'][p]==sourceguard[p] for p in paths)
diff=''.join(difflib.unified_diff(base.splitlines(True),formatted.splitlines(True),
    fromfile='services/lobby/src/RoomCoordinator.cpp@11d8',tofile='CACHE/RoomCoordinator.phase.cpp',n=3))
(out/'coordinator-instrumentation.diff').write_text(diff)
all_diff=''.join(difflib.unified_diff((root/authority).read_text().splitlines(True),
    (out/'LobbyAuthority.phase.cpp').read_text().splitlines(True),
    fromfile=authority+'@11d8',tofile='CACHE/LobbyAuthority.phase.cpp',n=3))+diff
(out/'instrumentation.diff').write_text(all_diff)
# Helper exact byte copy is already approved; preserve its original-only diff.
(out/'helper-only.diff').write_bytes((old/'helper-only.diff').read_bytes())
artifact_names=['PhaseTiming.hpp','LobbyAuthority.phase.cpp','RoomCoordinator.phase.cpp','native-co128-phase.cpp',
'coordinator-instrumentation.diff','instrumentation.diff','helper-only.diff']
plan={
'state':'CACHEONLY / NOT COMPILED / NOT RUN / productsource untouched',
'sourceHead':head,'sourceSha256':sourceguard,
'baseHead':'66a26858dd4a14df23fe5bf37a4d9c17e14be28a',
'allowedBaseToCurrentPaths':e['allowed_paths'],'actualBaseToCurrentPaths':e['changed_paths'],
'currentParent':str(parent),'parentEvidenceSha256':sha(parent/'evidence.json'),
'parentSourceHashGuard':'Future builder must validate every current11d8 parent source_hashes against current files and committed source archive; no old66a-only map accepted.',
'currentParentArtifactGuard':'Read latest11d8 actualfreshCo/privateheader mapping and inherited parent closure. All reused .a/.o/.d/generated/DSO byte hashes must match before/after; old phase build/profile are READONLY references, no object/library overwrite.',
'artifacts':{n:sha(out/n) for n in artifact_names},
'reusedExactBytes':{n:{'origin':str(old/n),'SHA':sha(out/n),'exact':(old/n).read_bytes()==(out/n).read_bytes()} for n in ['PhaseTiming.hpp','LobbyAuthority.phase.cpp','native-co128-phase.cpp']},
'coInstrumentation':{'generatedFromCurrent11d8':True,'preformatReverseEditsExactlyRestoreCurrentSource':True,
'oldRunningScanRestored':False,'indexedContainsSizeInsertRetryCommitPreserved':True,
'phases':['pass fullrate','schedule fullrate','flush fullrate','eligible sampled1in64 with fullrate exactcalls'],
'counters':['duplicate','capacity','retry','tokenexhaustion','accepted','running.size sum/max'],
'residual':'Unexpected running.insert false or allocation/other exception is left as exactcalls minus classified returns, not mislabeled duplicate/capacity; no new metric enum needed.'},
'markers':{'Authority':'0xd350a11000000001','Coordinator':'0xd350c00000000002'},
'compileDelta':['Fresh normalRelease g++15 compile3cacheTUs: currentCoPhase, exactreusedAuthorityPhase, exactapproved3snapshothelper. No productCMake/build mutation.',
'Co phase copied outside originalsrc REQUIRES -I'+str(root/'services/lobby/src')+' plus cachePhaseTiming include directory; actual.d must name real11d8 RoomJobIndex.h SHA'+sourceguard['services/lobby/src/RoomJobIndex.h'],
'Use currentparent Release flags (-O3/NDEBUG/noSAN) unchanged and actual-c provenance; remove/replace both original Co/Authority archive members in private link, symbol/map proves markers and correct index header, no old scan object extracted.',
'Original55TU parent counts are historical; use actual11d8 fresh/inherited TU maps, do not assert whole tree or53otherTUs blindly.'],
'helperAndRuntimeGuards':[
'Exact original3cumulative snapshot helper: premeasure/postmeasure-return/physicalclosed, no clock/budget/load/quiet/capture/stopchanges.',
'autoTicksfalse, Co128, maxBatch128,1000normal,0hot;45swarm/all1000,40pulses/2s40000offereddenominator; same original30squiet/drain and60s physicalclose; not formal100k+1000/60s/P99.',
'Physical close first; PHASE_DUMP ok1 and validcomplete3snapshot JSON/clockFailures0/overflow0 required for using timings.',
'RawRT/MONO/RAW sampled externally with original clocks, no replacement. No perf concurrent timing window.',
'Inclusive CoPass containsSchedule/eligible/flush; Authorityroom/fullTx containsFreezeRooms/project/metadata. Never add parent andchildCPU or extrapolate sampledeligible CPU into exacttotal.',
'Use pre/post phase deltas for diagnostic measure-return window, distinct from original2sdriver canonical snapshot; warmup andclose separate; cumulative maxima are not subtractable.'],
'noNative':True,'oldArtifactsStillUnchanged':all(sha(Path(p))==digest for p,digest in oldsha.items()),
'productSourceStillUnchanged':all(sha(root/p)==digest for p,digest in sourceguard.items()),
'noBuilderCopiedOrRun':'Only variants/diffs/plan prepared. Old66a build-variant.py guard must NOT be used unmodified. Root audits this diff before a minimalcurrent11d8 builder is scheduled.'
}
assert plan['oldArtifactsStillUnchanged'] and plan['productSourceStillUnchanged']
(out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'out':str(out),'sourceHead':head,'sourceSha256':sourceguard,
'artifacts':plan['artifacts'],'noNative':True,'onlyCoDiffLines':len(diff.splitlines())},indent=2))
