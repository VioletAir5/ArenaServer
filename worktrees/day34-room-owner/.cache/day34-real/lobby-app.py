from pathlib import Path
import json
p=Path('services/lobby/app/main.cpp');s=p.read_text()
s=s.replace('#include <memory>','#include <memory>\n#include <set>\n#include <vector>')
s=s.replace('#include "lobby/LobbyService.h"','#include <google/protobuf/struct.pb.h>\n#include <google/protobuf/util/json_util.h>\n\n#include "lobby/LobbyService.h"\n#include "room/RoomWire.h"')
anchor='/** @brief Fences absolute steady deadlines to the Linux boot that'
helper=r'''/** @brief Parses exact bounded Room routes before admitting any business work. */
std::vector<service::lobby::RoomClient::Node> roomNodes()
{
    const auto text=required("ARENA_ROOM_NODES");
    google::protobuf::ListValue values;
    if (text.size()>4096 || !google::protobuf::util::JsonStringToMessage(text,&values).ok() ||
        values.values_size()<1 || values.values_size()>16)
        throw std::invalid_argument("invalid Room node list");
    std::vector<service::lobby::RoomClient::Node> result;
    std::set<std::string> names;
    std::set<unsigned> ports;
    for (const auto& value:values.values())
    {
        if (value.kind_case()!=google::protobuf::Value::kStructValue)
            throw std::invalid_argument("invalid Room node");
        const auto& fields=value.struct_value().fields();
        if (fields.size()!=3 || !fields.contains("nodeId") || !fields.contains("host") || !fields.contains("port") ||
            fields.at("nodeId").kind_case()!=google::protobuf::Value::kStringValue ||
            fields.at("host").kind_case()!=google::protobuf::Value::kStringValue ||
            fields.at("port").kind_case()!=google::protobuf::Value::kNumberValue)
            throw std::invalid_argument("invalid Room node fields");
        const auto& id=fields.at("nodeId").string_value();
        const auto number=fields.at("port").number_value();
        if (id.empty() || id.size()>64 || !names.insert(id).second ||
            fields.at("host").string_value()!="127.0.0.1" || !(number>=1 && number<=65535))
            throw std::invalid_argument("invalid Room route");
        const auto port=static_cast<unsigned>(number);
        if (number!=port || !ports.insert(port).second)
            throw std::invalid_argument("duplicate Room route");
        result.push_back({id,{boost::asio::ip::address_v4::loopback(),static_cast<std::uint16_t>(port)}});
    }
    return result;
}

'''
assert anchor in s;s=s.replace(anchor,helper+anchor)
anchor='''    auto service = std::make_shared<Service>(
'''
new='''    config.rooms.nodes=roomNodes();
    config.rooms.token=required("ARENA_ROOM_TOKEN",true);
    config.rooms.runtime=store;
    auto gatewayToken=required("ARENA_LOBBY_TOKEN",true);
    std::string operationsToken;
    if (std::getenv("ARENA_OPERATIONS_TOKEN")) operationsToken=required("ARENA_OPERATIONS_TOKEN",true);
    std::set<std::string> distinct{config.auth.token,config.storage.token,config.rooms.token,gatewayToken};
    if (distinct.size()!=4 || (!operationsToken.empty() && distinct.contains(operationsToken)))
        throw std::invalid_argument("service credentials must be role-specific");
    for (auto& secret:distinct) { (void)secret; }
    distinct.clear();
'''
assert anchor in s;s=s.replace(anchor,new+anchor)
s=s.replace('''        required("ARENA_LOBBY_TOKEN", true)
    );''','''        std::move(gatewayToken)
    );
    if (!operationsToken.empty()) rpcConfig.callerTokens.emplace("operations",std::move(operationsToken));''')
s=s.replace('''    rpcConfig.admission = [weakControl](const auto& request)''','''    rpcConfig.admission = [weakControl,weakService](const auto& request)''')
s=s.replace('''               (request.method() == "health.ready" ||
                (!owner->draining() && owner->configuredReady()));''','''               (request.method() == "health.ready" ||
                (!owner->draining() && (request.method().starts_with("room.migration.")
                    ? (weakService.lock() && weakService.lock()->stats().initialized)
                    : owner->configuredReady())));''')
