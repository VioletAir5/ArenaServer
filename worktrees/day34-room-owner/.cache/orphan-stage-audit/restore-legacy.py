from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text();i=s.index('std::string\nmigrationTransfer(');s=s[:i]+'''std::string initialTransfer(RoomIdentity id)
{
    return "initial-" + std::to_string(id.room) + "-" +
           std::to_string(id.incarnation);
}
'''+s[i:]
i=s.index('    void adopt(');s=s[:i]+'''    /** @brief Validates an already durable legacy value on its worker before adoption. */
    void stageInitial(
        RoomIdentity id,
        const std::string& owner,
        const pb::Image& image,
        std::function<void(bool)> complete
    )
    {
        if (stopping.load())
        {
            complete(false);
            return;
        }
        pb::StageRequest request;
        request.set_version(1);
        request.set_worker_id(owner);
        request.set_owner_epoch(1);
        request.set_transfer_id(initialTransfer(id));
        *request.mutable_image() = image;
        rpc<pb::StageReceipt>(
            id,
            [&](auto cb)
            {
                return jobClient().stage(request, context(), std::move(cb));
            },
            [complete = std::move(complete)](auto result) { complete(bool(result)); }
        );
    }
'''+s[i:]
start=s.index('        auto action =',s.index('    void adopt('));end=s.index('    void expire(',start)
block=s[start:s.index('        enqueue(std::move(action));',start)+len('        enqueue(std::move(action));')]
block=block.replace('action->deadline = config.now()', 'action->deadline = self->config.now()').replace('[id, owner, encoded = *encoded, bytes]', '[id, owner, encoded, bytes]').replace('[self = shared_from_this(), id](bool applied, Status)', '[self, id](bool applied, Status)').replace('        enqueue(std::move(action));','        self->enqueue(std::move(action));')
s=s[:start]+'''        stageInitial(
            id, owner, *encoded,
            [self = shared_from_this(), id, owner, encoded = *encoded, bytes](bool ok)
            {
                if (!ok)
                {
                    self->done(id);
                    return;
                }
'''+block+'''
            }
        );
    }
'''+s[end:];p.write_text(s)
p=Path('services/lobby/README.md');s=p.read_text();s=s.replace('Legacy Lobby checkpoints retain passive room values until the single Lobby CAS\nhas adopted an exact converted image. A worker is activated only after that ACK. Startup never','Legacy Lobby checkpoints retain passive room values until a worker has validated\nand staged the exact converted image, then the single Lobby CAS adopts it. A worker\nis activated only after that ACK. Startup never');s=s.replace('Stage. Legacy adoption follows the same order. Durable Stage receipts are required\nonly for migration Transfer.','Stage. Legacy adoption retains a pre-adoption Stage for semantic kernel validation;\nits existing canonical legacy actor remains the durable intent until adoption ACK.\nAn exact current-instance initial Stage can be consumed by empty-transfer activation.\nMigration Transfer still requires its exact durable Stage receipt.');p.write_text(s)
print('restored legacy-only stage validation; initial create remains stage-free')