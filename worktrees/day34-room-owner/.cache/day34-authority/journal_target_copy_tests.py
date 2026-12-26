from pathlib import Path
p=Path('tests/shared/persistence/AtomicJournalTest.cpp'); s=p.read_text(); marker='TEST(\n    AtomicJournalTest,\n    NamespaceProofChecksEffectiveChangesAndRejectsMalformedCandidates\n)'; assert marker in s
new='''TEST(AtomicJournalTest, NamespaceProofRejectsCopiedTargetWithUnmentionedValueChanges)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"room/a", "old"}, {"room/b", "preserved"}}));
    const auto base = owner.store->snapshot();
    const std::vector<Store::Mutation> expected{{"room/a", "new"}};
    ASSERT_TRUE(owner.commit(base->revision, expected));
    const auto acknowledged = owner.store->snapshot();
    ASSERT_TRUE(acknowledged->verifiesNamespaceTransition(*base, "room/", expected));
    auto detached = *acknowledged;
    detached.values.at("room/b") = "not-acknowledged";
    EXPECT_FALSE(detached.verifiesNamespaceTransition(*base, "room/", expected));
    EXPECT_EQ(acknowledged->values.at("room/b"), "preserved");
    EXPECT_TRUE(acknowledged->verifiesNamespaceTransition(*base, "room/", expected));
}

TEST(AtomicJournalTest, NamespaceProofRejectsCopiedCoreOnlyTargetWithOwnedAddsOrDeletes)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"room/existing", "preserved"}}));
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(owner.commit(base->revision, {{"core/revision", "new"}}));
    const auto acknowledged = owner.store->snapshot();
    ASSERT_TRUE(acknowledged->verifiesNamespaceTransition(*base, "room/", {}));
    auto added = *acknowledged;
    added.values.emplace("room/forged", "not-acknowledged");
    EXPECT_FALSE(added.verifiesNamespaceTransition(*base, "room/", {}));
    auto deleted = *acknowledged;
    deleted.values.erase("room/existing");
    EXPECT_FALSE(deleted.verifiesNamespaceTransition(*base, "room/", {}));
    EXPECT_EQ(acknowledged->values.at("room/existing"), "preserved");
    EXPECT_FALSE(acknowledged->values.contains("room/forged"));
    EXPECT_TRUE(acknowledged->verifiesNamespaceTransition(*base, "room/", {}));
}

'''; s=s.replace(marker,new+marker,1); p.write_text(s)