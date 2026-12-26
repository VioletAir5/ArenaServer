from pathlib import Path
import json,hashlib,difflib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
cache=root/'.cache/day35-observability/owner-phase-timing-11d8'
old=root/'.cache/day35-observability/owner-phase-timing'
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
h=cache/'PhaseTiming.hpp'
before=h.read_text()
assert before==(old/'PhaseTiming.hpp').read_text()
after=before.replace('    std::uint64_t mono = 0;','    std::uint64_t mono = 0, ownerThreadCpuNs = 0;',1)
after=after.replace('''    s.filled = clockNanos(CLOCK_MONOTONIC, s.mono);''','''    s.filled = clockNanos(CLOCK_MONOTONIC, s.mono);
    const bool ownerCpuValid = clockNanos(
        CLOCK_THREAD_CPUTIME_ID, s.ownerThreadCpuNs
    );
    s.filled = s.filled && ownerCpuValid;''',1)
old_dump='''              << ",\\"mono_ns\\":" << s.mono
              << ",\\"overflow\\":" << s.overflow << ",\\"phases\\":[";'''
new_dump='''              << ",\\"mono_ns\\":" << s.mono
              << ",\\"owner_thread_cpu_ns\\":" << s.ownerThreadCpuNs
              << ",\\"overflow\\":" << s.overflow << ",\\"phases\\":[";'''
assert after.count(old_dump)==1
after=after.replace(old_dump,new_dump,1)
formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
'--assume-filename='+str(root/'tests/lobby/PhaseTiming.hpp')],input=after,text=True,capture_output=True,check=True).stdout
h.write_text(formatted)
scope=lambda s:s[s.index('class Scope\n'):s.index('struct Plain\n')]
assert scope(before)==scope(formatted)
diff=''.join(difflib.unified_diff(before.splitlines(True),formatted.splitlines(True),
fromfile='OLD_READONLY/PhaseTiming.hpp',tofile='CACHE11d8/PhaseTiming.hpp',n=3))
(cache/'header-only.diff').write_text(diff)
plan=json.loads((cache/'plan.json').read_text())
plan['artifacts']['PhaseTiming.hpp']=sha(h)
plan['artifacts']['header-only.diff']=sha(cache/'header-only.diff')
plan['reusedExactBytes']['PhaseTiming.hpp'].update(exact=False,currentSHA=sha(h),
approvedDelta='Snapshot field+3cold THREAD_CPUTIME reads/filled gate+dump field only')
plan['coldOwnerCpuDelta']={'field':'Snapshot.ownerThreadCpuNs','json':'owner_thread_cpu_ns',
'extraClockCalls':'Exactlyone CLOCK_THREAD_CPUTIME_ID per eachof3cold snapshots; nohotpathchanges.',
'ScopeByteUnchanged':True,'headerDiff':'header-only.diff',
'acceptance':'Eachfilled requires both realMONOTONIC and ownerTHREAD_CPU sampled. Profile rejects missing/nonmonotonic coldCPU; compare snapshotCPUdelta to inclusive top-levelparents without summing children.'}
plan['artifacts']['LobbyAuthority.phase.cpp']=sha(cache/'LobbyAuthority.phase.cpp')
plan['artifacts']['RoomCoordinator.phase.cpp']=sha(cache/'RoomCoordinator.phase.cpp')
plan['noNative']=True
(cache/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'headerSHA':sha(h),'planSHA':sha(cache/'plan.json'),'ScopeByteUnchanged':True,'diff':diff},indent=2))
