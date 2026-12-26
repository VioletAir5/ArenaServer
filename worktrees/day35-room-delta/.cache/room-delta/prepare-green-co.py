from pathlib import Path
root=Path.cwd();green=root/'.cache/room-delta/green';p=green/'services/lobby/src/RoomCoordinator.cpp';s=p.read_text()
needle='        std::function<bool(Work&)> mutate;';assert needle in s;s=s.replace(needle,needle+'''
        Authority::RoomBudget roomBudget;
        std::function<bool(const Authority::Snapshot&,
                           std::vector<RoomDirectoryCommand>&)> build;
''',1)
idx=s.index('    /** @brief Batches independent, revalidated candidates')
insert='''    static std::size_t applyBudget(
        const RoomRouteRecord& before, const RoomApply& apply
    )
    {
        std::size_t bytes = 128;
        const auto add = [&](std::size_t amount)
        {
            if (amount > std::numeric_limits<std::size_t>::max() - bytes)
                throw std::bad_alloc();
            bytes += amount;
        };
        // The producer knows these retained values. This deliberately
        // over-reserves encoded payload bytes; it is not introspection
        // of an arbitrary builder's external captures.
        add(before.owner.capacity());
        add(before.image.checkpoint.capacity());
        add(before.inbox.capacity() * sizeof(RoomOrderedInput));
        for (const auto& input : before.inbox)
        {
            add(input.operation.id.capacity());
            add(input.operation.payload.capacity());
        }
        for (const auto& [key, receipt] : before.receipts)
        {
            add(sizeof(RoomReceipt));
            add(key.capacity());
            add(receipt.fingerprint.capacity());
            add(receipt.response.capacity());
        }
        add(apply.owner.capacity());
        add(apply.image.checkpoint.capacity());
        for (const auto& reply : apply.replies)
            add(reply.response.capacity());
        if (apply.replay)
            add(apply.replay->bytes.capacity());
        return bytes;
    }
''';s=s[:idx]+insert+s[idx:]
# Preserve original batch order, one-room and isolated boundaries while
# introducing a kind barrier and a finite encoded-byte envelope.
s=s.replace('        const bool isolated = actions.front()->isolated;','''        const bool isolated = actions.front()->isolated;
        const bool roomOnly = bool(actions.front()->build);
        std::size_t roomBytes = 0;''',1)
old='''               !rooms.contains(actions.front()->room) &&
               (batch->empty() ||''';new='''               !rooms.contains(actions.front()->room) &&
               bool(actions.front()->build) == roomOnly &&
               (!roomOnly || actions.front()->roomBudget.bytes <=
                    authorityCodecMaxBytes - roomBytes) &&
               (batch->empty() ||''';assert old in s;s=s.replace(old,new,1)
