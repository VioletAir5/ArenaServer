from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
s=s.replace('''        /// Only a positive probe from this discovery version qualifies.
        std::uint64_t version{0};''','''        /// Identifies the discovery view observed by the last completed probe.
        std::uint64_t version{0};''')
needle='''                    state.version = state.ready ? version : 0;'''
assert s.count(needle)==1;s=s.replace(needle,'''                    state.version = version;''')
needle='''            if (!live)
            {
                std::optional<std::string> target;
                std::uint64_t best = 0;
                for (const auto& nodeName : client.nodes())'''
replace='''            if (!live)
            {
                const auto nodes = client.nodes();
                if (node && std::find(nodes.begin(), nodes.end(), *node) !=
                                nodes.end())
                {
                    const auto observed = health.find(*node);
                    // A changed view is unknown until its bounded probe returns.
                    // Only a fresh negative or explicit removal starts recovery.
                    if (observed == health.end() ||
                        observed->second.version != runtimeVersion())
                        continue;
                }
                std::optional<std::string> target;
                std::uint64_t best = 0;
                for (const auto& nodeName : nodes)'''
assert s.count(needle)==1;s=s.replace(needle,replace);p.write_text(s)
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text()
needle='''    const auto previous = s.authority->snapshot()
                              ->directory->find(id)
                              ->image;'''
replace='''    const auto previous = s.authority->snapshot()
                              ->directory->find(id)
                              ->image;
    const auto previousOwner = *s.authority->snapshot()->directory->find(id);'''
assert s.count(needle)==1;s=s.replace(needle,replace)
needle='''    a.release();
    b.release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&'''
replace='''    const bool sourceA = *RoomClient::nodeOf(previousOwner.owner) == "room-a";
    (sourceA ? b : a).release();
    ASSERT_TRUE(s.until(
        [&] { return s.coordinator->stats().healthyWorkers == 1; }
    ));
    s.until([] { return false; }, 30ms);
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->ownerEpoch,
        previousOwner.ownerEpoch
    );
    EXPECT_EQ(
        s.authority->snapshot()->directory->find(id)->owner,
        previousOwner.owner
    );
    EXPECT_EQ(a.executions + b.executions, executions);
    (sourceA ? a : b).release();
    ASSERT_TRUE(s.until(
        [&]
        {
            return s.coordinator->stats().ready &&'''
assert s.count(needle)==1;s=s.replace(needle,replace);p.write_text(s)