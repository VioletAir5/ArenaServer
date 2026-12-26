#include "/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyServiceTest.cpp"

namespace service::lobby {
namespace {
TEST(LobbyServiceProbeFence, ChangedDiscoveryCannotReusePreviousReadyObservation)
{
    Harness h(false);
    auto snapshot = [&](unsigned version) {
        const auto name = version == 1 ? "old" : "replacement";
        const std::string document = "{\"version\":\""+std::to_string(version)+
            "\",\"desiredReady\":true,\"drainGraceMs\":100,\"nodes\":["
            "{\"service\":\"auth\",\"nodeId\":\""+name+"\",\"host\":\"127.0.0.1\",\"port\":"+
            std::to_string(h.dependencies.auth->port())+",\"ready\":true},"
            "{\"service\":\"storage\",\"nodeId\":\""+name+"\",\"host\":\"127.0.0.1\",\"port\":"+
            std::to_string(h.dependencies.storage->port())+",\"ready\":true}]}";
        auto parsed=arena::runtime::ConfigSnapshot::parse(document);
        if (!parsed) throw std::runtime_error("invalid probe snapshot");
        return *parsed;
    };
    auto store=std::make_shared<arena::runtime::ConfigStore>(snapshot(1));
    h.config.auth.runtime=store;
    h.config.storage.runtime=store;
    h.start();
    ASSERT_TRUE(h.service->stats().ready);
    ASSERT_TRUE(store->publish(snapshot(2)));
    EXPECT_FALSE(h.service->stats().ready) << "new route identity has no successful readiness observation";
    EXPECT_TRUE(h.until([&] { return h.service->stats().ready; }));
}
}
}
