from pathlib import Path
p=Path('tests/room/RoomWorkerTest.cpp');s=p.read_text();idx=s.rindex('} // namespace')
s=s[:idx]+'''TEST(RoomWorker, StageOnlyRetirementPersistsFenceAndCannotReactivateSameEpoch)
{
    Harness h;
    const auto image=h.create();
    ASSERT_EQ(h.call("room.stage",h.staging(image,2,"migration-7-9-1")).status(),arena::rpc::OK);
    pb::HintRequest hint;
    hint.set_version(1);hint.set_worker_id(h.worker->stats().workerId);
    hint.set_owner_epoch(2);hint.set_directory_revision(10);hint.set_room_id(7);hint.set_incarnation(9);
    ASSERT_EQ(h.call("room.retire",hint).status(),arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages,0);
    EXPECT_EQ(h.worker->stats().activeRoutes,0);
    EXPECT_EQ(h.call("room.stage",h.staging(image,2,"migration-7-9-1")).status(),arena::rpc::CONFLICT);
    EXPECT_EQ(h.call("room.activate",h.activation(image,2,11,"migration-7-9-1")).status(),arena::rpc::CONFLICT);
    h.close(); h.start();
    EXPECT_EQ(h.call("room.stage",h.staging(image,2,"migration-7-9-1")).status(),arena::rpc::CONFLICT);
    ASSERT_EQ(h.call("room.stage",h.staging(image,4,"migration-7-9-3")).status(),arena::rpc::OK);
    EXPECT_EQ(h.call("room.activate",h.activation(image,4,12,"migration-7-9-3")).status(),arena::rpc::OK);
}
TEST(RoomWorker, OldFreezeAndRetireKeepHigherEpochStageProof)
{
    Harness h;
    const auto image=h.create();
    ASSERT_EQ(h.call("room.activate",h.activation(image,1,1)).status(),arena::rpc::OK);
    ASSERT_EQ(h.call("room.stage",h.staging(image,3,"migration-7-9-2")).status(),arena::rpc::OK);
    pb::HintRequest hint;
    hint.set_version(1);hint.set_worker_id(h.worker->stats().workerId);
    hint.set_owner_epoch(1);hint.set_directory_revision(2);hint.set_room_id(7);hint.set_incarnation(9);
    ASSERT_EQ(h.call("room.freeze",hint).status(),arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages,1);
    EXPECT_EQ(h.worker->stats().activeRoutes,0);
    EXPECT_EQ(h.call("room.activate",h.activation(image,1,3)).status(),arena::rpc::CONFLICT);
    hint.set_directory_revision(3);
    ASSERT_EQ(h.call("room.retire",hint).status(),arena::rpc::OK);
    EXPECT_EQ(h.worker->stats().stages,1);
    ASSERT_EQ(h.call("room.activate",h.activation(image,3,4,"migration-7-9-2")).status(),arena::rpc::OK);
    EXPECT_EQ(h.call("room.freeze",hint).status(),arena::rpc::CONFLICT);
    EXPECT_EQ(h.worker->stats().activeRoutes,1);
}
'''+s[idx:];p.write_text(s)