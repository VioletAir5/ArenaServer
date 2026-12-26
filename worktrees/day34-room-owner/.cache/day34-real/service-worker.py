from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
anchor='/** @brief Selects a committed route without constructing a room actor. */'
config=r'''RoomCoordinator::Config coordinatorConfig(const LobbyService::Config& config)
{
    RoomCoordinator::Config result;
    result.client=config.rooms;
    result.policy.actor=config.authority.rooms.actor;
    result.policy.maxCommands=config.authority.rooms.maxPendingPerRoom;
    result.policy.battleDurationTicks=config.authority.rooms.battleDurationTicks;
    result.policy.readyTimeoutTicks=config.authority.rooms.readyTimeoutTicks;
    result.policy.resultRetentionNanos=std::chrono::duration_cast<std::chrono::nanoseconds>(
        config.authority.rooms.resultRetention).count();
    result.maxBatch=std::max<std::size_t>(1,config.authority.directoryLimits.maxCommands/2);
    result.now=config.authority.now;
    result.wallNow=config.authority.wallNow;
    return result;
}
'''
assert anchor in s;s=s.replace(anchor,config+anchor)
s=s.replace('        , authority(strand, config.authority)\n        , timer(strand)','        , authority(strand, config.authority)\n        , coordinator(strand,authority,coordinatorConfig(config))\n        , timer(strand)')
s=s.replace('arena::security::eraseSecret(config.storage.token);','arena::security::eraseSecret(config.storage.token);\n        arena::security::eraseSecret(config.rooms.token);')
s=s.replace('    LobbyAuthority authority;\n    boost::asio::steady_timer timer;','    LobbyAuthority authority;\n    RoomCoordinator coordinator;\n    boost::asio::steady_timer timer;')
s=s.replace('''        authority.stop();
    }
    void stop()''','''        coordinator.stop();
        authority.stop();
    }
    void stop()''')
s=s.replace('''            !auth.inflight() && !storage.inflight() &&
            authority.stats().stopped''','''            !auth.inflight() && !storage.inflight() && coordinator.stats().stopped &&
            authority.stats().stopped''')
# Cancellation while only waiting for a durable result owns no physical child loan.
s=s.replace('''            if (job->transaction)
                    job->transaction();
            }
            catch''','''            if (job->transaction)
                    job->transaction();
            }
            catch''')
# Settlement intent discovery uses committed worker values instead of local RoomService.
start=s.index('    for (const auto& match : snapshot->core.rooms.matches)',s.index('void LobbyService::State::settlements()'))
end=s.index('    for (const auto& intent : snapshot->meta.settlements())',start)
new=r'''    for (const auto& [identity,image] : snapshot->roomImages)
        if (image->managed && image->managed->phase==service::room::RuntimePhase::Settling &&
            image->managed->result && delivery(snapshot->meta,image->managed->allocation.matchId)<0)
        {
            settlementPending=true;
            ++background;
            const auto id=image->managed->allocation.matchId;
            const auto limit=config.settlementMaxAttempts;
            const auto elapsed=config.settlementMaxElapsed;
            const auto base=config.retryBase;
            const auto maximum=config.retryMax;
            auto accepted=authority.submit(
                [identity,id,limit,elapsed,base,maximum](Work& work,Capture capture)
                {
                    if (delivery(work.meta,id)>=0) {capture(internalReply());return;}
                    const auto found=work.base->roomImages.find(identity);
                    if (found==work.base->roomImages.end() || !found->second->managed ||
                        found->second->managed->allocation.matchId!=id ||
                        !found->second->managed->result ||
                        found->second->managed->phase!=service::room::RuntimePhase::Settling)
                    {capture(std::unexpected(wire::ERR_BUSINESS_FAILURE));return;}
                    auto* intent=work.meta.add_settlements();
                    intent->set_match_id(id);
                    intent->set_stable_idempotency_key("lobby-settlement/"+std::to_string(id));
                    intent->set_max_attempts(limit);
                    intent->set_first_attempt_nanos(nanos(work.now));
                    intent->set_deadline_nanos(expiry(work.now,elapsed));
                    intent->set_next_attempt_nanos(nanos(work.now));
                    intent->set_retry_base_ms(static_cast<std::uint32_t>(base.count()));
                    intent->set_retry_max_ms(static_cast<std::uint32_t>(maximum.count()));
                    intent->set_phase(meta::SettlementDelivery::PENDING);
                    if (!settlementRequest(*found->second->managed).SerializeToString(intent->mutable_request()))
                        throw std::runtime_error("settlement encoding failed");
                    capture(internalReply());
                },Clock::now()+1000ms,backgroundGuard([self=shared_from_this()](auto)
                {self->settlementPending=false;--self->background;}));
            if (!accepted) {settlementPending=false;--background;}
            return;
        }
'''
s=s[:start]+new+s[end:]
# Apply terminal acknowledgement as ordered trusted worker command in the same metadata CAS.
s=s.replace('''    const auto retention = config.authority.rooms.resultRetention;
    auto accepted''','''    const auto retention = config.authority.rooms.resultRetention;
    const auto limits=config.authority.directoryLimits;
    auto accepted''')
