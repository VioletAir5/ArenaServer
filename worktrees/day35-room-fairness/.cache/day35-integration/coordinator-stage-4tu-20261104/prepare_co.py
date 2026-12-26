from pathlib import Path
exec((Path(__file__).parent/'prepare_common.py').read_text())
proposal=Path('.cache/day35-integration/coordinator-hint-refill-proposal')
s=(proposal/'RoomCoordinator-observed.cpp').read_text()
assert hashlib.sha256((p/'3.before.cpp').read_bytes()).hexdigest()==json.loads((proposal/'manifest.json').read_text())['source_sha256']
s=s.replace('#include <atomic>','#include <atomic>\n#include <array>',1)
a='using Mono = std::chrono::steady_clock;';s=one(s,a,a+'''
enum TraceFailure { ActivateRpc, ExecuteRpc, ProposalValues, ReplayDecode, ReplayEncode, ApplyFence, ApplyPrefix, ActionReject, AuthorityFailure, HandlerThrow, FailureKindCount };
constexpr const char* traceFailureNames[] = {"activate.rpc", "execute.rpc", "proposal.values", "replay.decode", "replay.encode", "apply.fence", "apply.prefix", "action.reject", "authority.failure", "handler.throw"};
std::array<std::array<std::atomic<std::uint64_t>, 32>, FailureKindCount> traceFailureCounts{};
void traceFailure(TraceFailure kind, RoomIdentity id, int status, std::uint64_t a = 0, std::uint64_t b = 0) noexcept
{
    const auto bucket = status >= 0 && status < 31 ? status : 31;
    const auto count = traceFailureCounts[kind][bucket].fetch_add(1, std::memory_order_relaxed) + 1;
    if (count != 1 && count % 64) return;
    std::fprintf(stderr, "[TEST-DIAG] co_failure phase=%s status=%d count=%llu room=%llu inc=%llu a=%llu b=%llu mono_ns=%lld realtime_ms=%lld\\n",
        traceFailureNames[kind], status, static_cast<unsigned long long>(count), static_cast<unsigned long long>(id.room), static_cast<unsigned long long>(id.incarnation), static_cast<unsigned long long>(a), static_cast<unsigned long long>(b),
        static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(Mono::now().time_since_epoch()).count()),
        static_cast<long long>(std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::system_clock::now().time_since_epoch()).count()));
}
''')
a='''        {
            boost::asio::post(
                self->strand,
                [self,
                 id,
                 handler,
                 token,
                 result = std::move(result)]() mutable'''
b='''        {
            const auto traceReceived = Mono::now();
            boost::asio::post(
                self->strand,
                [self,
                 id,
                 handler,
                 token,
                 traceReceived,
                 result = std::move(result)]() mutable''';s=one(s,a,b)
s=one(s,'                    JobScope scope(*self, token);\n                    --self->transports;','                    JobScope scope(*self, token);\n                    self->traceRpcReceived = traceReceived;\n                    self->traceRpcOwner = Mono::now();\n                    --self->transports;')
s=one(s,'                        self->done(id);\n                    }\n                    self->pass();','                        traceFailure(HandlerThrow, id, -1);\n                        self->done(id);\n                    }\n                    self->pass();')
s=one(s,'    std::uint64_t traceHintSent{0}, traceHintCompleted{0};','    std::uint64_t traceHintSent{0}, traceHintCompleted{0};\n    Mono::time_point traceRpcReceived{}, traceRpcOwner{};')
a='''                        const auto traceNow = Mono::now();
                        self->traceHintRefill''';b='''                        const auto traceNow = Mono::now();
                        std::fprintf(stderr, "[TEST-DIAG] co_delivery sent=%llu room=%llu received_ns=%lld owner_ns=%lld queue_ns=%lld\\n", static_cast<unsigned long long>(traceOrdinal), static_cast<unsigned long long>(key.first.room),
                            static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(self->traceRpcReceived.time_since_epoch()).count()),
                            static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(self->traceRpcOwner.time_since_epoch()).count()),
                            static_cast<long long>(std::chrono::duration_cast<std::chrono::nanoseconds>(self->traceRpcOwner - self->traceRpcReceived).count()));
                        self->traceHintRefill''';s=one(s,a,b)
s=region(s,'    void run(RoomRouteRecord route','    void execute(RoomRouteRecord route',lambda q:one(q,'                if (!result || self->stopping.load())','                if (!result) traceFailure(ActivateRpc, route.identity, static_cast<int>(result.error()), route.ownerEpoch);\n                if (!result || self->stopping.load())'))
s=region(s,'    void execute(RoomRouteRecord route','    void proposal(',lambda q:one(q,'                if (!result || self->stopping.load())','                if (!result) traceFailure(ExecuteRpc, route.identity, static_cast<int>(result.error()), route.ownerEpoch);\n                if (!result || self->stopping.load())'))
s=one(s,'            reply.results_size() != static_cast<int>(commands.size()))\n        {','            reply.results_size() != static_cast<int>(commands.size()))\n        {\n            traceFailure(ProposalValues, id, -1, reply.results_size(), commands.size());')
s=one(s,'            if (!tick || !previous)\n            {','            if (!tick || !previous)\n            {\n                traceFailure(ReplayDecode, id, -1);')
s=one(s,'            if (!segment)\n            {','            if (!segment)\n            {\n                traceFailure(ReplayEncode, id, -1);')
s=one(s,'RoomMigrationPhase::Preparing))\n                return false;','RoomMigrationPhase::Preparing))\n            {\n                traceFailure(ApplyFence, before.identity, -1, current ? current->image.cursor : 0, before.image.cursor);\n                return false;\n            }')
s=one(s,'                if (current->inbox[index] != before.inbox[index])\n                    return false;','                if (current->inbox[index] != before.inbox[index])\n                {\n                    traceFailure(ApplyPrefix, before.identity, -1, index, count);\n                    return false;\n                }')
s=one(s,'                    ++index)\n                    (*accepted)[index] = (*batch)[index]->mutate(work\n                    );','                    ++index)\n                {\n                    (*accepted)[index] = (*batch)[index]->mutate(work\n                    );\n                    if (!(*accepted)[index]) traceFailure(ActionReject, (*batch)[index]->room, -1, work.base->revision);\n                }')
s=one(s,'            [self = shared_from_this(), batch, accepted](auto result)\n            {','            [self = shared_from_this(), batch, accepted](auto result)\n            {\n                if (!result) traceFailure(AuthorityFailure, batch->empty() ? RoomIdentity{} : batch->front()->room, static_cast<int>(authorityStatus(result.error())), batch->size());')
save(3,s);print('prepared Co')