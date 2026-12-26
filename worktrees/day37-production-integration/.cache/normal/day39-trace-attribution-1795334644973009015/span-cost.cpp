#include "tracing/Tracer.h"
#include "logging/UnixDatagramSink.h"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Samples = std::vector<long long>;
constexpr int trials = 3000;
constexpr int warmup = 128;

void check(bool condition) {
    if (!condition)
        std::abort();
}

long long nanos(Clock::time_point start, Clock::time_point end) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
}

void summarize(const char* name, Samples& samples, bool first = false) {
    std::sort(samples.begin(), samples.end());
    const auto at = [&](unsigned percent) {
        return samples[(samples.size() * percent + 99) / 100 - 1];
    };
    std::printf("%s  \"%s\": {\"samples\": %zu, \"p50_ns\": %lld, \"p95_ns\": %lld, "
                "\"p99_ns\": %lld, \"max_ns\": %lld}", first ? "" : ",\n", name,
                samples.size(), at(50), at(95), at(99), samples.back());
}
}

int main(int argc, char** argv) {
    using namespace arena::tracing;
    check(argc == 2 && std::strlen(argv[1]) < sizeof(sockaddr_un::sun_path));
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::strcpy(address.sun_path, argv[1]);
    const int receiver = ::socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    check(receiver >= 0);
    check(::bind(receiver, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0);
    const timeval timeout{0, 50000};
    check(::setsockopt(receiver, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
    std::atomic<bool> finished{false};
    unsigned records = 0;
    std::thread reader([&] {
        cpu_set_t affinity;
        CPU_ZERO(&affinity);
        CPU_SET(14, &affinity);
        check(::pthread_setaffinity_np(::pthread_self(), sizeof(affinity), &affinity) == 0);
        char bytes[1024];
        for (;;) {
            const auto count = ::recv(receiver, bytes, sizeof(bytes), 0);
            if (count > 0) {
                check(bytes[0] == '{' && bytes[count - 1] == '\n');
                ++records;
            } else if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                if (finished.load())
                    return;
            } else
                check(count < 0 && errno == EINTR);
        }
    });
    cpu_set_t affinity;
    CPU_ZERO(&affinity);
    CPU_SET(0, &affinity);
    check(::pthread_setaffinity_np(::pthread_self(), sizeof(affinity), &affinity) == 0);

    Tracer gateway(Service::Gateway, arena::logging::unixDatagramWriter(argv[1]));
    Tracer lobby(Service::Lobby, arena::logging::unixDatagramWriter(argv[1]));
    Samples contextOnly, rootStart, parse, childStart, childFinish, rootFinish, combined;
    for (auto* samples : {&contextOnly, &rootStart, &parse, &childStart, &childFinish, &rootFinish, &combined})
        samples->reserve(trials);
    for (int iteration = -warmup; iteration < trials; ++iteration) {
        const auto t0 = Clock::now();
        const auto context = makeTraceParent(false);
        check(context.has_value());
        const auto decoded = parseTraceParent(context->view());
        check(decoded.has_value());
        const auto t1 = Clock::now();
        auto root = gateway.start("gateway.settlement", SpanKind::Server);
        check(root.context().has_value());
        const auto t2 = Clock::now();
        const auto parent = parseTraceParent(root.context()->view());
        check(parent.has_value());
        const auto t3 = Clock::now();
        auto child = lobby.start("lobby.execute", SpanKind::Server, &*parent);
        check(child.context().has_value());
        const auto t4 = Clock::now();
        child.finish(false);
        const auto t5 = Clock::now();
        root.finish(false);
        const auto t6 = Clock::now();

        const auto childContext = child.context();
        check(childContext && childContext->traceId() == parent->traceId());
        if (iteration >= 0) {
            contextOnly.push_back(nanos(t0, t1));
            rootStart.push_back(nanos(t1, t2));
            parse.push_back(nanos(t2, t3));
            childStart.push_back(nanos(t3, t4));
            childFinish.push_back(nanos(t4, t5));
            rootFinish.push_back(nanos(t5, t6));
            combined.push_back(nanos(t1, t6));
        }
        std::this_thread::sleep_for(500us);
    }
    finished.store(true);
    reader.join();
    ::close(receiver);
    check(::unlink(argv[1]) == 0);
    const auto gw = gateway.stats();
    const auto lb = lobby.stats();
    check(gw.started == trials + warmup && lb.started == trials + warmup);
    check(gw.exported + lb.exported == records);
    check(gw.exported + gw.dropped == gw.started && lb.exported + lb.dropped == lb.started);
    std::printf("{\n");
    summarize("context_only_generate_and_parse", contextOnly, true);
    summarize("gateway_span_start", rootStart);
    summarize("wire_context_parse", parse);
    summarize("lobby_span_start", childStart);
    summarize("lobby_span_finish", childFinish);
    summarize("gateway_span_finish", rootFinish);
    summarize("full_two_span_sequence", combined);
    std::printf(",\n  \"writer_records_received\": %u,\n  \"writer_records_dropped\": %llu\n}\n",
                records, static_cast<unsigned long long>(gw.dropped + lb.dropped));
}
