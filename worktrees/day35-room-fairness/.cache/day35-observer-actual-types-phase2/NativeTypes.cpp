/** Cache-only sizeof and actual Request storage; no Server/socket
 * construction, business request, Journal or protocol acceptance. */
#include <array>
#include <string>

#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/shared/src/rpc/Server.cpp"
#include "GeometryProbe.h"
namespace day35_geometry
{
void nativeGeometry()
{
    using namespace arena::internal_rpc;
    using namespace arena::internal_rpc::detail;
    type(
        "actualNativeServerState",
        sizeof(ServerState),
        alignof(ServerState)
    );
    type(
        "actualNativeServerPeer",
        sizeof(ServerPeer),
        alignof(ServerPeer)
    );
    type(
        "actualNativeServerJob",
        sizeof(ServerJob),
        alignof(ServerJob)
    );
    type(
        "actualNativeCompletionGate",
        sizeof(CompletionGate),
        alignof(CompletionGate)
    );
    type(
        "actualNativeServerConfig",
        sizeof(Server::Config),
        alignof(Server::Config)
    );
    type(
        "actualNativeSteadyTimer",
        sizeof(boost::asio::steady_timer),
        alignof(boost::asio::steady_timer)
    );
    type(
        "actualNativeRequest",
        sizeof(arena::rpc::Request),
        alignof(arena::rpc::Request)
    );
    type(
        "actualNativeResponse",
        sizeof(arena::rpc::Response),
        alignof(arena::rpc::Response)
    );
    std::array<char, 17404> fixture{};
    std::size_t length = 0;
    {
        arena::rpc::Request source;
        source.set_request_id(UINT64_MAX);
        source.set_deadline_unix_ms(UINT64_MAX);
        source.set_correlation_id(std::string(64, 'c'));
        source.set_method(std::string(64, 'm'));
        source.set_idempotency_key(std::string(128, 'k'));
        source.set_service_token(std::string(256, 's'));
        source.set_protocol_version(1);
        source.set_caller_service(std::string(32, 'l'));
        source.set_target_service(std::string(32, 'a'));
        for (unsigned i = 0; i < maxServiceHops; ++i)
            source.add_service_path(std::string(32, 'p'));
        source.set_payload(std::string(16112, '\0'));
        length = source.ByteSizeLong();
        check(
            length <= fixture.size() &&
            source.SerializeToArray(
                fixture.data(),
                static_cast<int>(fixture.size())
            )
        );
    }
    check(arena::internal_rpc::validRequestWire(
        std::string_view(fixture.data(), length)
    ));
    if (!begin(7))
        return;
    {
        std::string raw(fixture.data(), length);
        allocation(
            "actualStrictShapeRawRequest",
            raw.data(),
            raw.size() + 1
        );
        api.tag(8);
        arena::rpc::Request decoded;
        check(decoded.ParseFromString(raw));
        check(
            decoded.service_path_size() == 8 &&
            decoded.payload().size() == 16112
        );
        allocation(
            "actualStrictShapeDecodedPayload",
            decoded.payload().data(),
            16113
        );
        capacity(
            "actualDecodedPayloadCapacity",
            decoded.payload().capacity()
        );
        capacity(
            "actualDecodedServicePathCapacity",
            decoded.service_path().Capacity()
        );
        capacity(
            "actualDecodedCorrelationCapacity",
            decoded.correlation_id().capacity()
        );
        capacity("actualStrictShapeWireBytes", length);
        sample("actualKnownRequestRawAndDecoded");
        decoded.Clear();
        sample("actualKnownRequestAfterClear");
    }
    end("actualKnownRequestRawAndDecodedFreed");
}
} // namespace day35_geometry
