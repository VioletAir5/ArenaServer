from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/tests/lobby/LobbyServiceTest.cpp')
s=p.read_text().replace('#include "room/RoomWorker.h"','#include "room/RoomWorker.h"\n#include "room/RoomWire.h"')
s=s.replace('''bool releaseLobbySync{true};''','''bool releaseLobbySync{true};
std::string lobbySyncMarker;''',1)
s=s.replace('''        holdLobbySync.exchange(false))
    {
        std::unique_lock lock(lobbySyncMutex);
        lobbySyncHeld = true;''','''        holdLobbySync.load())
    {
        std::unique_lock lock(lobbySyncMutex);
        if (!lobbySyncMarker.empty())
        {
            std::ifstream journal(link, std::ios::binary);
            const std::string bytes{std::istreambuf_iterator<char>(journal), {}};
            if (bytes.find(lobbySyncMarker) == std::string::npos)
                return __real_fdatasync(descriptor);
        }
        holdLobbySync = false;
        lobbySyncHeld = true;''',1)
s=s.replace('''        config.authority.journal.directory = directory / "lobby";''','''        config.authority.journal.directory = directory / "lobby";
        std::filesystem::create_directories(config.authority.journal.directory);''',1)
# Explicit namespace lookup avoids the Harness::service field in the injected declarations.
s=s.replace('std::array<std::unique_ptr<service::room::RoomWorker>', 'std::array<std::unique_ptr<::service::room::RoomWorker>')
s=s.replace('            service::room::RoomWorker::Config worker;', '            ::service::room::RoomWorker::Config worker;')
s=s.replace('std::make_unique<service::room::RoomWorker>', 'std::make_unique<::service::room::RoomWorker>')
anchor='''TEST(
    LobbyServiceTest,
    PasswordReceiptSurvivesRestartAndCannotStealANewerPasswordSession
)'''
assert anchor in s
new='''TEST(LobbyServiceTest, CancelledRoomWaiterDoesNotDiscardItsPhysicallyAdmittedCommand)
{
    Harness h;
    const auto alice = h.login("alice", 1, "cancel-room-command-01");
    h.joinRoom(1, alice, 71);
    auto snapshotRequest = h.request(1, &alice);
    snapshotRequest.mutable_message()->mutable_room_snapshot_request();
    const auto snapshot = h.execute(snapshotRequest);
    ASSERT_TRUE(snapshot);
    ASSERT_TRUE(snapshot->message().has_room_snapshot_response());
    const auto first = snapshot->message().room_snapshot_response().state();
    ASSERT_EQ(first.players_size(), 1);
    service::room::RuntimeCommand command;
    command.kind = service::room::RuntimeCommandKind::Input;
    command.caller = service::room::RuntimeAuthorization{
        {arena::domain::PlayerId{42}, arena::domain::SessionId{alice.session().session_id()},
            first.players(0).member_epoch()}, alice.session().epoch(), 1, true};
    command.incarnation = first.incarnation();
    command.sequence = 1; command.dx = 1; command.dy = -1;
    const auto marker = service::room::wire::encodeCommand(command);
    ASSERT_TRUE(marker);
    auto input = h.request(1, &alice);
    auto* control = input.mutable_message()->mutable_room_input_request();
    control->set_actor_incarnation(first.incarnation());
    control->set_membership_epoch(first.players(0).member_epoch());
    control->set_seq(1); control->set_dx(1); control->set_dy(-1);
    const auto revision = h.service->stats().committedRevision;
    {
        std::lock_guard lock(lobbySyncMutex);
        lobbySyncMarker = *marker;
        lobbySyncHeld = false; releaseLobbySync = false; holdLobbySync = true;
    }
    unsigned callbacks = 0;
    std::optional<Execute> result;
    auto accepted = h.service->execute(input, Harness::context(), [&](auto value)
    { ++callbacks; result.emplace(std::move(value)); });
    ASSERT_TRUE(accepted);
    // The hook matches this command's complete canonical payload in a newly
    // written frame; an unrelated background tick cannot satisfy the hold.
    ASSERT_TRUE(h.until([] { return lobbySyncHeld.load(); }));
    EXPECT_FALSE(result);
    EXPECT_GE(h.service->stats().committedRevision, revision);
    (*accepted)();
    ASSERT_TRUE(h.until([&] { return result.has_value(); }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), rpc::CANCELLED);
    unblockLobbySync();
    auto recovered = h.execute(snapshotRequest);
    ASSERT_TRUE(recovered);
    ASSERT_TRUE(recovered->message().has_room_snapshot_response());
    const auto& current = recovered->message().room_snapshot_response().state();
    ASSERT_EQ(current.players_size(), 1);
    EXPECT_EQ(current.players(0).last_seq(), 1u);
    EXPECT_EQ(current.players(0).last_dx(), 1);
    EXPECT_EQ(current.players(0).last_dy(), -1);
    const auto duplicate = h.execute(input);
    ASSERT_TRUE(duplicate);
    ASSERT_TRUE(duplicate->message().has_room_input_response());
    EXPECT_EQ(duplicate->message().room_input_response().result(), wire::ROOM_INPUT_DUPLICATE);
    EXPECT_EQ(callbacks, 1u);
}

TEST(LobbyServiceTest, LobbyRestartRetainsTheActualWorkerOwnerAndItsInputSequence)
{
    Harness h;
    const std::array identities{h.workers[0]->stats().workerId, h.workers[1]->stats().workerId};
    const auto alice = h.login("alice", 1, "worker-owner-restart-01");
    h.joinRoom(1, alice, 72);
    auto query = h.request(1, &alice);
    query.mutable_message()->mutable_room_snapshot_request();
    auto before = h.execute(query);
    ASSERT_TRUE(before); ASSERT_TRUE(before->message().has_room_snapshot_response());
    const auto initial = before->message().room_snapshot_response().state();
    ASSERT_EQ(initial.players_size(), 1);
    auto input = h.request(1, &alice);
    auto* control = input.mutable_message()->mutable_room_input_request();
    control->set_actor_incarnation(initial.incarnation());
    control->set_membership_epoch(initial.players(0).member_epoch());
    control->set_seq(1); control->set_dx(1);
    const auto applied = h.execute(input);
    ASSERT_TRUE(applied); ASSERT_TRUE(applied->message().has_room_input_response());
    h.restart();
    EXPECT_EQ(h.workers[0]->stats().workerId, identities[0]);
    EXPECT_EQ(h.workers[1]->stats().workerId, identities[1]);
    const auto after = h.execute(query);
    ASSERT_TRUE(after); ASSERT_TRUE(after->message().has_room_snapshot_response());
    const auto& state = after->message().room_snapshot_response().state();
    EXPECT_EQ(state.incarnation(), initial.incarnation());
    ASSERT_EQ(state.players_size(), 1);
    EXPECT_EQ(state.players(0).last_seq(), 1u);
    EXPECT_EQ(state.players(0).member_epoch(), initial.players(0).member_epoch());
    control->set_seq(2);
    const auto continued = h.execute(input);
    ASSERT_TRUE(continued); ASSERT_TRUE(continued->message().has_room_input_response());
    EXPECT_EQ(continued->message().room_input_response().result(), wire::ROOM_INPUT_APPLIED);
    EXPECT_EQ(continued->message().room_input_response().state().players(0).last_seq(), 2u);
}

'''
s=s.replace(anchor,new+anchor,1)
p.write_text(s)
print('Added real journal-admission cancellation and stable actual worker restart tests')