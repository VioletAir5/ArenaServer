from pathlib import Path
p=Path('services/lobby/src/RoomClient.cpp');s=p.read_text()
s=s.replace('''    std::string method,
    Request request,''','''    arena::rpc::Request rpc,
    Request request,''')
s=s.replace('''    arena::rpc::Request rpc;
    rpc.set_method(std::move(method));
    rpc.set_payload''','''    rpc.set_payload''')
for method,request,reply in [('create','CreateRequest','CreateReply'),('stage','StageRequest','StageReceipt'),('activate','ActivateRequest','CacheReceipt'),('execute','ExecuteRequest','ExecuteReply')]:
 needle='''    return typed<proto::'''+request+''', proto::'''+reply+'''>(
        "room.'''+method+'''",'''
 replacement='''    arena::rpc::Request rpc;
    rpc.set_method("room.'''+method+'''");
    rpc.set_target_service("room");
    return typed<proto::'''+request+''', proto::'''+reply+'''>(
        std::move(rpc),'''
 assert needle in s,method;s=s.replace(needle,replacement)
s=s.replace('''    std::string method,
    proto::HintRequest request,''','''    arena::rpc::Request rpc,
    proto::HintRequest request,''')
s=s.replace('''        std::move(method),
        std::move(request),''','''        std::move(rpc),
        std::move(request),''')
for method in ['freeze','retire']:
 needle='''    return hint(
        "room.'''+method+'''",'''
 replacement='''    arena::rpc::Request rpc;
    rpc.set_method("room.'''+method+'''");
    rpc.set_target_service("room");
    return hint(
        std::move(rpc),'''
 assert needle in s;s=s.replace(needle,replacement)
p.write_text(s)
p=Path('services/lobby/include/lobby/RoomClient.h');s=p.read_text().replace('''        std::string method,
        Request,''','''        arena::rpc::Request,
        Request,''').replace('''    Admission hint(
        std::string,''','''    Admission hint(
        arena::rpc::Request,''');p.write_text(s)
print('six explicit Room RPC method literals; wire parsers unchanged')