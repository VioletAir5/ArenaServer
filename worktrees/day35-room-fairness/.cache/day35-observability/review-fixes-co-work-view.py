from pathlib import Path
import json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-work-view'
co=root/'services/lobby/src/RoomCoordinator.cpp'
test=root/'tests/lobby/RoomCoordinatorTest.cpp'
s=co.read_text()
for before,after in [
('''    struct QualifiedNode
''','''    /** @brief Retains one ready discovery node's exact probe qualification. */
    struct QualifiedNode
'''),
('''    struct QualifiedWorkers
''','''    /** @brief Captures one coherent ready-node view for this owner pass. */
    struct QualifiedWorkers
'''),
('''        const QualifiedNode* find(std::string_view node
        ) const noexcept
''','''        /** @brief Borrows one captured ready-node row without allocating. */
        const QualifiedNode* find(std::string_view node
        ) const noexcept
'''),
('''    enum class WorkKind
''','''    /** @brief Preserves the existing per-route control-before-data priority. */
    enum class WorkKind
'''),
('''        Progress,
        Recover,
        Prune,
        Data
''','''        Progress, ///< Continue the current durable handoff.
        Recover,  ///< Recover a missing or replaced owner.
        Prune,    ///< Remove applied receipts whose retention elapsed.
        Data      ///< Execute an already canonical cutoff.
'''),
('''    struct WorkItem
''','''    /** @brief Owns a semantic scheduling choice without a route borrow. */
    struct WorkItem
'''),
('''    struct WorkView
''','''    /** @brief Bounds derived candidates by snapshot, qualification and time. */
    struct WorkView
''')]:
    assert s.count(before)==1,before
    s=s.replace(before,after,1)
old='''        return view.qualified.version == runtimeVersion() &&
               now >= view.builtAt &&'''
new='''        return workView.get() == &view &&
               view.qualified.version == runtimeVersion() &&
               now >= view.builtAt &&'''
assert s.count(old)==1
s=s.replace(old,new,1)
old='''        const auto invalidate = [&]
        {
            workView.reset();
            requestPass();
        };'''
new='''        const auto invalidate = [&]
        {
            // A nested fallback may already have published a fresher view.
            if (workView == view)
                workView.reset();
            requestPass();
        };'''
assert s.count(old)==1
s=s.replace(old,new,1)
co.write_text(s)
positive=r'''
TEST(RoomCoordinator, CachedEmptyWorkRunsWhenOnlyItsOwnerBecomesReady)
{
    Stack s;
    const auto id=s.manual();
    s.stopCoordinator();
    ReplyProxy a(s.io,s.a->port()),b(s.io,s.b->port());
    s.proxyA=a.port();
    s.proxyB=b.port();
    s.reload();
    s.readyA.store(false);
    s.readyB.store(false);
    s.openCoordinator();
    ASSERT_TRUE(s.until([&]
    {
        const auto stats=s.coordinator->stats();
        return a.probes && b.probes && !stats.healthyWorkers &&
            !stats.rpcInflight;
    }));
    const auto before=*s.authority->snapshot()->directory->find(id);
    s.elapsed+=50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until([&]
    {
        const auto view=s.authority->snapshot();
        const auto* route=view->directory->find(id);
        return std::any_of(route->inbox.begin(),route->inbox.end(),
            [](const auto& item){return item.operation.kind==RoomIngressKind::Tick;});
    }));
    s.coordinator->wake();
    s.until([]{return false;},20ms);
    const auto queued=s.authority->snapshot();
    ASSERT_EQ(queued->directory->find(id)->image,before.image);
    ASSERT_FALSE(s.coordinator->stats().healthyWorkers);
    const auto version=s.discovery->snapshot()->version();
    const auto revision=queued->revision;
    const bool sourceA=*RoomClient::nodeOf(before.owner)=="room-a";
    (sourceA?s.readyA:s.readyB).store(true);
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    {
        const auto view=s.authority->snapshot();
        const auto* route=view->directory->find(id);
        return route->image.logicalTick>before.image.logicalTick;
    }));
    const auto applied=s.authority->snapshot();
    EXPECT_GT(applied->revision,revision);
    EXPECT_EQ(applied->directory->find(id)->owner,before.owner);
    EXPECT_EQ(applied->directory->find(id)->ownerEpoch,before.ownerEpoch);
    EXPECT_EQ(s.discovery->snapshot()->version(),version);
    s.readyA.store(true);
    s.readyB.store(true);
    s.stopCoordinator();
}
'''
s=test.read_text()
assert 'CachedEmptyWorkRunsWhenOnlyItsOwnerBecomesReady' not in s
test.write_text(s+'\n'+positive)
for p in [co,test]:
    result=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
    '--assume-filename='+str(p)],input=p.read_text(),text=True,capture_output=True,check=True)
    p.write_text(result.stdout)
original=(out/'original/tests/lobby/RoomCoordinatorTest.cpp').read_text()
assert test.read_text()[test.read_text().index('TEST('):].startswith(original[original.index('TEST('):])
manifest=json.loads((out/'source-manifest.json').read_text())
manifest['files']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [co,test]}
manifest['new_tests'].append('RoomCoordinator.CachedEmptyWorkRunsWhenOnlyItsOwnerBecomesReady')
manifest['reentry_guard']='Each actual dispatch requires O(1) published view pointer identity still equal; invalidation resets only its own view then requests pass. Original capturedAuthority snapshot semantics/callback fences unchanged.'
manifest['no_native']=True
(out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({'files':manifest['files'],'newTests':manifest['new_tests'],
'old24BodiesUnchanged':True,'noNative':True},indent=2))
