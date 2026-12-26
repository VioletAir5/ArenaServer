from pathlib import Path
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text()
a='''         RoomRetire{key, "source", 3, 0, proof}}
    );
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
}
} // namespace'''
b='''         RoomRetire{key, "source", 3, 0, proof}}
    );
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    const auto revision = committed->revision();
    commit({RoomFreeze{key, handoff.migration}, RoomAbort{key, handoff.migration}});
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
}
} // namespace'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)