from pathlib import Path
import json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-work-view'
out.mkdir(parents=True,exist_ok=True)
co=root/'services/lobby/src/RoomCoordinator.cpp'
test=root/'tests/lobby/RoomCoordinatorTest.cpp'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()=='11d8f0d9cf9f3ba35e56ff1a6af9afc8072f3d28'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
for p in [co,test]:
    q=out/'original'/p.relative_to(root);q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(p.read_bytes())
s=co.read_text()
anchor='''    struct Action
'''
structs=r'''    struct QualifiedNode
    {
        std::string node;
        std::optional<std::string> worker;
        bool unknown{false};
        bool operator==(const QualifiedNode&) const = default;
    };
    struct QualifiedWorkers
    {
        std::uint64_t version{0};
        std::vector<QualifiedNode> nodes;
        bool operator==(const QualifiedWorkers&) const = default;
        const QualifiedNode* find(std::string_view node) const noexcept
        {
            const auto found=std::find_if(nodes.begin(),nodes.end(),
                [&](const auto& value){return value.node==node;});
            return found==nodes.end()?nullptr:&*found;
        }
    };
    enum class WorkKind { Progress, Recover, Prune, Data };
    struct WorkItem
    {
        RoomIdentity room;
        WorkKind kind;
        std::string target;
    };
    struct WorkView
    {
        std::uint64_t revision{0};
        QualifiedWorkers qualified;
        Clock::time_point builtAt;
        std::optional<std::int64_t> nextReceipt;
        std::vector<WorkItem> items;
    };
'''
assert s.count(anchor)==1
s=s.replace(anchor,structs+anchor,1)
anchor='''    arena::internal_rpc::Context context() const
'''
methods=r'''    /** @brief Captures ready discovery and current probe qualification once.
     * Configuration order remains the rendezvous tie-break order.
     */
    QualifiedWorkers qualifiedWorkers() const
    {
        QualifiedWorkers result;
        const auto runtime=config.client.runtime?
            config.client.runtime->snapshot():nullptr;
        result.version=runtime?runtime->version():1;
        const auto append=[&](const std::string& node)
        {
            const auto observed=health.find(node);
            const bool unknown=observed==health.end() ||
                observed->second.version!=result.version;
            QualifiedNode item{node,std::nullopt,unknown};
            if(!unknown && observed->second.ready)
                item.worker=observed->second.worker;
            result.nodes.push_back(std::move(item));
        };
        if(runtime)
        {
            for(const auto& node:runtime->nodes())
                if(node.service=="room" && node.ready)
                    append(node.id);
        }
        else
            for(const auto& node:config.client.nodes)
                append(node.id);
        return result;
    }
    /** @brief Bounds a derived plan by real discovery and receipt time. */
    bool currentWorkView(const WorkView& view,Clock::time_point now) const
    {
        return view.qualified.version==runtimeVersion() &&
            now>=view.builtAt &&
            (!view.nextReceipt || nanos(now)<*view.nextReceipt);
    }
    /** @brief Reuses semantic work only; physical quotas/retries stay live. */
    std::shared_ptr<const WorkView> schedulingWork(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
        const auto now=config.now();
        auto qualified=qualifiedWorkers();
        if(qualified.version!=runtimeVersion())
        {
            requestPass();
            return {};
        }
        if(workView && workView->revision==snapshot->revision &&
            workView->qualified==qualified && currentWorkView(*workView,now))
            return workView;
        auto next=std::make_shared<WorkView>();
        next->revision=snapshot->revision;
        next->qualified=std::move(qualified);
        next->builtAt=now;
        next->items.reserve(snapshot->roomImages.size());
        const auto nowNanos=nanos(now);
        for(const auto& [id,image]:snapshot->roomImages)
        {
            (void)image;
            const auto* route=snapshot->directory->find(id);
            if(!route || route->lifecycle==RoomRouteLifecycle::Retired ||
                manualPending(*snapshot,id))
                continue;
            if(route->handoff && !terminal(route->handoff->phase))
            {
                next->items.push_back({id,WorkKind::Progress,{}});
                continue;
            }
            const auto node=RoomClient::nodeOf(route->owner);
            const auto* observed=node?next->qualified.find(*node):nullptr;
            if(!observed || !observed->worker)
            {
                // Ready discovery with no current probe is unknown, not dead.
                if(observed && observed->unknown)
                    continue;
                std::optional<std::string> target;
                std::uint64_t best=0;
                for(const auto& candidate:next->qualified.nodes)
                    if(candidate.worker && *candidate.worker!=route->owner)
                    {
                        const auto weight=score(id,candidate.node);
                        if(!target || weight>best)
                        {
                            target=candidate.worker;
                            best=weight;
                        }
                    }
                if(target)
                    next->items.push_back({id,WorkKind::Recover,std::move(*target)});
                continue;
            }
            if(*observed->worker!=route->owner)
            {
                next->items.push_back({id,WorkKind::Recover,*observed->worker});
                continue;
            }
            bool expired=false;
            for(const auto& [key,receipt]:route->receipts)
            {
                (void)key;
                if(!receipt.applied) continue;
                if(receipt.expiresAt<=nowNanos)
                    expired=true;
                else if(!next->nextReceipt || receipt.expiresAt<*next->nextReceipt)
                    next->nextReceipt=receipt.expiresAt;
            }
            if(expired)
            {
                next->items.push_back({id,WorkKind::Prune,{}});
                continue;
            }
            if(std::any_of(route->inbox.begin(),route->inbox.end(),
                [](const auto& input){return input.operation.kind==RoomIngressKind::Tick;}))
                next->items.push_back({id,WorkKind::Data,{}});
        }
        // Publish only a complete plan. A pass retains its own immutable view
        // across the existing synchronous post-allocation fallback.
        workView=std::move(next);
        return workView;
    }
'''
assert s.count(anchor)==1
s=s.replace(anchor,methods+anchor,1)
start=s.index('''        std::erase_if(
            installed,''',s.index('    void schedule('))
