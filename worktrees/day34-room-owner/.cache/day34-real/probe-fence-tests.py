from pathlib import Path
root=Path.cwd();p=root/'tests/lobby/LobbyServiceTest.cpp';s=p.read_text().replace('bool holdAuth{false}, authReady{true}, storageReady{true};','bool holdAuth{false}, holdAuthHealth{false}, authReady{true}, storageReady{true};',1)
old='''                if (!authReady)
                    result.set_status(rpc::UNAVAILABLE);
                complete(std::move(result));'''
new='''                if (!authReady)
                    result.set_status(rpc::UNAVAILABLE);
                if (holdAuthHealth)
                    held.emplace_back(std::move(complete), std::move(result));
                else
                    complete(std::move(result));'''
assert old in s;s=s.replace(old,new,1)
proof=(root/'.cache/day34-real/lobby-probe-fence/probe.cpp').read_text();proof=proof[proof.index('TEST(LobbyServiceProbeFence'):proof.rfind('\n}\n}')]
proof=proof.replace('''    ASSERT_TRUE(store->publish(snapshot(2)));''','''    h.dependencies.holdAuthHealth = true;
    ASSERT_TRUE(h.until([&] { return !h.dependencies.held.empty(); }));
    ASSERT_TRUE(store->publish(snapshot(2)));''').replace('''    EXPECT_TRUE(h.until([&] { return h.service->stats().ready; }));''','''    h.dependencies.holdAuthHealth = false;
    h.dependencies.release();
    h.pump(20ms);
    EXPECT_FALSE(h.service->stats().ready) << "late successful old-version probe cannot authorize the new route";
    EXPECT_TRUE(h.until([&] { return h.service->stats().ready; }));''')
pos=s.rfind('} // namespace\n} // namespace service::lobby');assert pos>=0;s=s[:pos]+proof+'\n'+s[pos:];p.write_text(s)