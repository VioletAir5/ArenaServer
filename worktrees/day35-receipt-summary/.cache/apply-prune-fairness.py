from pathlib import Path
import hashlib,json,subprocess
r=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-prune-fairness');c=r/'.cache/prune-fairness';c.mkdir(parents=True,exist_ok=True);sha=lambda b:hashlib.sha256(b).hexdigest();files=['services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomCoordinatorTest.cpp'];before={}
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r,text=True).strip()=='f8483e6eaa747c91dad36eed330ef760f8046c33'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=r,text=True).strip()
for name in files:
 p=r/name;before[name]=sha(p.read_bytes());target=c/'before'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(p.read_bytes())
p=r/files[0];s=p.read_text();old='        next->items.reserve(snapshot->roomImages.size());';new='''        if (snapshot->roomImages.size() > next->items.max_size() / 2)
            throw std::length_error("room work item bound exhausted");
        next->items.reserve(2 * snapshot->roomImages.size());''';assert s.count(old)==1;s=s.replace(old,new,1)
old='''            if (expired)
            {
                next->items.push_back({id, WorkKind::Prune, {}});
                continue;
            }
''';new='''            if (expired)
                next->items.push_back({id, WorkKind::Prune, {}});
            // Pruning and Data own independent loans. A busy or cooling
            // Control job must not hide this room's pending cutoff.
''';assert s.count(old)==1;s=s.replace(old,new,1);p.write_text(s)
p=r/files[1];s=p.read_text();old='    std::chrono::milliseconds coordinatorPoll{2ms};';new=old+'\n    /// Tests may retain Control across the production retry interval.\n    std::chrono::milliseconds coordinatorProbe{20ms};';assert s.count(old)==1;s=s.replace(old,new,1);assert s.count('        config.probe = 20ms;')==1;s=s.replace('        config.probe = 20ms;','        config.probe = coordinatorProbe;',1)
# Preserve the old mixed-expiry checks with a naturally ineligible input:
# the real Tick is now requested only after the clock rollback.
name='ReceiptMemoRechecksMixedExpiryAndRollbackBeforeData';i=s.index(name);prefix=s[:i];body=s[i:]
old='''    s.elapsed += 50;
    s.authority->requestTick();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()
                                    ->directory->find(id);
            return std::any_of(
                route->inbox.begin(),
                route->inbox.end(),
                [](const auto& item) {
                    return item.operation.kind ==
                           RoomIngressKind::Tick;
                }
            );
        }
    ));
''';assert body.count(old)==1;body=body.replace(old,'',1)
old='''    s.elapsed = elapsedAt(firstExpiry) - 1;
    s.coordinator->wake();''';new='''    s.elapsed = elapsedAt(firstExpiry) - 1;
    // No Tick was eligible during the expiry observations. Admit a
    // real cutoff only after rollback, while Control remains held.
    s.authority->requestTick();
    s.coordinator->wake();''';assert body.count(old)==1;body=body.replace(old,new,1);s=prefix+body