end=s.index('''    using HintKey''',start)
new=r'''        const auto controlRevision=snapshot->directory->controlRevision();
        if(!installedRevision || *installedRevision!=controlRevision)
        {
            std::erase_if(installed,[&](const auto& entry)
            {
                const auto* route=snapshot->directory->find(entry.first);
                return !route || route->lifecycle==RoomRouteLifecycle::Retired;
            });
            installedRevision=controlRevision;
        }
        const auto view=schedulingWork(snapshot);
        if(!view) return;
        const auto invalidate=[&]
        {
            workView.reset();
            requestPass();
        };
        const auto& items=view->items;
        if(!items.empty())
        {
            auto start=routeAfter?
                std::upper_bound(items.begin(),items.end(),*routeAfter,
                    [](RoomIdentity id,const WorkItem& item){return id<item.room;}):
                items.begin();
            if(start==items.end()) start=items.begin();
            auto current=start;
            do
            {
                const auto& item=*current;
                if(++current==items.end()) current=items.begin();
                if(item.kind==WorkKind::Data &&
                    running.size(Lane::Data)>=2*config.maxInflight)
                    continue;
                // An expiry or runtime change can invalidate a long pass.
                // Admission still uses this pass's coherent Authority view.
                if(!currentWorkView(*view,config.now()))
                {
                    invalidate();
                    return;
                }
                const auto* route=snapshot->directory->find(item.room);
                if(!route) continue;
                switch(item.kind)
                {
                case WorkKind::Progress:
                    if(eligible(item.room)) progress(*route);
                    break;
                case WorkKind::Recover:
                    if(eligible(item.room)) recoverOwner(*route,item.target);
                    break;
                case WorkKind::Prune:
                    if(eligible(item.room))
                        change(*route,RoomPruneReceipts{item.room});
                    break;
                case WorkKind::Data:
                    if(eligible(item.room,Lane::Data,route->owner,route->ownerEpoch))
                    {
                        routeAfter=item.room;
                        run(*route,snapshot->revision);
                    }
                    break;
                }
            } while(current!=start);
        }
        // Full Data lanes must not hide newly due Control pruning work.
        if(!currentWorkView(*view,config.now()))
            invalidate();
    }
'''
s=s[:start]+new+s[end:]
anchor='''    std::map<RoomIdentity, Installed> installed;
'''
assert s.count(anchor)==1
s=s.replace(anchor,anchor+'''    /// Pruning grants depends only on durable directory control facts.
    std::optional<std::uint64_t> installedRevision;
    /// Derived semantic work; it owns no route pointer or physical loan.
    std::shared_ptr<const WorkView> workView;
''',1)
co.write_text(s)
s=test.read_text()
s=s.replace('''    std::atomic<std::int64_t> elapsed{0};
''','''    std::atomic<std::int64_t> elapsed{0};
    std::atomic<bool> readyA{true}, readyB{true};
''',1)
needle='''        config.directory = directory / node;
'''
assert s.count(needle)==1
s=s.replace(needle,needle+'''        config.configuredReady = [this, node]
        { return node == "room-a" ? readyA.load() : readyB.load(); };
''',1)
newtests=r'''
TEST(RoomCoordinator, CachedWorkPrunesReceiptWithoutAnotherAuthorityRevision)
{
    Stack s;
    const auto id=s.manual();
    const auto key=s.input(id,1);
    s.tick(id);
    ASSERT_TRUE(s.until([&]
    {
        const auto stats=s.coordinator->stats();
        return !stats.inflight && !stats.rpcInflight && !stats.walInflight;
    }));
    const auto before=s.authority->snapshot();
    const auto receipt=before->directory->find(id)->receipts.at(key);
    ASSERT_TRUE(receipt.applied);
    const auto control=before->directory->controlRevision();
    s.coordinator->wake();
    s.until([]{return false;},10ms);
    ASSERT_EQ(s.authority->snapshot()->revision,before->revision);
    const auto expires=Authority::Clock::time_point(
        std::chrono::nanoseconds(receipt.expiresAt));
    s.elapsed=std::chrono::duration_cast<std::chrono::milliseconds>(
        expires-s.origin).count()+1;
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    {
        return !s.authority->snapshot()->directory->find(id)->receipts.contains(key);
    }));
    EXPECT_GT(s.authority->snapshot()->revision,before->revision);
    EXPECT_EQ(s.authority->snapshot()->directory->controlRevision(),control);
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->image,
        before->directory->find(id)->image);
    s.stopCoordinator();
}
TEST(RoomCoordinator, CachedWorkRefreshesAProbeWithoutAnExternalCommit)
{
    Stack s;
    const auto id=s.manual();
    ASSERT_TRUE(s.until([&]
    {
        const auto stats=s.coordinator->stats();
        return !stats.inflight && !stats.rpcInflight && !stats.walInflight;
    }));
    const auto before=*s.authority->snapshot()->directory->find(id);
    const auto configVersion=s.discovery->snapshot()->version();
    const bool sourceA=*RoomClient::nodeOf(before.owner)=="room-a";
    (sourceA?s.readyA:s.readyB).store(false);
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]
    {
        const auto view=s.authority->snapshot();
        const auto* current=view->directory->find(id);
        return current->ownerEpoch>before.ownerEpoch &&
            RoomClient::nodeOf(current->owner)!=RoomClient::nodeOf(before.owner);
    }));
    EXPECT_EQ(s.discovery->snapshot()->version(),configVersion);
    const auto recovered=*s.authority->snapshot()->directory->find(id);
    (sourceA?s.readyA:s.readyB).store(true);
    s.coordinator->wake();
    ASSERT_TRUE(s.until([&]{return s.coordinator->stats().healthyWorkers==2;}));
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->owner,recovered.owner);
    EXPECT_EQ(s.authority->snapshot()->directory->find(id)->ownerEpoch,recovered.ownerEpoch);
    s.stopCoordinator();
}
'''
s+='\n'+newtests
test.write_text(s)
for p in [co,test]:
    formatted=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
        '--assume-filename='+str(p)],input=p.read_text(),text=True,capture_output=True,check=True).stdout
    p.write_text(formatted)