s=s.replace('''         retention](Work& work, Capture capture)''','''         retention, limits](Work& work, Capture capture)''')
anchor='''            if (acknowledged)
            {
                if (!work.rooms->acknowledgeSettlement(id, true))'''
assert anchor in s
s=s.replace(anchor,'''            const auto acknowledge=[&](bool committed)
            {
                for (const auto& [identity,image]:work.base->roomImages)
                    if (image->managed && image->managed->allocation.matchId==id)
                    {
                        const auto* route=work.base->directory->find(identity);
                        if (!route) return false;
                        service::room::RuntimeCommand command;
                        command.kind=service::room::RuntimeCommandKind::SettlementAck;
                        command.matchId=id;command.committed=committed;
                        return acceptRoomCommand(work,*route,command,limits,
                            "settlement/"+std::to_string(id)+(committed?"/ack":"/blocked")).has_value();
                    }
                return false;
            };
            if (acknowledged)
            {
                if (!acknowledge(true))''')
s=s.replace('!work.rooms->acknowledgeSettlement(id, false)','!acknowledge(false)')
s=s.replace('''    result.storageInflight = m_state->storage.inflight();
    result.active''','''    result.storageInflight = m_state->storage.inflight();
    const auto rooms=m_state->coordinator.stats();
    result.roomInflight=rooms.rpcInflight;
    result.coordinatorPending=rooms.inflight+rooms.walInflight+rooms.migrations;
    result.active''')
s=s.replace('''                    m_state->background.load();
    const auto snapshot''','''                    m_state->background.load()+result.coordinatorPending;
    const auto snapshot''')
s=s.replace('''m_state->storageReady.load() &&
                       snapshot''','''m_state->storageReady.load() && rooms.ready &&
                       snapshot''')
# Public match projection must not expose a successful match before true room creation.
for label in ['*replay','*result']:
    # Applies only ticket encoding callsites; other encodeState unaffected.
    needle='''                encodeTicket(
                    '''+label+''',
'''
    replacement='''                if ('''+label+'''.state==service::match::TicketState::Matched && !'''+label+'''.roomId)
                { capture(std::unexpected('''+label+'''.active?wire::ERR_UNAVAILABLE:wire::ERR_BUSINESS_FAILURE)); return; }
'''+needle
    # Syntax fixed below after inspect queue exact enum.
    s=s.replace(needle,replacement)
p.write_text(s)
p=Path('services/lobby/include/lobby/LobbyService.h');s=p.read_text()
s=s.replace('#include "lobby/StorageClient.h"','#include "lobby/StorageClient.h"\n#include "lobby/RoomClient.h"')
s=s.replace('        StorageClient::Config storage;','        StorageClient::Config storage;\n        /// Exact Room nodes; private worker journals remain separate.\n        RoomClient::Config rooms;')
s=s.replace('active{0}, authInflight{0}, storageInflight{0};','active{0}, authInflight{0}, storageInflight{0}, roomInflight{0}, coordinatorPending{0};')
p.write_text(s)
print('coordinator lifetime and storage settlement pipeline wired')