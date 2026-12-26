/** Cache-only actual production type geometry. No Service State,
 * Journal, socket, DB, business callback invocation, or formal score.
 */
#include <dlfcn.h>
#include <malloc.h>

#include <array>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <typeinfo>

#include "GeometryProbe.h"
// These are the actual definitions. No production struct is
// replicated.
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/src/LobbyService.cpp"

namespace day35_geometry
{
Api api;
struct Row
{
    const char* name{};
    ArenaProbeSnapshot snapshot{};
    std::uint64_t epoch{};
};
struct Unit
{
    const char* name{};
    ArenaProbeAllocation value{};
    std::size_t offset{}, objectSize{};
    std::uint64_t epoch{};
};
struct Geometry
{
    const char* name{};
    std::size_t size{}, alignment{};
};
struct DeleteWatch
{
    const char* name{};
    ArenaProbeAllocation value{};
    const std::atomic<std::uint64_t>* counter{};
    const std::atomic<bool>* pending{};
    std::uint64_t expected{};
    bool active{false}, observed{false}, beforeFree{false};
    std::uint64_t observedCredit{}, epoch{};
};
std::array<Row, 32> rows{};
std::array<Unit, 32> units{};
std::array<Geometry, 32> geometries{};
std::array<DeleteWatch, 8> watches{};
std::size_t rowCount{}, unitCount{}, geometryCount{}, watchCount{};
unsigned failures{};
std::uint64_t epoch{};
void check(bool ok) noexcept
{
    if (!ok)
        ++failures;
}
bool begin(unsigned tag) noexcept
{
    if (!api.reset())
    {
        ++failures;
        return false;
    }
    ++epoch;
    api.tag(tag);
    api.enable(1);
    return true;
}
void sample(const char* name) noexcept
{
    if (rowCount == rows.size())
    {
        ++failures;
        return;
    }
    rows[rowCount].epoch = epoch;
    rows[rowCount].name = name;
    api.snapshot(&rows[rowCount++].snapshot);
}
void end(const char* name) noexcept
{
    api.enable(0);
    sample(name);
    const auto& value = rows[rowCount - 1].snapshot;
    check(
        !value.flags && !value.total.count_live &&
        !value.total.usable_live && !value.total.requested_live
    );
}
void type(
    const char* name, std::size_t size, std::size_t alignment
) noexcept
{
    if (geometryCount == geometries.size())
    {
        ++failures;
        return;
    }
    geometries[geometryCount++] = {name, size, alignment};
}
void capacity(const char* name, std::size_t value) noexcept
{
    type(name, value, 0);
}
ArenaProbeAllocation allocation(
    const char* name, const void* pointer, std::size_t minimum
) noexcept
{
    ArenaProbeAllocation value{};
    if (!pointer || !api.containing(pointer, &value))
    {
        ++failures;
        return value;
    }
    check(
        value.requested >= minimum &&
        value.usable >= value.requested &&
        value.usable ==
            ::malloc_usable_size(reinterpret_cast<void*>(value.base))
    );
    if (unitCount == units.size())
    {
        ++failures;
        return value;
    }
    const auto offset = reinterpret_cast<std::uintptr_t>(pointer) -
                        value.base;
    check(
        offset <= value.requested &&
        minimum <= value.requested - offset
    );
    units[unitCount++] = {name, value, offset, minimum, epoch};
    return value;
}
void watch(
    const char* name,
    ArenaProbeAllocation value,
    const std::atomic<std::uint64_t>* counter,
    std::uint64_t expected
) noexcept
{
    if (watchCount == watches.size())
    {
        ++failures;
        return;
    }
    watches[watchCount] =
        {name, value, counter, nullptr, expected, true};
    watches[watchCount++].epoch = epoch;
}
void watch(
    const char* name,
    ArenaProbeAllocation value,
    const std::atomic<bool>* pending,
    bool expected
) noexcept
{
    if (watchCount == watches.size())
    {
        ++failures;
        return;
    }
    watches[watchCount] =
        {name, value, nullptr, pending, expected, true};
    watches[watchCount++].epoch = epoch;
}
void release(void* pointer) noexcept
{
    // Diagnostic delete gateway: the REAL actual-type destructor has
    // finished; libc free has not begun. No allocation or output
    // here.
    for (auto& entry : watches)
        if (entry.active &&
            entry.value.base ==
                reinterpret_cast<std::uintptr_t>(pointer))
        {
            entry.active = false;
            entry.observed = true;
            entry.beforeFree = api.idLive(entry.value.id);
            check(entry.beforeFree);
            const auto count = entry.counter ? entry.counter->load()
                                             : entry.pending->load();
            entry.observedCredit = count;
            check(count == entry.expected && entry.epoch == epoch);
        }
    std::free(pointer);
}
using ServiceState = service::lobby::LobbyService::State;
using NormalControl = service::lobby::NormalAckControl;
using HotControl = service::lobby::HotOfferControl;
using HotFunction = ServiceState::HotIngressCompletion;
void controls()
{
    if (!begin(1))
        return;
    {
        auto normal = std::make_shared<NormalControl>();
        const auto n = allocation(
            "actualNormalControl-inplace",
            normal.get(),
            sizeof(NormalControl)
        );
        api.tag(2);
        auto hot = std::make_shared<HotControl>();
        const auto h = allocation(
            "actualHotControl-inplace",
            hot.get(),
            sizeof(HotControl)
        );
        check(n.id != h.id && n.tag == 1 && h.tag == 2);
        sample("actual-two-controls-live");
        std::weak_ptr<NormalControl> wn = normal;
        std::weak_ptr<HotControl> wh = hot;
        ArenaProbeSnapshot before{}, after{};
        api.snapshot(&before);
        std::shared_ptr<const service::lobby::NormalAckReport> alias(
            normal,
            &normal->report
        );
        api.snapshot(&after);
        check(before.total.allocations == after.total.allocations);
        normal.reset();
        check(!wn.expired() && api.idLive(n.id));
        alias.reset();
        hot.reset();
        check(
            wn.expired() && wh.expired() && api.idLive(n.id) &&
            api.idLive(h.id)
        );
        sample("actual-controls-weak-only-object-destroyed-block-live"
        );
        api.enable(0);
        check(!api.reset()); // Weak blocks cannot be erased by reset.
        api.enable(1);
        wn.reset();
        check(!api.idLive(n.id) && api.idLive(h.id));
        wh.reset();
        check(!api.idLive(h.id));
    }
    end("actual-controls-final-weak-free");
}
void completion()
{
    if (!begin(3))
        return;
    {
        auto control = std::make_shared<HotControl>();
        api.tag(4);
        service::lobby::LobbyAuthority::IngressCompletion
            first = HotFunction{
                service::lobby::HotCaptureLease{control},
                {},
                {},
                {}};
        check(control->physicalCaptures.load() == 1);
        const auto* f = first.target<HotFunction>();
        const auto one = allocation(
            "actualHotFunctor-original",
            f,
            sizeof(HotFunction)
        );
        check(one.requested == sizeof(HotFunction) && one.tag == 4);
        auto copy = first;
        const auto two = allocation(
            "actualHotFunctor-copy",
            copy.target<HotFunction>(),
            sizeof(HotFunction)
        );
        check(
            two.requested == sizeof(HotFunction) &&
            two.id != one.id && two.tag == 4
        );
        check(control->physicalCaptures.load() == 2);
        ArenaProbeSnapshot before{}, after{};
        api.snapshot(&before);
        auto moved = std::move(copy);
        api.snapshot(&after);
        check(
            !copy &&
            before.total.allocations == after.total.allocations &&
            moved.target<HotFunction>() != nullptr
        );
        const auto three = allocation(
            "actualHotFunctor-move-same-allocation",
            moved.target<HotFunction>(),
            sizeof(HotFunction)
        );
        check(
            three.id == two.id &&
            control->physicalCaptures.load() == 2
        );
        watch(
            "actualHotFunctor-first-dtor-before-free",
            one,
            &control->physicalCaptures,
            1
        );
        first = {};
        check(!api.idLive(one.id) && api.idLive(two.id));
        watch(
            "actualHotFunctor-capture-zero-before-free",
            two,
            &control->physicalCaptures,
            0
        );
        moved = {};
        check(
            !api.idLive(two.id) &&
            control->physicalCaptures.load() == 0
        );
        sample("actualHotFunctor-physical-blocks-freed");
    }
    end("actualHotFunctor-and-control-freed");
}
void commands()
{
    if (!begin(5))
        return;
    {
        auto normal = std::make_shared<NormalControl>();
        using Command = ServiceState::NormalCommand;
        normal->pending.store(true);
        api.tag(6);
        auto status = std::make_unique<Command>(
            normal,
            Command::Kind::Status,
            std::nullopt,
            service::lobby::LobbyService::Completion<
                service::lobby::NormalAckStatus>{}
        );
        const auto s = allocation(
            "actualNormalCommand-status",
            status.get(),
            sizeof(Command)
        );
        check(
            s.requested == sizeof(Command) && !status->manifest &&
            s.tag == 6
        );
        watch(
            "actualNormalCommand-status-credit-zero-before-free",
            s,
            &normal->pending,
            false
        );
        status.reset();
        check(!api.idLive(s.id) && !normal->pending.load());
        normal->pending.store(true);
        auto arm = std::make_unique<Command>(
            normal,
            Command::Kind::Arm,
            service::lobby::NormalAckManifest{},
            service::lobby::LobbyService::Completion<
                service::lobby::NormalAckStatus>{}
        );
        const auto a = allocation(
            "actualNormalCommand-arm-inline-manifest",
            arm.get(),
            sizeof(Command)
        );
        check(
            a.requested == s.requested && arm->manifest.has_value() &&
            a.tag == 6
        );
        watch(
            "actualNormalCommand-arm-credit-zero-before-free",
            a,
            &normal->pending,
            false
        );
        arm.reset();
        check(!api.idLive(a.id) && !normal->pending.load());
    }
    end("actualNormalCommands-and-control-freed");
}
bool load()
{
#define LOAD(field, name)                                            \
    api.field = reinterpret_cast<decltype(api.field)>(               \
        ::dlsym(RTLD_DEFAULT, name)                                  \
    )
    LOAD(reset, "arena_probe_reset");
    LOAD(enable, "arena_probe_enable");
    LOAD(tag, "arena_probe_tag");
    LOAD(snapshot, "arena_probe_snapshot");
    LOAD(containing, "arena_probe_containing");
    LOAD(idLive, "arena_probe_id_live");
#undef LOAD
    return api.reset && api.enable && api.tag && api.snapshot &&
           api.containing && api.idLive;
}
void output()
{
    Dl_info tracer{}, protobuf{};
    const auto symbol = ::dlsym(
        RTLD_DEFAULT,
        "_ZN6google8protobuf23ShutdownProtobufLibraryEv"
    );
    check(
        ::dladdr(reinterpret_cast<void*>(api.reset), &tracer) &&
        tracer.dli_fname
    );
    check(
        symbol && ::dladdr(symbol, &protobuf) && protobuf.dli_fname
    );
    std::printf(
        "{\"tracer_dso\":\"%s\",\"protobuf_dso\":\"%s\"}\n",
        tracer.dli_fname ? tracer.dli_fname : "MISSING",
        protobuf.dli_fname ? protobuf.dli_fname : "MISSING"
    );
    std::printf(
        "{\"scope\":\"unscored actual-type units "
        "only\",\"failures\":%u,\"baseline_guarded_Q\":null,"
        "\"combined_2MiB_verdict\":null}\n",
        failures
    );
    for (std::size_t i = 0; i < geometryCount; ++i)
        std::printf(
            "{\"geometry\":\"%s\",\"sizeof_or_capacity\":%zu,"
            "\"alignof\":%zu}\n",
            geometries[i].name,
            geometries[i].size,
            geometries[i].alignment
        );
    for (std::size_t i = 0; i < unitCount; ++i)
    {
        const auto& u = units[i];
        std::printf(
            "{\"unit\":\"%s\",\"epoch\":%llu,\"id\":%llu,"
            "\"requested\":%llu,\"usable\":%llu,\"tag\":%u,\"object_"
            "offset\":%zu,\"object_size\":%zu}\n",
            u.name,
            (unsigned long long)u.epoch,
            (unsigned long long)u.value.id,
            (unsigned long long)u.value.requested,
            (unsigned long long)u.value.usable,
            u.value.tag,
            u.offset,
            u.objectSize
        );
    }
    for (std::size_t i = 0; i < watchCount; ++i)
        std::printf(
            "{\"delete_witness\":\"%s\",\"epoch\":%llu,\"id\":%llu,"
            "\"observed\":%s,\"actual_block_live_after_actual_dtor\":"
            "%s,\"expected_credit\":%llu,\"actual_credit_at_delete\":"
            "%llu}\n",
            watches[i].name,
            (unsigned long long)watches[i].epoch,
            (unsigned long long)watches[i].value.id,
            watches[i].observed ? "true" : "false",
            watches[i].beforeFree ? "true" : "false",
            (unsigned long long)watches[i].expected,
            (unsigned long long)watches[i].observedCredit
        );
    for (std::size_t i = 0; i < rowCount; ++i)
    {
        const auto& r = rows[i];
        std::printf(
            "{\"phase\":\"%s\",\"epoch\":%llu,\"flags\":%llu,"
            "\"requested_live\":%llu,\"usable_live\":%llu,"
            "\"requested_peak\":%llu,\"usable_peak\":%llu,\"live_"
            "allocations\":%llu}\n",
            r.name,
            (unsigned long long)r.epoch,
            (unsigned long long)r.snapshot.flags,
            (unsigned long long)r.snapshot.total.requested_live,
            (unsigned long long)r.snapshot.total.usable_live,
            (unsigned long long)r.snapshot.total.requested_peak,
            (unsigned long long)r.snapshot.total.usable_peak,
            (unsigned long long)r.snapshot.total.count_live
        );
    }
}
} // namespace day35_geometry
// Unit-only delete gateway observes actual production destructors
// before forwarding to the unchanged qualified libc interposer's free
// barrier.
void operator delete(void* p) noexcept
{
    day35_geometry::release(p);
}
void operator delete(void* p, std::size_t) noexcept
{
    day35_geometry::release(p);
}
int main()
{
    using namespace day35_geometry;
    if (!load())
        return 2;
    ArenaProbeSnapshot bootstrap{};
    api.snapshot(&bootstrap);
    check(
        bootstrap.version == 1 && !bootstrap.enabled &&
        !bootstrap.flags &&
        bootstrap.registry_capacity == ARENA_PROBE_RECORDS
    );
    try
    {
        type(
            "actualNormalControl",
            sizeof(NormalControl),
            alignof(NormalControl)
        );
        type(
            "actualHotControl",
            sizeof(HotControl),
            alignof(HotControl)
        );
        type(
            "actualHotIngressCompletion",
            sizeof(HotFunction),
            alignof(HotFunction)
        );
        type(
            "actualNormalCommand",
            sizeof(ServiceState::NormalCommand),
            alignof(ServiceState::NormalCommand)
        );
        type(
            "actualIngressStdFunction",
            sizeof(service::lobby::LobbyAuthority::IngressCompletion),
            alignof(service::lobby::LobbyAuthority::IngressCompletion)
        );
        capacity(
            "local-libstd-function-SBO-bytes",
            std::_Function_base::_M_max_size
        );
        controls();
        completion();
        commands();
        nativeGeometry();
        for (std::size_t i = 0; i < watchCount; ++i)
            check(watches[i].observed);
    }
    catch (...)
    {
        api.enable(0);
        ++failures;
    }
    api.enable(0);
    output();
    return failures ? 1 : 0;
}