# Preserve all old registered-test bodies byte-for-byte; fixture adds only
# the existing legitimate operator intent predicate.
original=(out/'original/tests/lobby/RoomCoordinatorTest.cpp').read_text()
first=original.index('TEST(RoomJobIndex, ExactTokensKeepLaneAndGenerationOwnershipIndependent)')
oldtests=original[first:]
assert test.read_text()[test.read_text().index('TEST(RoomJobIndex, ExactTokensKeepLaneAndGenerationOwnershipIndependent)'):].startswith(oldtests)
manifest={'state':'SOURCE WRITTEN / NOT BUILT OR RUN / Root review pending',
'base':'11d8f0d9cf9f3ba35e56ff1a6af9afc8072f3d28',
'files':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [co,test]},
'unchanged_privateheader_SHA':hashlib.sha256((root/'services/lobby/src/RoomJobIndex.h').read_bytes()).hexdigest(),
'old_24_registered_test_bodies_byte_identical':True,
'new_tests':['RoomCoordinator.CachedWorkPrunesReceiptWithoutAnotherAuthorityRevision',
'RoomCoordinator.CachedWorkRefreshesAProbeWithoutAnExternalCommit'],
'cache_key':'captured Authority revision + onepass ready-discovery/version + freshpositiveUUID/negative/unknown table; [builtAt,nextFutureAppliedReceiptExpiry), rollback invalidates',
'physical_boundary':'WorkView has IDs/kind/ownedRecover target; const shared perpass view guards synchronous reentry; no route borrows; original native/canonical/base/inbox/handoff callbacks unchanged',
'no_native':True}
(out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest,indent=2))
