TEST_F(
    RoomMigrationTest,
    AcceptCostProjectsTickAndInputAcrossWireBoundaries
)
{
    limits.maxInbox = 2;
    limits.maxReceipts = 3;
    limits.receiptRetentionNanos = 1;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    const auto empty = migration->load(*store);
    ASSERT_TRUE(empty);
    committed = *empty;
    create();
    const auto pristine = store->snapshot()->values.at(roomStorageKey(
    ));
    struct Boundary
    {
        std::uint64_t sequence, logical;
        std::int64_t expiry;
        std::size_t payload;
    };
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    const std::array boundaries{
        Boundary{1, 0, 63, 1},
        Boundary{127, 126, 63, 127},
        Boundary{128, 127, 64, 128},
        Boundary{16383, 16382, 8191, 16383},
        Boundary{16384, 16383, 8192, 16384},
        Boundary{2097151, 2097150, 1048575, 32768},
        Boundary{2097152, 2097151, 1048576, 1},
        Boundary{maximum - 1, maximum - 2, 64, 128}};
    const auto charge = [](const auto& writes, bool directoryOnly)
    {
        std::size_t bytes = directoryOnly ? 0 : 4;
        for (const auto& value : writes)
            if (!directoryOnly ||
                value.key.starts_with("room-directory/"))
                bytes += value.key.size() +
                         (value.value ? value.value->size() : 0) +
                         (directoryOnly ? 32 : 9);
        return bytes;
    };
    for (const auto& boundary : boundaries)
    {
        SCOPED_TRACE(boundary.sequence);
        SCOPED_TRACE(boundary.logical);
        SCOPED_TRACE(boundary.expiry);
        arena::lobby_state::DirectoryRoom row;
        ASSERT_TRUE(row.ParseFromString(pristine));
        row.mutable_image()->set_cursor(boundary.sequence - 1);
        row.mutable_image()->set_logical_tick(boundary.logical);
        row.set_next_sequence(boundary.sequence);
        row.set_admitted_tick(boundary.logical);
        if (boundary.sequence > 1)
        {
            auto* receipt = row.add_receipts();
            receipt->set_id("applied-history");
            receipt->set_sequence(1);
            receipt->set_fingerprint(std::string(32, 'f'));
            receipt->set_expires_at(0);
            receipt->set_applied(true);
            receipt->set_response(std::string(127, 'r'));
        }
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), row.SerializeAsString()}}
        ));
        reopen();
        const auto base = committed;
        const auto saved = room();
        const auto durable = store->snapshot();
        const auto bytes = durable->values.at(roomStorageKey());
        for (const auto kind :
             {RoomIngressKind::Tick, RoomIngressKind::Input})
        {
            SCOPED_TRACE(static_cast<unsigned>(kind));
            const auto now = boundary.expiry -
                             limits.receiptRetentionNanos;
            const RoomAccept accepted{
                key,
                saved.ownerEpoch,
                {"projected",
                 kind,
                 kind == RoomIngressKind::Tick ? boundary.logical + 1
                                               : 0,
                 std::string(boundary.payload, 'x')}};
            const auto measured = migration->acceptCost(
                *base,
                accepted,
                now
            );
            const auto reference = migration
                                       ->plan(*base, {accepted}, now);
            ASSERT_TRUE(measured);
            ASSERT_TRUE(reference);
            ASSERT_TRUE(measured->changesRoom);
            ASSERT_TRUE(measured->roomValueBytes);
            EXPECT_EQ(measured->roomKey, roomStorageKey());
            EXPECT_FALSE(measured->metadataWrite);
            const auto mutation = std::find_if(
                reference->mutations().begin(),
                reference->mutations().end(),
                [&](const auto& value)
                { return value.key == roomStorageKey(); }
            );
            ASSERT_NE(mutation, reference->mutations().end());
            ASSERT_TRUE(mutation->value);
            EXPECT_EQ(
                *measured->roomValueBytes,
                mutation->value->size()
            );
            arena::lobby_state::DirectoryRoom encoded;
            ASSERT_TRUE(encoded.ParseFromString(*mutation->value));
            EXPECT_EQ(encoded.next_sequence(), boundary.sequence + 1);
            EXPECT_EQ(
                encoded.admitted_tick(),
                boundary.logical +
                    (kind == RoomIngressKind::Tick ? 1 : 0)
            );
            ASSERT_EQ(encoded.inbox_size(), 1);
            EXPECT_EQ(encoded.inbox(0).sequence(), boundary.sequence);
            EXPECT_EQ(
                reference->planned()
                    .find(key)
                    ->receipts.at("projected")
                    .expiresAt,
                boundary.expiry
            );

            const std::vector<AtomicJournal::Mutation> seedWrites{
                {"authority/meta", std::string(73, 'm')}};
            auto fullWrites = reference->mutations();
            fullWrites.insert(
                fullWrites.end(),
                seedWrites.begin(),
                seedWrites.end()
            );
            const auto journal = charge(fullWrites, false);
            const auto directory = charge(fullWrites, true);
            service::lobby::detail::CutoffBudget exact(
                seedWrites,
                journal,
                directory
            );
            ASSERT_TRUE(exact.tryAccept(*measured));
            EXPECT_EQ(exact.journalBytes(), journal);
            EXPECT_EQ(exact.directoryBytes(), directory);
            // Each bound rejects atomically even when the other fits.
            for (const bool shortJournal : {false, true})
            {
                service::lobby::detail::CutoffBudget shortBudget(
                    seedWrites,
                    journal - (shortJournal ? 1 : 0),
                    directory - (shortJournal ? 0 : 1)
                );
                const auto oldJournal = shortBudget.journalBytes();
                const auto oldDirectory = shortBudget.directoryBytes(
                );
                EXPECT_FALSE(shortBudget.tryAccept(*measured));
                EXPECT_EQ(shortBudget.journalBytes(), oldJournal);
                EXPECT_EQ(shortBudget.directoryBytes(), oldDirectory);
            }

            // A duplicate is resolved before both sequence exhaustion
            // and expiry arithmetic; it preserves the existing
            // overlay.
            const auto appended = *reference->planned().find(key);
            const auto duplicate = migration->acceptCost(
                reference->planned(),
                accepted,
                std::numeric_limits<std::int64_t>::max()
            );
            const auto duplicateReference = migration->plan(
                reference->planned(),
                {accepted},
                std::numeric_limits<std::int64_t>::max()
            );
            ASSERT_TRUE(duplicate);
            ASSERT_TRUE(duplicateReference);
            EXPECT_FALSE(duplicate->changesRoom);
            EXPECT_FALSE(duplicate->roomValueBytes);
            EXPECT_EQ(
                *duplicateReference->planned().find(key),
                appended
            );
            ASSERT_EQ(
                duplicateReference->mutations().size(),
                reference->mutations().size()
            );
            for (std::size_t i = 0; i < reference->mutations().size();
                 ++i)
            {
                EXPECT_EQ(
                    duplicateReference->mutations()[i].key,
                    reference->mutations()[i].key
                );
                EXPECT_EQ(
                    duplicateReference->mutations()[i].value,
                    reference->mutations()[i].value
                );
            }
            ASSERT_TRUE(exact.tryAccept(*duplicate));
            EXPECT_EQ(exact.journalBytes(), journal);
            EXPECT_EQ(exact.directoryBytes(), directory);
            EXPECT_EQ(*reference->planned().find(key), appended);

            const auto sameError = [&](const RoomDirectory& seed,
                                       const RoomAccept& command,
                                       std::int64_t time,
                                       Error expected)
            {
                const auto cost = migration->acceptCost(
                    seed,
                    command,
                    time
                );
                const auto full = migration
                                      ->plan(seed, {command}, time);
                ASSERT_FALSE(cost);
                ASSERT_FALSE(full);
                EXPECT_EQ(cost.error(), expected);
                EXPECT_EQ(cost.error(), full.error());
            };
            auto conflict = accepted;
            conflict.operation.payload.front() = 'y';
            sameError(
                reference->planned(),
                conflict,
                now,
                Error::Conflict
            );
            auto stale = accepted;
            ++stale.epoch;
            sameError(*base, stale, now, Error::StaleEpoch);
            auto emptyId = accepted;
            emptyId.operation.id.clear();
            sameError(*base, emptyId, now, Error::Invalid);
            sameError(
                *base,
                accepted,
                std::numeric_limits<std::int64_t>::max(),
                Error::Exhausted
            );

            if (boundary.sequence < maximum - 1)
            {
                const RoomAccept second{
                    key,
                    saved.ownerEpoch,
                    input("second")};
                const auto fullSeed = migration->plan(
                    *base,
                    {accepted, second},
                    now
                );
                ASSERT_TRUE(fullSeed);
                const auto fullSaved = *fullSeed->planned().find(key);
                const RoomAccept third{
                    key,
                    saved.ownerEpoch,
                    input("over-capacity")};
                sameError(
                    fullSeed->planned(),
                    third,
                    now,
                    Error::Capacity
                );
                const auto
                    duplicateAtCapacity = migration->acceptCost(
                        fullSeed->planned(),
                        accepted,
                        std::numeric_limits<std::int64_t>::max()
                    );
                ASSERT_TRUE(duplicateAtCapacity);
                EXPECT_FALSE(duplicateAtCapacity->changesRoom);
                EXPECT_EQ(*fullSeed->planned().find(key), fullSaved);
            }
            else
            {
                const RoomAccept exhausted{
                    key,
                    saved.ownerEpoch,
                    input("after-maximum")};
                sameError(
                    reference->planned(),
                    exhausted,
                    now,
                    Error::Exhausted
                );
            }
            EXPECT_EQ(*base->find(key), saved);
            EXPECT_EQ(committed, base);
            EXPECT_EQ(room(), saved);
            EXPECT_EQ(store->snapshot(), durable);
            EXPECT_EQ(
                store->snapshot()->values.at(roomStorageKey()),
                bytes
            );
        }
    }
}
