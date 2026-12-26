from pathlib import Path
root=Path.cwd()
p=root/'shared/include/persistence/AtomicJournal.h';s=p.read_text();needle='        bool verifiesNamespaceTransition(\n';idx=s.index(needle);insert='''        /** @brief Verifies the exact published whole-keyspace transition.
         * Unexpected changed puts/deletes in any namespace fail. As with
         * the namespace proof, unchanged writes are permitted and a
         * copied/recovered target cannot borrow another object's proof.
         * The sorted, unique expected set and admitted writes bound the
         * cost; this method does not allocate or scan retained values.
         */
        bool verifiesTransition(
            const Snapshot& base, std::span<const Mutation> expected
        ) const noexcept;
''';s=s[:idx]+insert+s[idx:];p.write_text(s)
p=root/'shared/src/persistence/AtomicJournal.cpp';s=p.read_text();needle='bool AtomicJournal::Snapshot::verifiesNamespaceTransition(\n';idx=s.index(needle);insert='''bool AtomicJournal::Snapshot::verifiesTransition(
    const Snapshot& base, std::span<const Mutation> expected
) const noexcept
{
    if (this == &base)
        return expected.empty();
    if (base.revision == std::numeric_limits<std::uint64_t>::max() ||
        revision != base.revision + 1 ||
        m_predecessor.lock().get() != &base ||
        m_identity.lock().get() != this)
        return false;
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        const auto& mutation = expected[i];
        if (mutation.key.empty() ||
            (i && !(expected[i - 1].key < mutation.key)))
            return false;
        const auto value = values.find(mutation.key);
        if (mutation.value ? value == values.end() ||
                                 value->second != *mutation.value
                           : value != values.end())
            return false;
    }
    for (const auto& actual : m_writes)
    {
        const auto planned = std::lower_bound(
            expected.begin(), expected.end(), actual.key,
            [](const auto& mutation, const auto& key)
            { return mutation.key < key; }
        );
        if (planned != expected.end() && planned->key == actual.key)
        {
            if (actual.value != planned->value)
                return false;
        }
        else
        {
            const auto before = base.values.find(actual.key);
            if (actual.value ? before == base.values.end() ||
                                   before->second != *actual.value
                             : before != base.values.end())
                return false;
        }
    }
    return true;
}

''';s=s[:idx]+insert+s[idx:];p.write_text(s)
p=root/'tests/shared/persistence/AtomicJournalTest.cpp';s=p.read_text();needle='TEST(\n    AtomicJournalTest,\n    NamespaceProofWaitsForRealSync';idx=s.index(needle);insert='''TEST(AtomicJournalTest, WholeProofRejectsForeignChangedNamespaces)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"authority/core", "stable"},
                                 {"room-directory/a", "old"},
                                 {"unknown/removed", "old"}}));
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(owner.commit(base->revision,
        {{"authority/core", "changed"}, {"room-directory/a", "new"},
         {"unknown/added", "new"}, {"unknown/removed", std::nullopt}}));
    const auto current = owner.store->snapshot();
    const std::vector<Store::Mutation> room{{"room-directory/a", "new"}};
    EXPECT_TRUE(current->verifiesNamespaceTransition(
        *base, "room-directory/", room));
    EXPECT_FALSE(current->verifiesTransition(*base, room));
    const std::vector<Store::Mutation> complete{
        {"authority/core", "changed"}, {"room-directory/a", "new"},
        {"unknown/added", "new"}, {"unknown/removed", std::nullopt}};
    EXPECT_TRUE(current->verifiesTransition(*base, complete));
    EXPECT_FALSE(current->verifiesTransition(*base, {}));
}

TEST(AtomicJournalTest, WholeProofRequiresActualIdentityAndPredecessor)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"key", "old"}}));
    const auto base = owner.store->snapshot();
    const std::vector<Store::Mutation> expected{{"key", "new"}};
    ASSERT_TRUE(owner.commit(base->revision, expected));
    const auto current = owner.store->snapshot();
    ASSERT_TRUE(current->verifiesTransition(*base, expected));
    Store::Snapshot copied = *current;
    EXPECT_FALSE(copied.verifiesTransition(*base, expected));
    copied.values["foreign"] = "forged";
    EXPECT_FALSE(copied.verifiesTransition(*base, expected));
    Store::Snapshot detached{base->revision, base->values};
    EXPECT_FALSE(current->verifiesTransition(detached, expected));
    detached.revision = UINT64_MAX;
    EXPECT_FALSE(current->verifiesTransition(detached, expected));
    const std::vector<Store::Mutation> duplicate{
        {"key", "new"}, {"key", "new"}};
    const std::vector<Store::Mutation> unsorted{
        {"key", "new"}, {"a", std::nullopt}};
    const std::vector<Store::Mutation> emptyKey{{"", std::nullopt}};
    EXPECT_FALSE(current->verifiesTransition(*base, duplicate));
    EXPECT_FALSE(current->verifiesTransition(*base, unsorted));
    EXPECT_FALSE(current->verifiesTransition(*base, emptyKey));
}

TEST(AtomicJournalTest, WholeProofNoopStillWaitsForPhysicalSync)
{
    Directory directory;
    Harness owner({directory.root});
    const std::vector<Store::Mutation> anchor{{"authority/core", "stable"}};
    ASSERT_TRUE(owner.commit(0, anchor));
    auto base = owner.store->snapshot();
    const std::weak_ptr<const Store::Snapshot> weak = base;
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto delivered = result->get_future();
    HeldWalSync held;
    ASSERT_TRUE(owner.store->commit(base->revision, anchor,
        [result](auto value) { result->set_value(value); }));
    ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
    EXPECT_EQ(owner.store->snapshot(), base);
    EXPECT_FALSE(base->verifiesTransition(*base, anchor));
    EXPECT_TRUE(base->verifiesTransition(*base, {}));
    EXPECT_EQ(delivered.wait_for(0ms), std::future_status::timeout);
    releaseWalSync = true;
    ASSERT_EQ(delivered.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(delivered.get());
    const auto current = owner.store->snapshot();
    EXPECT_EQ(current->revision, base->revision + 1);
    EXPECT_TRUE(current->verifiesTransition(*base, anchor));
    EXPECT_TRUE(current->verifiesTransition(*base, {}));
    EXPECT_FALSE(current->verifiesTransition(*current, anchor));
    base.reset();
    EXPECT_TRUE(until([&] { return weak.expired(); }));
}

''';s=s[:idx]+insert+s[idx:];p.write_text(s)
print('Shared whole-write proof and3actual-store tests prepared; no build/test')