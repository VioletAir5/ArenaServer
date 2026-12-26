/** Cache-only unscored interposition positive controls and parser
 * geometry. No socket, service, test clock, PG, formal workload or
 * acceptance verdict.
 */
#include <dlfcn.h>
#include <malloc.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <limits>
#include <memory>
#include <new>
#include <string>
#include <utility>

#include <google/protobuf/arena.h>
#include <google/protobuf/dynamic_message.h>
#include <google/protobuf/stubs/common.h>

#include <gnu/libc-version.h>

#include "allocation_probe.h"
#include "envelope.pb.h"
#include "rpc.pb.h"

namespace
{
struct Api
{
    decltype(&arena_probe_reset) reset{};
    decltype(&arena_probe_enable) enable{};
    decltype(&arena_probe_tag) tag{};
    decltype(&arena_probe_snapshot) snapshot{};
    decltype(&arena_probe_containing) containing{};
    decltype(&arena_probe_id_live) idLive{};
} api;
struct Row
{
    const char* label{};
    ArenaProbeSnapshot value{};
};
std::array<Row, 40> rows{};
std::size_t rowCount = 0;
unsigned failures = 0;
void check(bool result)
{
    if (!result)
        ++failures;
}
template <class F> F symbol(const char* name)
{
    return reinterpret_cast<F>(::dlsym(RTLD_DEFAULT, name));
}
bool load()
{
    api.reset = symbol<decltype(api.reset)>("arena_probe_reset");
    api.enable = symbol<decltype(api.enable)>("arena_probe_enable");
    api.tag = symbol<decltype(api.tag)>("arena_probe_tag");
    api.snapshot = symbol<decltype(api.snapshot)>(
        "arena_probe_snapshot"
    );
    api.containing = symbol<decltype(api.containing)>(
        "arena_probe_containing"
    );
    api.idLive = symbol<decltype(api.idLive)>("arena_probe_id_live");
    return api.reset && api.enable && api.tag && api.snapshot &&
           api.containing && api.idLive;
}
void sample(const char* label)
{
    if (rowCount == rows.size())
    {
        ++failures;
        return;
    }
    rows[rowCount].label = label;
    api.snapshot(&rows[rowCount++].value);
}
bool begin(unsigned tag)
{
    if (!api.reset())
    {
        ++failures;
        return false;
    }
    api.tag(tag);
    api.enable(1);
    return true;
}
void end(const char* label)
{
    api.enable(0);
    sample(label);
    const auto& v = rows[rowCount - 1].value;
    check(
        v.flags == 0 && v.total.count_live == 0 &&
        v.total.usable_live == 0 && v.total.requested_live == 0
    );
}
ArenaProbeAllocation tracked(void* p, std::size_t minimum)
{
    if (!p)
    {
        ++failures;
        throw std::bad_alloc{};
    }
    ArenaProbeAllocation result{};
    check(p && api.containing(p, &result));
    check(
        result.usable >= minimum &&
        result.usable ==
            ::malloc_usable_size(reinterpret_cast<void*>(result.base))
    );
    return result;
}
void basicAllocations()
{
    if (!begin(1))
        return;
    using New = void* (*)(std::size_t);
    New volatile scalar = static_cast<New>(::operator new),
                 array = static_cast<New>(::operator new[]);
    auto p = scalar(64);
    auto r = tracked(p, 64);
    ::operator delete(p);
    check(!api.idLive(r.id));
    p = array(97);
    r = tracked(p, 97);
    ::operator delete[](p);
    check(!api.idLive(r.id));
    p = scalar(80);
    r = tracked(p, 80);
    ::operator delete (p, std::size_t{80});
    check(!api.idLive(r.id));
    p = array(96);
    r = tracked(p, 96);
    ::operator delete[](p, std::size_t{96});
    check(!api.idLive(r.id));
    using Nt = void* (*)(std::size_t, const std::nothrow_t&) noexcept;
    Nt volatile nothrow = static_cast<Nt>(::operator new),
                nothrowArray = static_cast<Nt>(::operator new[]);
    p = nothrow(81, std::nothrow);
    r = tracked(p, 81);
    ::operator delete(p, std::nothrow);
    check(!api.idLive(r.id));
    p = nothrowArray(83, std::nothrow);
    r = tracked(p, 83);
    ::operator delete[](p, std::nothrow);
    check(!api.idLive(r.id));
    using Al = void* (*)(std::size_t, std::align_val_t);
    Al volatile aligned = static_cast<Al>(::operator new),
                alignedArray = static_cast<Al>(::operator new[]);
    p = aligned(128, std::align_val_t{64});
    r = tracked(p, 128);
    ::operator delete (p, std::size_t{128}, std::align_val_t{64});
    check(!api.idLive(r.id));
    p = alignedArray(192, std::align_val_t{64});
    r = tracked(p, 192);
    ::operator delete[](p, std::align_val_t{64});
    check(!api.idLive(r.id));
    p = aligned(128, std::align_val_t{64});
    r = tracked(p, 128);
    ::operator delete (p, std::align_val_t{64});
    check(!api.idLive(r.id));
    p = alignedArray(192, std::align_val_t{64});
    r = tracked(p, 192);
    ::operator delete[](p, std::size_t{192}, std::align_val_t{64});
    check(!api.idLive(r.id));
    using An =
        void* (*)(std::size_t, std::align_val_t, const std::nothrow_t&) noexcept;
    An volatile alignedNothrow = static_cast<An>(::operator new),
                alignedNothrowArray = static_cast<An>(::operator new[]
                );
    p = alignedNothrow(128, std::align_val_t{64}, std::nothrow);
    r = tracked(p, 128);
    ::operator delete (p, std::align_val_t{64}, std::nothrow);
    check(!api.idLive(r.id));
    p = alignedNothrowArray(128, std::align_val_t{64}, std::nothrow);
    r = tracked(p, 128);
    ::operator delete[](p, std::align_val_t{64}, std::nothrow);
    check(!api.idLive(r.id));
    auto mallocCall = static_cast<void* (*)(std::size_t)>(&std::malloc
    );
    decltype(mallocCall) volatile allocate = mallocCall;
    p = allocate(48);
    r = tracked(p, 48);
    std::memset(p, 0x5a, 48);
    auto reallocCall = static_cast<void* (*)(void*, std::size_t)>(
        &std::realloc
    );
    decltype(reallocCall) volatile resize = reallocCall;
    p = resize(p, 8192);
    r = tracked(p, 8192);
    check(static_cast<unsigned char*>(p)[0] == 0x5a);
    volatile std::size_t
        impossible = std::numeric_limits<std::size_t>::max();
    errno = 0;
    void* failed = resize(p, impossible);
    check(!failed && errno == ENOMEM && api.idLive(r.id));
    // The original initialized prefix survives the failed real
    // realloc.
    for (std::size_t i = 0; i < 48; ++i)
        check(static_cast<unsigned char*>(p)[i] == 0x5a);
    check(!resize(p, 0) && !api.idLive(r.id));
    auto
        callocCall = static_cast<void* (*)(std::size_t, std::size_t)>(
            &std::calloc
        );
    decltype(callocCall) volatile zeroed = callocCall;
    p = zeroed(8, 16);
    r = tracked(p, 128);
    check(static_cast<unsigned char*>(p)[127] == 0);
    std::free(p);
    check(!api.idLive(r.id));
    errno = 0;
    check(!zeroed(impossible, 2) && errno == ENOMEM);
    p = nullptr;
    check(::posix_memalign(&p, 64, 128) == 0);
    r = tracked(p, 128);
    std::free(p);
    check(!api.idLive(r.id));
    auto alignedCall = static_cast<
        void* (*)(std::size_t, std::size_t)>(&std::aligned_alloc);
    decltype(alignedCall) volatile allocateAligned = alignedCall;
    p = allocateAligned(64, 128);
    r = tracked(p, 128);
    std::free(p);
    check(!api.idLive(r.id));
    p = ::memalign(64, 129);
    r = tracked(p, 129);
    std::free(p);
    check(!api.idLive(r.id));
    p = ::valloc(77);
    r = tracked(p, 77);
    std::free(p);
    check(!api.idLive(r.id));
    p = ::pvalloc(77);
    r = tracked(p, 77);
    std::free(p);
    check(!api.idLive(r.id));
    using ReallocArray = void* (*)(void*, std::size_t, std::size_t);
    ReallocArray volatile resizeArray = &::reallocarray;
    p = resizeArray(nullptr, 8, 16);
    r = tracked(p, 128);
    check(r.requested == 128 && r.tag == 1 && api.idLive(r.id));
    std::memset(p, 0x5a, 128);
    const auto priorArrayId = r.id;
    p = resizeArray(p, 32, 16);
    r = tracked(p, 512);
    // A successful resize gets a fresh tracked ID even if libc grows
    // in place.
    check(
        r.requested == 512 && r.tag == 1 && r.id != priorArrayId &&
        !api.idLive(priorArrayId) && api.idLive(r.id)
    );
    for (std::size_t i = 0; i < 128; ++i)
        check(static_cast<unsigned char*>(p)[i] == 0x5a);
    std::free(p);
    check(!api.idLive(r.id));
    p = allocate(64);
    r = tracked(p, 64);
    errno = 0;
    check(
        !resizeArray(p, impossible, 2) && errno == ENOMEM &&
        api.idLive(r.id)
    );
    std::free(p);
    check(!api.idLive(r.id));
    end("allocator-entry-positive-controls");
    const auto& v = rows[rowCount - 1].value;
    for (unsigned i = 0; i < ARENA_PROBE_APIS; ++i)
        check(v.total.calls[i] > 0);
}
void slackAndAliases()
{
    if (!begin(1))
        return;
    {
        std::string value;
        value.reserve(4096);
        value.resize(1);
        const auto r = tracked(value.data(), 4097);
        check(r.usable > value.size());
        sample("string-reserve-slack-live");
    }
    end("string-reserve-slack-freed");
    if (!begin(1))
        return;
    std::weak_ptr<std::array<std::byte, 64>> weak;
    auto strong = std::make_shared<std::array<std::byte, 64>>();
    weak = strong;
    const auto r = tracked(strong.get(), 64);
    auto alias = std::shared_ptr<const std::byte>(
        strong,
        strong->data()
    );
    sample("one-coallocation-two-strong-aliases");
    strong.reset();
    alias.reset();
    check(weak.expired() && api.idLive(r.id));
    api.enable(0);
    check(!api.reset());
    sample("weak-only-still-physically-live");
    weak.reset();
    check(!api.idLive(r.id));
    end("last-weak-actually-freed");
}
struct Witness
{
    unsigned captures = 0, payloads = 0, bodies = 0;
    ArenaProbeSnapshot atCaptureZero{};
};
struct Lease
{
    Witness* w{};
    explicit Lease(Witness* value)
        : w(value)
    {
        ++w->captures;
    }
    Lease(const Lease& other)
        : w(other.w)
    {
        if (w)
            ++w->captures;
    }
    Lease(Lease&& other) noexcept
        : w(std::exchange(other.w, nullptr))
    {
    }
    ~Lease()
    {
        if (w && !--w->captures)
        {
            check(w->payloads == 0);
            api.snapshot(&w->atCaptureZero);
        }
    }
};
struct Payload
{
    Witness* w{};
    explicit Payload(Witness* value)
        : w(value)
    {
        ++w->payloads;
    }
    Payload(const Payload& other)
        : w(other.w)
    {
        if (w)
            ++w->payloads;
    }
    Payload(Payload&& other) noexcept
        : w(std::exchange(other.w, nullptr))
    {
    }
    ~Payload()
    {
        if (w)
            --w->payloads;
    }
};
struct Completion
{
    Lease first;
    Payload payload;
    std::array<std::byte, 64> forceHeap{};
    void operator()()
    {
        ++first.w->bodies;
    }
};
void captureTail()
{
    if (!begin(1))
        return;
    Witness witness;
    {
        std::function<void()> completion = Completion{
            Lease{&witness},
            Payload{&witness},
            {}};
        completion();
        check(witness.bodies == 1 && witness.captures > 0);
        sample("callback-body-done-capture-live");
        completion = {};
        check(
            witness.captures == 0 && witness.payloads == 0 &&
            witness.atCaptureZero.total.count_live > 0
        );
        if (rowCount < rows.size())
            rows[rowCount++] = {
                "credit-zero-before-functor-block-free",
                witness.atCaptureZero};
        else
            ++failures;
    }
    end("functor-block-actually-freed");
}
void arenaPositive()
{
    if (!begin(1))
        return;
    {
        google::protobuf::Arena arena;
        void* p = google::protobuf::Arena::CreateArray<char>(
            &arena,
            8192
        );
        const auto record = tracked(p, 8192);
        check(record.tag == 1 && arena.SpaceAllocated() >= 8192);
        sample("actual-libprotobuf-dso-arena-live");
    }
    end("actual-libprotobuf-dso-arena-freed");
}
void dynamicDsoPositive()
{
    // Reflection metadata is initialized outside the measurement.
    // This is only an interposition positive control, never the real
    // observer budget.
    const auto* descriptor = arena::rpc::Request::descriptor();
    if (!begin(1))
        return;
    {
        google::protobuf::DynamicMessageFactory factory;
        factory.SetDelegateToGeneratedFactory(false);
        // GetPrototype's body and the dynamic message's virtual New
        // are in the actual DSO, unlike header-inline Arena helpers.
        const auto* prototype = factory.GetPrototype(descriptor);
        check(prototype != nullptr);
        if (!prototype)
            throw std::bad_alloc{};
        std::unique_ptr<google::protobuf::Message> message(
            prototype->New()
        );
        const auto allocation = tracked(message.get(), 1);
        check(
            allocation.tag == 1 &&
            message->GetDescriptor() == descriptor
        );
        sample("noninline-libprotobuf-dso-dynamic-message-live");
    }
    end("noninline-libprotobuf-dso-dynamic-message-freed");
}
std::array<char, 17404> rpcWire(unsigned key)
{
    std::array<char, 17404> bytes{};
    for (std::size_t i = 0; i < bytes.size(); i += 2)
    {
        bytes[i] = static_cast<char>(key);
        bytes[i + 1] = 0;
    }
    return bytes;
}
void rawRequest(
    unsigned key,
    const char* live,
    const char* clear,
    const char* freed
)
{
    const auto bytes = rpcWire(key);
    if (!begin(2))
        return;
    {
        std::string raw(bytes.data(), bytes.size());
        api.tag(3);
        arena::rpc::Request request;
        check(
            request.ParseFromString(raw) &&
            request.ByteSizeLong() == raw.size()
        );
        if (key == 0x52)
            check(request.service_path_size() == 8702);
        sample(live);
        request.Clear();
        sample(clear);
    }
    end(freed);
}
std::array<char, 32768> hotWire()
{
    std::array<char, 32768> bytes{};
    std::size_t p = 0;
    const auto write = [&](std::uint64_t value)
    {
        while (value > 127)
        {
            bytes[p++] = static_cast<char>((value & 127) | 128);
            value >>= 7;
        }
        bytes[p++] = static_cast<char>(value);
    };
    write(8);
    write(128);
    write(32);
    write(51);
    write((51 << 3) | 2);
    write(32758);
    write(10);
    write(32754);
    for (unsigned i = 0; i < 16377; ++i)
    {
        bytes[p++] = 0x2a;
        bytes[p++] = 0;
    }
    check(p == bytes.size());
    return bytes;
}
void hotAndOverlap()
{
    const auto hot = hotWire();
    const auto rpc = rpcWire(0x7a);
    if (!begin(4))
        return;
    {
        arena::protocol::Envelope decoded;
        check(decoded.ParseFromArray(
            hot.data(),
            static_cast<int>(hot.size())
        ));
        check(
            decoded.has_room_input_response() &&
            decoded.room_input_response().state().players_size() ==
                16377
        );
        sample("actual-hot-envelope-32768-empty-players-retained");
        {
            api.tag(2);
            std::string raw(rpc.data(), rpc.size());
            api.tag(3);
            arena::rpc::Request request;
            check(request.ParseFromString(raw));
            sample("hot-retained-plus-new-private-raw-and-decoded");
        }
        sample("hot-retained-after-private-request-freed");
        api.tag(4);
        decoded.Clear();
        sample("hot-envelope-after-Clear");
    }
    end("hot-and-private-parser-storage-freed");
}
void output()
{
    Dl_info library{};
    const auto actual = ::dlsym(
        RTLD_DEFAULT,
        "_ZN6google8protobuf23ShutdownProtobufLibraryEv"
    );
    check(
        actual && ::dladdr(actual, &library) && library.dli_fname &&
        std::strstr(library.dli_fname, "libprotobuf.so")
    );
    Dl_info interposer{};
    check(
        ::dladdr(
            reinterpret_cast<const void*>(api.reset),
            &interposer
        ) &&
        interposer.dli_fname
    );
    std::printf(
        "{\"scope\":\"unscored allocator/DSO/parser diagnostics "
        "only; no combined2MiB/RSS "
        "verdict\",\"glibc\":\"%s\",\"protobuf_dso\":\"%s\","
        "\"interposer_dso\":\"%s\",\"failures\":%u}\n",
        gnu_get_libc_version(),
        library.dli_fname ? library.dli_fname : "MISSING",
        interposer.dli_fname ? interposer.dli_fname : "MISSING",
        failures
    );
    for (std::size_t i = 0; i < rowCount; ++i)
    {
        const auto& r = rows[i];
        const auto& t = r.value.total;
        std::printf(
            "{\"phase\":\"%s\",\"flags\":%llu,\"probe_registry_bss_"
            "excluded\":%llu,\"requested_live\":%llu,\"usable_live\":"
            "%llu,\"provisional_chunk_live_UNPROVEN\":%llu,\"live_"
            "allocations\":%llu,\"requested_peak\":%llu,\"usable_"
            "peak\":%llu,\"realloc_overlap_usable_CONSERVATIVE\":%"
            "llu,\"allocations\":%llu,\"frees\":%llu,\"api_calls\":[",
            r.label,
            (unsigned long long)r.value.flags,
            (unsigned long long)r.value.registry_bytes,
            (unsigned long long)t.requested_live,
            (unsigned long long)t.usable_live,
            (unsigned long long)t.provisional_chunk_live,
            (unsigned long long)t.count_live,
            (unsigned long long)t.requested_peak,
            (unsigned long long)t.usable_peak,
            (unsigned long long)t.realloc_usable_overlap,
            (unsigned long long)t.allocations,
            (unsigned long long)t.frees
        );
        for (unsigned a = 0; a < ARENA_PROBE_APIS; ++a)
            std::printf(
                "%s%llu",
                a ? "," : "",
                (unsigned long long)t.calls[a]
            );
        std::fputs("],\"tags\":[", stdout);
        bool first = true;
        for (unsigned tag = 0; tag < ARENA_PROBE_TAGS; ++tag)
        {
            const auto& value = r.value.tags[tag];
            if (!value.allocations)
                continue;
            std::printf(
                "%s{\"tag\":%u,\"usable_live\":%llu,\"usable_peak\":%"
                "llu}",
                first ? "" : ",",
                tag,
                (unsigned long long)value.usable_live,
                (unsigned long long)value.usable_peak
            );
            first = false;
        }
        std::fputs("]}\n", stdout);
    }
}
} // namespace
int main(int argc, char**)
{
    if (argc != 1 || !load())
    {
        std::fputs(
            "exact cache interposer must be preloaded; no workload "
            "arguments\n",
            stderr
        );
        return 64;
    }
    try
    {
        basicAllocations();
        slackAndAliases();
        captureTail();
        arenaPositive();
        dynamicDsoPositive();
        rawRequest(
            0x52,
            "private17404-repeated-path-live",
            "private-path-after-Clear",
            "private-path-freed"
        );
        rawRequest(
            0x78,
            "private17404-unknown-varints-live",
            "unknown-varints-after-Clear",
            "unknown-varints-freed"
        );
        rawRequest(
            0x7a,
            "private17404-unknown-empty-strings-live",
            "unknown-strings-after-Clear",
            "unknown-strings-freed"
        );
        hotAndOverlap();
    }
    catch (...)
    {
        api.enable(0);
        ++failures;
        sample("unexpected-exception-invalidates-proof");
    }
    api.enable(0);
    output();
    return failures ? 1 : 0;
}