# Authentication is enforced per method as callerTokens authenticates all configured roles.
for typ in ['ExecuteRequest','DetachRequest','HeartbeatRequest']:
 needle='''            arena::lobby::'''+typ+''' typed;'''
 assert needle in s
 s=s.replace(needle,'''            if (request.caller_service()!="gateway")
            {
                arena::security::eraseSecret(*request.mutable_payload());
                arena::rpc::Response denied;denied.set_status(arena::rpc::UNAUTHENTICATED);
                complete(std::move(denied));return Server::Cancellation{};
            }
'''+needle,1)
anchor='''    Server server(
'''
handlers=r'''    handlers.emplace("room.migration.start",
        [weakService](auto request,auto context,auto complete)
        {
            arena::rpc::Response denied;
            if (request.caller_service()!="operations")
            {
                denied.set_status(arena::rpc::UNAUTHENTICATED);complete(std::move(denied));
                return Server::Cancellation{};
            }
            arena::lobby::MigrationRequest typed;
            auto owner=weakService.lock();
            if (!service::room::wire::parseMessage(request.payload(),typed,4096) || !owner)
            {
                denied.set_status(owner?arena::rpc::INVALID_ARGUMENT:arena::rpc::UNAVAILABLE);
                complete(std::move(denied));return Server::Cancellation{};
            }
            auto accepted=owner->migrate(std::move(typed),std::move(context),[complete](auto result)
            {
                arena::rpc::Response response;
                if (!result) response.set_status(result.error());
                else
                {
                    auto bytes=service::room::wire::serializeMessage(*result,4096);
                    if (!bytes) response.set_status(arena::rpc::INTERNAL);
                    else response.set_payload(std::move(*bytes));
                }
                complete(std::move(response));
            });
            if (accepted) return std::move(*accepted);
            denied.set_status(accepted.error());complete(std::move(denied));
            return Server::Cancellation{};
        });
    handlers.emplace("room.migration.status",
        [weakService](auto request,auto,auto complete)
        {
            arena::rpc::Response response;
            if (request.caller_service()!="operations") response.set_status(arena::rpc::UNAUTHENTICATED);
            else
            {
                arena::lobby::MigrationStatusRequest typed;
                auto owner=weakService.lock();
                if (!service::room::wire::parseMessage(request.payload(),typed,4096))
                    response.set_status(arena::rpc::INVALID_ARGUMENT);
                else if (!owner) response.set_status(arena::rpc::UNAVAILABLE);
                else
                {
                    auto result=owner->migrationStatus(std::move(typed));
                    if (!result) response.set_status(result.error());
                    else
                    {
                        auto bytes=service::room::wire::serializeMessage(*result,4096);
                        if (!bytes) response.set_status(arena::rpc::INTERNAL);
                        else response.set_payload(std::move(*bytes));
                    }
                }
            }
            complete(std::move(response));return Server::Cancellation{};
        });

'''
assert anchor in s;s=s.replace(anchor,handlers+anchor)
s=s.replace('''        << ",\\\"storage_inflight\\\":" << stats.storageInflight''','''        << ",\\\"storage_inflight\\\":" << stats.storageInflight
        << ",\\\"room_inflight\\\":" << stats.roomInflight
        << ",\\\"coordinator_pending\\\":" << stats.coordinatorPending
        << ",\\\"local_room_actors\\\":0"''')
# avoid leaving extra credential copies in the distinctness check.
s=s.replace('''    for (auto& secret:distinct) { (void)secret; }
    distinct.clear();''','''    while (!distinct.empty())
    {
        auto node=distinct.extract(distinct.begin());
        arena::security::eraseSecret(node.value());
    }''')
p.write_text(s)
p=Path('services/lobby/contract.json');doc=json.loads(p.read_text())
doc['methods'][0]['callers']=['gateway','operations']
for method,request,kind,key in [('start','MigrationRequest','semantic_key','room_id/incarnation/migration_id/source_epoch/target_node'),('status','MigrationStatusRequest','read_only',None)]:
 doc['methods'].append(dict(name='room.migration.'+method,owner='lobby',logical_owner='lobby',callers=['operations'],handler='room.migration.'+method,request='arena.lobby.'+request,response='arena.lobby.MigrationReply',deadline_ms=1000,errors=['CONFLICT','NOT_FOUND'],idempotency=dict(kind=kind,key=key,automatic_retries=0),cancellation='exclude-before-WAL-admission; durable-Prepare-continues-in-background-after-caller-disconnect',result_semantics='start-acknowledges-Prepare-only; status-observes-canonical-WAL; target-first-committed-tick-defines-handoff-latency'))
p.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
print('Lobby exact Room routing and operations-only migration RPC wired')