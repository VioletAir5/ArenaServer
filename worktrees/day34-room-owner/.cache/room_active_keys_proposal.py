from pathlib import Path
import difflib,hashlib,json
name='services/lobby/src/RoomCoordinator.cpp';p=Path(name);original=p.read_text();proposed=original
a=proposed.index('    void schedule(');b=proposed.index('    using HintKey',a);part=proposed[a:b]
cleanup='''        std::erase_if(
            installed,
            [&](const auto& entry)
            {
                const auto* route = snapshot->directory->find(
                    entry.first
                );
                return !route || route->lifecycle ==
                                     RoomRouteLifecycle::Retired;
            }
        );'''
assert part.count(cleanup)==1;part=part.replace(cleanup,'')
old='''        const auto ids = snapshot->directory->ids();
        auto start = routeAfter ? std::upper_bound(
                                      ids.begin(),
                                      ids.end(),
                                      *routeAfter
                                  )
                                : ids.begin();'''
new=cleanup+'''
        // The coherent authority view indexes Active and Closing routes only.
        // Values still come from this pass's directory and live worker probes.
        const auto& ids = snapshot->roomImages;
        auto start = routeAfter ? ids.upper_bound(*routeAfter) : ids.begin();'''
assert old in part;part=part.replace(old,new);assert '            const auto id = *current;' in part;part=part.replace('            const auto id = *current;','            const auto id = current->first;')
proposed=proposed[:a]+part+proposed[b:]
out=Path('.cache/room-active-keys-proposal');out.mkdir(exist_ok=True)
patch=''.join(difflib.unified_diff(original.splitlines(True),proposed.splitlines(True),fromfile='a/'+name,tofile='b/'+name))
(out/'proposal.patch').write_text(patch)
plan={'status':'proposal-only; source frozen while formal gate runs','source_sha256':hashlib.sha256(original.encode()).hexdigest(),'scope':name,'original_complexity':'per pass allocate all retained IDs then O(R log R) route lookups','proposed_complexity':'same-snapshot roomImages map keys; O(A log R) with no retained-ID allocation; A includes Closing','invariant_source':'LobbyAuthority::projectImages and validMetadata enforce presence iff lifecycle != Retired','ownership':'all iteration and installed cleanup stay on State strand; retain same immutable authority snapshot through pass; no new cache/locks/threads','fresh_per_pass':['directory route','manualPending metadata','retry clock','receipt expiry','inbox and image','health/config-qualified worker instance'],'regressions':['empty roomImages still purges installed entries before return','pinned manual create resumes after core-only join without controlRevision change','new inbox/tick progresses without controlRevision change','Closing route drains accepted input before Retired','new incarnation on same public room ID appears while old retired lifetime remains fenced','round-robin after removed route preserves relative active-room order','existing held old reply/epoch test unchanged','450 retired idle diagnostic reports CPU without hard flaky threshold','full original 1000-room/phase/full ordinary gates unchanged'], 'limitations':'no performance measurement or root-cause proof; all source, tests, builds and gate budgets unchanged'}
(out/'plan.json').write_text(json.dumps(plan,indent=2));print('cache-only',out,'proposed changes',len(patch.splitlines()),'source unchanged',p.read_text()==original)