from pathlib import Path
import hashlib,json,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-delta')
cache=root/'.cache/room-delta'
green=cache/'green'
co=green/'services/lobby/src/RoomCoordinator.cpp'
s=co.read_text()
old='''        if (localApply)
        {
            action->roomBudget = {1, applyBudget(before, apply)};
'''
new='''        const auto reservedBytes = localApply
                                       ? applyBudget(before, apply)
                                       : 0;
        // Retained receipts may over-reserve a valid encoded Apply.
        // Preserve the bounded full path instead of rejecting the room
        // on every retry; its journal framing limit still applies.
        if (localApply && reservedBytes <= authorityCodecMaxBytes)
        {
            action->roomBudget = {1, reservedBytes};
'''
assert s.count(old)==1
co.write_text(s.replace(old,new))
test=green/'tests/lobby/RoomCoordinatorTest.cpp'
s=test.read_text()
anchor='''TEST(
    RoomCoordinator, StableOwnerUsesOneActivationAcrossCanonicalTicks
)'''
newtest=r'''TEST(
    RoomCoordinator,
    RetainedReceiptReservationFallsBackWithoutStarvingCanonicalApply
)
{
    Stack s;
    const auto large = s.manual();
    const auto ordinary = s.manual(8, 2);
    s.stopCoordinator();
    // These opaque, applied receipts are trusted setup through the
    // public full transaction boundary, not fabricated RPC completions.
    // The canonical record fits the unchanged 4 MiB journal limit;
    // retaining its C++ receipt values exceeds the typed reservation.
    constexpr std::size_t responseBytes = 32640;
    for (unsigned group = 0; group != 2; ++group)
        s.transact(
            [large, group](auto& work, auto complete)
            {
                const auto& route = *work.base->directory->find(large);
                RoomApply apply{
                    large,
                    route.owner,
                    route.ownerEpoch,
                    route.image,
                    {},
                    std::nullopt};
                for (unsigned index = 0; index != 64; ++index)
                {
                    const auto number = group * 64 + index;
                    work.roomChanges.push_back(RoomAccept{
                        large,
                        route.ownerEpoch,
                        {"retained/" + std::to_string(number),
                         RoomIngressKind::Input,
                         0,
                         "already-applied-fixture-input"}});
                    apply.replies.push_back(
                        {route.nextSequence + index,
                         std::string(responseBytes, 'R')}
                    );
                }
                // Only the ordered cursor advances in this setup.
                // The genuine physical image and its replay stay intact.
                apply.image.cursor += 64;
                work.roomChanges.push_back(std::move(apply));
                Stack::capture(complete);
            }
        );
    const auto retained = s.authority->snapshot();
    const auto* route = retained->directory->find(large);
    ASSERT_TRUE(route);
    std::size_t retainedLowerBound = 0;
    for (const auto& [key, receipt] : route->receipts)
        retainedLowerBound += sizeof(RoomReceipt) + key.size() +
                              receipt.fingerprint.size() +
                              receipt.response.size();
    ASSERT_GT(retainedLowerBound, authorityCodecMaxBytes);
    ASSERT_EQ(route->inbox.size(), 0);
    const auto oldLargeTick = route->image.logicalTick;
    const auto oldOrdinaryTick = retained->directory->find(ordinary)
                                     ->image.logicalTick;
    s.openCoordinator();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&
                   s.coordinator->stats().healthyWorkers == 2;
        }
    ));
    const auto input = s.input(large, 1);
    s.elapsed += 50;
    s.authority->requestTick();
    s.coordinator->wake();
    ASSERT_TRUE(s.until(
        [&]
        {
            const auto current = s.authority->snapshot();
            const auto* applied = current->directory->find(large);
            return applied->receipts.at(input).applied &&
                   applied->image.logicalTick > oldLargeTick &&
                   current->directory->find(ordinary)
                           ->image.logicalTick > oldOrdinaryTick;
        }
    ));
    const auto committed = s.authority->snapshot();
    EXPECT_EQ(
        committed->roomImages.at(large)->actor.players.front().sequence,
        1
    );
    EXPECT_EQ(
        committed->directory->find(large)->ownerEpoch,
        route->ownerEpoch
    );
    EXPECT_FALSE(s.authority->stats().failed);
    s.stopCoordinator();
}

'''
assert s.count(anchor)==1
s=s.replace(anchor,newtest+anchor)
test.write_text(s)
for p in (co,test):
    relative=p.relative_to(green)
    result=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/relative)],input=p.read_bytes(),capture_output=True,check=True)
    p.write_bytes(result.stdout)
manifest=json.loads((cache/'green-manifest.json').read_text())
patch=[]
for relative,item in manifest['files'].items():
    original=root/relative
    candidate=green/relative
    assert hashlib.sha256(original.read_bytes()).hexdigest()==item['red_sha256'],relative
    item['green_sha256']=hashlib.sha256(candidate.read_bytes()).hexdigest()
    patch.extend(difflib.unified_diff(original.read_text().splitlines(keepends=True),candidate.read_text().splitlines(keepends=True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'green.patch').write_text(''.join(patch))
(cache/'green-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
review=json.loads((cache/'green-review.json').read_text())
review['expected_registered_counts']['RoomCoordinator']=21
review['new_tests'].append('public full-boundary 128 retained opaque receipts exceed typed reservation while encoded canonical record fits; real Worker/Coordinator input+tick and another room both ACK via full fallback')
review['semantic_changes'].append('Co retains original empty-batch pop/OVERLOADED fallback; ordinary Apply whose known capture reservation exceeds codec cap uses existing full mutation path, no repeated room rejection or limit increase')
review['known_limits'].append('new retained-receipt boundary fixture is prepared only; no runtime RED/GREEN or performance claim until next authorized build window')
(cache/'green-review.json').write_text(json.dumps(review,indent=2)+'\n')
print(json.dumps({'source_red_unchanged':True,'co_green':manifest['files']['services/lobby/src/RoomCoordinator.cpp']['green_sha256'],'test_green':manifest['files']['tests/lobby/RoomCoordinatorTest.cpp']['green_sha256'],'status':'cache-only; no compilation or execution','patch_bytes':(cache/'green.patch').stat().st_size},indent=2))