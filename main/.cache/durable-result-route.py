from pathlib import Path
root=Path('/home/wzt/ArenaServer')
p=root/'services/gateway/include/net/RoomHandler.h';s=p.read_text()
s=s.replace('#include <memory>', '#include <memory>\n#include "net/RoomService.h"')
s=s.replace('class RoomService;','''class RoomService;

/** @brief Queries a committed result for one authenticated canonical player. */
using DurableSettlementLookup = std::function<std::expected<std::function<void()>, ErrorCode>(
    arena::domain::PlayerId, std::uint64_t, ConnectionClock::time_point,
    std::string, RoomService::SettlementCompletion)>;''')
s=s.replace('    std::shared_ptr<RoomService> rooms\n);','    std::shared_ptr<RoomService> rooms,\n    DurableSettlementLookup lookup = {}\n);')
p.write_text(s)
p=root/'services/gateway/src/net/RoomHandler.cpp';s=p.read_text().replace('#include "net/RoomService.h"','#include "net/RoomService.h"\n#include "net/RequestExecution.h"')
a='''    const std::shared_ptr<RoomService>& rooms
)
{
    routes.registerHandler(
        id,
        [sessions, rooms, operation]'''
b='''    const std::shared_ptr<RoomService>& rooms,
    const DurableSettlementLookup& lookup
)
{
    routes.registerHandler(
        id,
        [sessions, rooms, operation, lookup]'''
assert a in s;s=s.replace(a,b)
a='''                    [complete](RoomService::SettlementResult result)
                    {
                        if (!result)
                            return complete(
                                std::unexpected(result.error())
                            );
                        arena::protocol::Envelope reply;
                        encodeSettlement(
                            *result,
                            *reply.mutable_settlement_response()
                                 ->mutable_state()
                        );
                        complete(std::move(reply));
                    }'''
b='''                    [complete, lookup, request, player = binding->playerId, match](
                        RoomService::SettlementResult result)
                    {
                        const auto respond = [complete](RoomService::SettlementResult value)
                        {
                            if (!value)
                                return complete(std::unexpected(value.error()));
                            arena::protocol::Envelope reply;
                            encodeSettlement(*value, *reply.mutable_settlement_response()->mutable_state());
                            complete(std::move(reply));
                        };
                        if (result || result.error() != arena::protocol::ERR_BUSINESS_FAILURE || !lookup)
                            return respond(std::move(result));
                        const auto execution = request->execution;
                        if (!execution)
                            return complete(std::unexpected(arena::protocol::ERR_UNAVAILABLE));
                        if (ConnectionClock::now() >= execution->deadline())
                            return complete(std::unexpected(arena::protocol::ERR_TIMEOUT));
                        // Only values captured on the connection owner cross this boundary.
                        auto admitted = lookup(player, match, execution->deadline(),
                                               execution->correlationId(), respond);
                        if (!admitted)
                            return complete(std::unexpected(admitted.error()));
                        execution->setCancellation(std::move(*admitted));
                    }'''
assert a in s;s=s.replace(a,b)
s=s.replace('''    std::shared_ptr<RoomService> rooms
)
{
    if (!sessions || !rooms)''','''    std::shared_ptr<RoomService> rooms,
    DurableSettlementLookup lookup
)
{
    if (!sessions || !rooms)''')
s=s.replace('''        sessions,
        rooms
    );''','''        sessions,
        rooms,
        lookup
    );''')
p.write_text(s)