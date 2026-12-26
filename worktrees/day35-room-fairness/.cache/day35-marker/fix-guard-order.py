from pathlib import Path
import shutil
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');cache=root/'.cache/day35-marker';shutil.copytree(cache/'green',cache/'green-guards-first')
p=root/'tests/lobby/RoomCoordinatorTest.cpp';s=p.read_text()
s=s.replace('''                   !source.freezes.empty() &&
                   target.activationCount(id) == 1 &&
                   !target.stages.empty();''','''                   !source.freezes.empty() && !target.stages.empty();''',1)
block='''    const auto& activation = target.activations.front();
    EXPECT_EQ(activation.owner_epoch(), 2U);
    EXPECT_EQ(activation.transfer_id(), stage.transfer_id());
    EXPECT_EQ(
        activation.image().SerializeAsString(),
        stage.image().SerializeAsString()
    );
'''
assert s.count(block)==1;s=s.replace(block,'',1)
needle='''    s.input(id, 3);
    s.tick(id);
    const auto image =''';replacement='''    s.input(id, 3);
    s.tick(id);
    ASSERT_EQ(target.activationCount(id), 1U);
'''+block+'''    const auto image =''';assert s.count(needle)==1;s=s.replace(needle,replacement)
s=s.replace('''            return route->owner == restarted &&
                   route->ownerEpoch == 2 &&
                   s.a->stats().activeRoutes == 1;''','''            return route->owner == restarted && route->ownerEpoch == 2;''',1)
needle='''    ASSERT_EQ(a.activationCount(id), 2U);
    EXPECT_EQ(a.activations.back().worker_id(), restarted);''';replacement='''    s.tick(id);
    ASSERT_EQ(a.activationCount(id), 2U);
    EXPECT_EQ(s.a->stats().activeRoutes, 1U);
    EXPECT_EQ(a.activations.back().worker_id(), restarted);''';assert s.count(needle)==1;s=s.replace(needle,replacement)
s=s.replace('''    EXPECT_FALSE(a.activations.back().transfer_id().empty());
    s.tick(id);
    EXPECT_EQ(a.activationCount(id), 2U);''','''    EXPECT_FALSE(a.activations.back().transfer_id().empty());
    s.tick(id);
    EXPECT_EQ(a.activationCount(id), 2U);''',1)
p.write_text(s)
# Reuse unchanged explicitly rebuilt product TU, while rebuilding the changed test TU.
p=cache/'build-focused.py';s=p.read_text();needle=""" record={'source':str(root/rel),'sourceSha256':sha(root/rel),'originalCommand':entry,'argv':mapped,'output':str(out)};records.append(record)
 with (phase/(Path(rel).stem+'.compile.log')).open('w') as log:""";replacement=""" record={'source':str(root/rel),'sourceSha256':sha(root/rel),'originalCommand':entry,'argv':mapped,'output':str(out)};records.append(record)
 previousPath=phase/'build-manifest.json'
 previous=json.loads(previousPath.read_text()) if previousPath.exists() else {}
 cached=next((x for x in previous.get('compiled',[]) if x['source']==str(root/rel)),None)
 if out.exists() and cached and cached['sourceSha256']==record['sourceSha256'] and cached['objectSha256']==sha(out):
  record['objectSha256']=sha(out);record['objectCacheReused']=True;return
 record['objectCacheReused']=False
 with (phase/(Path(rel).stem+'.compile.log')).open('w') as log:""";assert s.count(needle)==1;p.write_text(s.replace(needle,replacement))
print('Corrected guard ordering to enqueue a cutoff before requiring lazy activation; all fence assertions retained')