s=s.replace('            cost += item->cost;','            cost += item->cost;\n            if (roomOnly) roomBytes += item->roomBudget.bytes;',1)
# Share the exact original completion body between the two real Authority
# entry points; it still releases writing and completes physical loans.
a=s.index('        auto submitted = authority.submit(',s.index('    void flush()'));b=s.index('        if (!submitted)',a);part=s[a:b]
start=part.index('            [self = shared_from_this(), batch, accepted](auto result)')
completion=part[start:]
assert completion.endswith('        );\n');completion=completion[:-len('        );\n')].strip()
new='''        Authority::Completion completion = '''+completion+''';
        std::expected<Authority::Cancellation, Authority::Error> submitted;
        if (roomOnly)
            submitted = authority.submitRooms(
                {cost, roomBytes},
                [batch, accepted](const Authority::Snapshot& snapshot, auto, auto)
                {
                    Authority::RoomDelta delta;
                    std::fill(accepted->begin(), accepted->end(), false);
                    for (std::size_t index = 0; index < batch->size(); ++index)
                        (*accepted)[index] = (*batch)[index]->build(snapshot, delta.commands);
                    arena::protocol::Envelope reply;
                    reply.set_msg_id(arena::protocol::MSG_PONG);
                    reply.mutable_pong();
                    delta.reply = std::move(reply);
                    return delta;
                }, deadline, std::move(completion));
        else
            submitted = authority.submit(
                [batch, accepted](Work& work, Authority::Capture capture)
                {
                    std::fill(accepted->begin(), accepted->end(), false);
                    for (std::size_t index = 0; index < batch->size(); ++index)
                        (*accepted)[index] = (*batch)[index]->mutate(work);
                    arena::protocol::Envelope reply;
                    reply.set_msg_id(arena::protocol::MSG_PONG);
                    reply.mutable_pong();
                    capture(std::move(reply));
                }, deadline, std::move(completion));
''';s=s[:a]+new+s[b:]
# Receipt maintenance is public room-only; all migration/Create/Retire
# command paths continue to use their original full mutation.
a=s.index('        action->mutate = [route = std::move(route),',s.index('    void change('));b=s.index('        action->complete =',a);old=s[a:b]
new='''        if (std::holds_alternative<RoomPruneReceipts>(command))
        {
            action->roomBudget = {1, 64};
            action->build = [route = std::move(route), command = std::move(command)](
                const Authority::Snapshot& snapshot,
                std::vector<RoomDirectoryCommand>& changes)
            {
                if (!sameHandoff(snapshot.directory->find(route.identity), route))
                    return false;
                changes.push_back(command);
                return true;
            };
        }
        else
        {
'''+old+'''        }
''';s=s[:a]+new+s[b:]
# An ordinary physical Apply needs no domain model. Explicit Worker
# effect flags and retained Finished images always use the full path.
a=s.index('        action->mutate = [before = std::move(before),',s.index('    void proposal('));b=s.index('        action->complete =',a);old=s[a:b]
new='''        const bool localApply = !release && !retire &&
            (!image->managed || image->managed->phase != service::room::RuntimePhase::Finished) &&
            (image->managed || apply.image.tick > before.image.tick);
        if (localApply)
        {
            action->roomBudget = {1, applyBudget(before, apply)};
            action->build = [before = std::move(before), apply = std::move(apply), count](
                const Authority::Snapshot& snapshot,
                std::vector<RoomDirectoryCommand>& changes)
            {
                const auto* current = snapshot.directory->find(before.identity);
                if (!sameBase(current, before) || current->inbox.size() < count ||
                    (current->handoff && !terminal(current->handoff->phase) &&
                     current->handoff->phase != RoomMigrationPhase::Preparing))
                    return false;
                for (std::size_t index = 0; index < count; ++index)
                    if (current->inbox[index] != before.inbox[index])
                        return false;
                changes.push_back(apply);
                return true;
            };
        }
        else
        {
'''+old+'''        }
''';s=s[:a]+new+s[b:]
s=s.replace('#include <algorithm>','#include <algorithm>\n#include <limits>',1);p.write_text(s)
# Final-effect guards are checked on both the fast candidate and a
# conservative full fallback; the public entry never mints effects.
p=green/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text();old='''    static void validateDelta(const Job& job, const RoomDelta& delta)
    {
        const auto bytes = encodedRoomBytes(delta);''';new='''    static void validateDelta(
        const Job& job, const RoomDelta& delta, const Snapshot& source
    )
    {
        const auto bytes = encodedRoomBytes(delta);
        for (const auto& command : delta.commands)
            if (const auto* apply = std::get_if<RoomApply>(&command))
            {
                const auto before = source.roomImages.find(apply->room);
                const auto* route = source.directory->find(apply->room);
                const auto image = service::room::wire::decodeImage(apply->image.checkpoint);
                if (!route || before == source.roomImages.end() || !image ||
                    route->lifecycle == RoomRouteLifecycle::Retired ||
                    image->actor.roomId.value() != apply->room.room ||
                    image->actor.incarnation != apply->room.incarnation ||
                    bool(image->managed) != bool(before->second->managed) ||
                    (image->managed &&
                     (image->managed->phase == service::room::RuntimePhase::Finished ||
                      image->managed->allocation != before->second->managed->allocation)) ||
                    (!image->managed &&
                     (image->actor.players.empty() || apply->image.tick <= route->image.tick)))
                    throw std::invalid_argument("room apply requires full lifecycle effects");
            }
''';assert old in s;s=s.replace(old,new,1)
s=s.replace('validateDelta(*job, delta);','validateDelta(*job, delta, *source);',1)
s=s.replace('(mutation.value ? mutation.value->size() : 0) + 16;','(mutation.value ? mutation.value->size() : 0) + 9;',1)
p.write_text(s)
print('cache-only Co typed/full split, producer payload reservation and final-effect guards prepared')