s+='''

TEST(RoomCoordinator, PendingTickDoesNotWaitForExpiredReceiptControl)
{
    Stack s;
    const auto id = s.manual();
    const auto expired = s.input(id, 1);
    s.tick(id);
    const auto pending = s.input(id, 2);
    s.stopCoordinator();
    const auto before = *s.authority->snapshot()->directory->find(id);
    ASSERT_TRUE(before.receipts.at(expired).applied);
    ASSERT_FALSE(before.receipts.at(pending).applied);
    const auto pendingExpiry = Authority::Clock::time_point(
        std::chrono::nanoseconds(before.receipts.at(pending).expiresAt)
    );
    s.elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                    pendingExpiry - s.origin
                ).count() + 1;
    const auto other = s.reserve(9);
    ReplyProxy a(s.io, s.a->port()), b(s.io, s.b->port());
    struct StopBeforeProxies
    {
        Stack& stack;
        ~StopBeforeProxies() { stack.stopCoordinator(); }
    } stop{s};
    s.proxyA = a.port();
    s.proxyB = b.port();
    a.holdMethod = b.holdMethod = "room.create";
    a.holdNext = b.holdNext = true;
    s.reload();
    s.coordinatorInflight = 1;
    s.coordinatorProbe = 200ms;
    s.openCoordinator();
    ASSERT_TRUE(s.until([&] { return bool(a.held) || bool(b.held); }));
    ASSERT_EQ(s.authority->snapshot()->directory->find(id)->image, before.image);
    ASSERT_FALSE(s.authority->snapshot()->directory->find(id)->receipts.at(pending).applied);
    ASSERT_LT(s.authority->snapshot()->directory->find(id)->receipts.at(pending).expiresAt,
              std::chrono::duration_cast<std::chrono::nanoseconds>(s.now().time_since_epoch()).count());
    const auto rejected = s.coordinator->stats().rejected;
    const auto started = Authority::Clock::now();
    s.authority->requestTick();
    s.coordinator->wake();
    const bool applied = s.until(
        [&]
        {
            return s.authority->snapshot()->directory->find(id)->image.logicalTick > before.image.logicalTick;
        },
        s.coordinatorProbe / 2
    );
    const auto observed = Authority::Clock::now();
    RecordProperty("data_applied_while_control_held", applied ? "1" : "0");
    RecordProperty("data_progress_nanos", std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(observed - started).count()));
    RecordProperty("control_retry_nanos", std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(s.coordinatorProbe).count()));
    EXPECT_TRUE(applied);
    EXPECT_LT(observed - started, s.coordinatorProbe);
    EXPECT_TRUE(bool(a.held) || bool(b.held));
    EXPECT_EQ(s.coordinator->stats().rejected, rejected)
        << "Data must progress before a Control transport timeout";
    EXPECT_EQ(s.authority->snapshot()->directory->find(other), nullptr);
    const auto progressed = *s.authority->snapshot()->directory->find(id);
    EXPECT_TRUE(progressed.receipts.contains(expired));
    EXPECT_TRUE(progressed.receipts.contains(pending));
    EXPECT_TRUE(progressed.receipts.at(pending).applied);
    EXPECT_EQ(progressed.owner, before.owner);
    EXPECT_EQ(progressed.ownerEpoch, before.ownerEpoch);
    a.release();
    b.release();
    ASSERT_TRUE(s.until([&] { return s.authority->snapshot()->directory->find(other) != nullptr; }));
    EXPECT_TRUE(s.until(
        [&]
        {
            const auto* route = s.authority->snapshot()->directory->find(id);
            return !route->receipts.contains(expired) && !route->receipts.contains(pending);
        }
    ));
    EXPECT_GT(s.authority->snapshot()->directory->find(id)->image.logicalTick, before.image.logicalTick);
    s.stopCoordinator();
}
''';p.write_text(s)
for name in files:subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','-i',str(r/name)],check=True)
manifest={'status':'ISOLATED_TWO_FILE_DRAFT_NOT_COMPILED_NOT_RUN','base':'f8483e6eaa747c91dad36eed330ef760f8046c33','before':before,'after':{name:sha((r/name).read_bytes()) for name in files},'change':'WorkView reserves bounded2R; expired receipt emitsPrune and continues ordinaryDataeligibility, allsameBase/sameHandoff/canonical/nativefences unchanged.','old_mixed_expiry_adjustment':'Unapplied input has noTick during mixedexpiry/rollback observations; actualTick requested afterrollback. Old receipts/revision/image/pending/owner/epoch/assertions retained; no assumption that expiredPrune should hideData.','new_case':'RoomCoordinator.PendingTickDoesNotWaitForExpiredReceiptControl','new_case_contract':'RealCreate reply physically retains soleControlloan before actualTick is requested. Expiredapplied + expiredunappliedreceipts realWAL; require DataApplycanonicalACK within100ms (<configuredprobe200ms), heldCreate stillphysical/no rejectedcounterchange/nootherroompublish. ReleaseControl then realpruneACK removes onlynowappliedexpired receipts; owner/epoch unchanged.','source_only_expected_inventory':'Existing32 +1 =33, actual CTest discovery not run.','scope_limits':'No actualrejected/coolingPrune injection; actualControloccupied case proveshidingbug without privatehooks. Managed1.28stail mechanism hypothesis not yet causallyclosed by businessrerun.'}
(c/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');(c/'task.diff').write_text(subprocess.check_output(['git','diff','--']+files,cwd=r,text=True));subprocess.run(['git','diff','--check'],cwd=r,check=True);print(json.dumps(manifest,indent=2));print(subprocess.check_output(['git','diff','--stat'],cwd=r,text=True))