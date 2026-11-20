#include "support/PublicHotProducer.h"

#include <arpa/inet.h>
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

namespace
{
namespace hot = service::test::public_hot;
using namespace std::chrono_literals;
std::atomic<bool> interruptSend{false};
std::int64_t now()
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch()
    )
        .count();
}
void put(
    std::span<std::byte> bytes,
    std::size_t offset,
    std::size_t size,
    std::uint64_t value
)
{
    for (auto i = size; i; --i)
    {
        bytes[offset + i - 1] = std::byte(value & 255);
        value >>= 8;
    }
}
std::uint64_t
get(std::span<const std::byte> bytes,
    std::size_t offset,
    std::size_t size)
{
    std::uint64_t value = 0;
    for (auto b : bytes.subspan(offset, size))
        value = (value << 8) | std::to_integer<unsigned>(b);
    return value;
}
hot::Go go()
{
    hot::Go g;
    g.nonce.fill(std::byte{1});
    g.sourcePin.fill(std::byte{2});
    g.bootId.fill(std::byte{3});
    g.controllerPid = 10;
    g.controllerBirth = 20;
    g.lobbyPid = 30;
    g.lobbyBirth = 40;
    g.producerPid = 50;
    g.producerBirth = 60;
    g.startNanos = 1'000'000'000;
    g.endNanos = 61'000'000'000;
    g.endpoint = {0x7f000001, 0x7f000001, 30000, 40000};
    g.reply = {7, 9, {{{10, 11, 12}, {20, 21, 22}}}, 1000};
    return g;
}
std::uint64_t selfBirth()
{
    std::ifstream input("/proc/self/stat");
    std::string text;
    std::getline(input, text);
    text.erase(0, text.rfind(')') + 2);
    for (unsigned field = 3; field < 22; ++field)
        text.erase(0, text.find(' ') + 1);
    return std::stoull(text);
}
std::size_t fdCount()
{
    DIR* directory = ::opendir("/proc/self/fd");
    if (!directory)
        return 0;
    std::size_t count = 0;
    while (auto* entry = ::readdir(directory))
        if (entry->d_name[0] != '.')
            ++count;
    ::closedir(directory);
    return count;
}
bool transfer(int fd, std::span<std::byte> bytes, bool writing)
{
    std::size_t offset = 0;
    const auto until = std::chrono::steady_clock::now() + 3s;
    while (offset < bytes.size() &&
           std::chrono::steady_clock::now() < until)
    {
        pollfd ready{
            fd,
            static_cast<short>(writing ? POLLOUT : POLLIN),
            0};
        const auto n = ::poll(&ready, 1, 10);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            continue;
        const auto amount = writing ? ::send(
                                          fd,
                                          bytes.data() + offset,
                                          bytes.size() - offset,
                                          MSG_NOSIGNAL | MSG_DONTWAIT
                                      )
                                    : ::recv(
                                          fd,
                                          bytes.data() + offset,
                                          bytes.size() - offset,
                                          MSG_DONTWAIT
                                      );
        if (amount > 0)
            offset += static_cast<std::size_t>(amount);
        else if (amount < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK))
            continue;
        else
            return false;
    }
    return offset == bytes.size();
}
struct OwnedPair
{
    int tcp{-1}, peer{-1}, parentControl{-1}, childControl{-1};
    pid_t child{-1};
    ~OwnedPair()
    {
        for (int* fd : {&tcp, &peer, &parentControl, &childControl})
            if (*fd >= 0)
                ::close(std::exchange(*fd, -1));
        if (child > 0)
        {
            const auto until = std::chrono::steady_clock::now() + 3s;
            int status = 0;
            while (std::chrono::steady_clock::now() < until)
            {
                const auto reaped = ::waitpid(
                    child,
                    &status,
                    WNOHANG
                );
                if (reaped == child)
                {
                    EXPECT_TRUE(WIFEXITED(status))
                        << "owned producer terminated by signal";
                    child = -1;
                    break;
                }
                if (reaped < 0 && errno == ECHILD)
                {
                    ADD_FAILURE()
                        << "producer was reaped outside its owner";
                    child = -1;
                    break;
                }
                std::this_thread::sleep_for(1ms);
            }
            if (child > 0)
            {
                ::kill(child, SIGKILL);
                while (::waitpid(child, &status, 0) < 0 &&
                       errno == EINTR)
                {
                };
                ADD_FAILURE()
                    << "owned producer child exceeded cleanup bound";
            }
        }
    }
    bool create()
    {
        const auto listener = ::socket(
            AF_INET,
            SOCK_STREAM | SOCK_CLOEXEC,
            0
        );
        if (listener < 0)
            return false;
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        socklen_t size = sizeof(address);
        const bool
            listening = ::bind(
                            listener,
                            reinterpret_cast<sockaddr*>(&address),
                            size
                        ) == 0 &&
                        ::listen(listener, 1) == 0 &&
                        ::getsockname(
                            listener,
                            reinterpret_cast<sockaddr*>(&address),
                            &size
                        ) == 0;
        if (listening)
            tcp = ::socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (tcp >= 0 && ::connect(
                            tcp,
                            reinterpret_cast<sockaddr*>(&address),
                            size
                        ) == 0)
            peer = ::accept4(
                listener,
                nullptr,
                nullptr,
                SOCK_CLOEXEC
            );
        ::close(listener);
        if (tcp < 0 || peer < 0)
            return false;
        int pair[2];
        if (::socketpair(
                AF_UNIX,
                SOCK_STREAM | SOCK_CLOEXEC,
                0,
                pair
            ))
            return false;
        parentControl = pair[0];
        childControl = pair[1];
        return true;
    }
    bool start()
    {
        child = ::fork();
        if (child < 0)
            return false;
        if (!child)
        {
            ::close(parentControl);
            ::close(peer);
            const auto result = hot::runProducer(tcp, childControl);
            ::_exit(
                result.failure == hot::ProducerFailure::None ? 0 : 1
            );
        }
        ::close(std::exchange(childControl, -1));
        return true;
    }
    std::expected<hot::Takeover, hot::ProducerFailure> takeover()
    {
        std::array<std::byte, hot::takeoverBytes> bytes{};
        if (!transfer(parentControl, bytes, false))
            return std::unexpected(hot::ProducerFailure::Control);
        return hot::decodeTakeover(bytes);
    }
    hot::Go bind(const hot::Takeover& t)
    {
        auto g = go();
        g.bootId = t.bootId;
        g.producerPid = t.pid;
        g.producerBirth = t.birthTicks;
        g.controllerPid = ::getpid();
        g.controllerBirth = selfBirth();
        // Negative handshake tests have no production Lobby; the
        // current parent process provides a real birth identity
        // before their deliberate failure.
        g.lobbyPid = g.controllerPid;
        g.lobbyBirth = g.controllerBirth;
        g.endpoint = t.endpoint;
        g.startNanos = now() + 1'000'000'000;
        g.endNanos = g.startNanos + 60'000'000'000LL;
        return g;
    }
    std::expected<hot::ProducerResult, hot::ProducerFailure> result()
    {
        std::array<std::byte, hot::resultBytes> bytes{};
        if (!transfer(parentControl, bytes, false))
            return std::unexpected(hot::ProducerFailure::Control);
        return hot::decodeResult(bytes);
    }
};
} // namespace

extern "C" ssize_t __real_send(int, const void*, size_t, int);
extern "C" ssize_t
__wrap_send(int fd, const void* bytes, size_t size, int flags)
{
    if (interruptSend.exchange(false))
    {
        errno = EINTR;
        return -1;
    }
    return __real_send(fd, bytes, size, flags);
}

TEST(PublicHotProducerControl, GoHasStableIndependentByteOffsets)
{
    const auto g = go();
    const auto bytes = hot::encodeGo(g);
    EXPECT_EQ(get(bytes, 0, 4), 0x41524850u);
    EXPECT_EQ(get(bytes, 4, 2), 1);
    EXPECT_EQ(get(bytes, 6, 2), 2);
    EXPECT_EQ(get(bytes, 72, 8), 10);
    EXPECT_EQ(get(bytes, 96, 8), 40);
    EXPECT_EQ(get(bytes, 120, 8), 1'000'000'000u);
    EXPECT_EQ(get(bytes, 128, 8), 61'000'000'000ULL);
    EXPECT_EQ(get(bytes, 144, 2), 30000);
    EXPECT_EQ(get(bytes, 146, 2), 40000);
    EXPECT_EQ(get(bytes, 148, 8), 7);
    EXPECT_EQ(get(bytes, 180, 8), 12);
    EXPECT_EQ(get(bytes, 204, 8), 22);
    EXPECT_EQ(get(bytes, 212, 4), 1000);
    EXPECT_TRUE(std::all_of(
        bytes.begin() + 216,
        bytes.end(),
        [](auto b) { return b == std::byte{}; }
    ));
    const auto decoded = hot::decodeGo(bytes);
    ASSERT_TRUE(decoded);
    EXPECT_EQ(
        decoded->endNanos - decoded->startNanos,
        60'000'000'000LL
    );
}
TEST(
    PublicHotProducerControl,
    RejectsTruncatedExtendedOrNonzeroReservedControl
)
{
    const auto bytes = hot::encodeGo(go());
    for (std::size_t n = 0; n < bytes.size(); ++n)
        EXPECT_FALSE(hot::decodeGo(std::span(bytes).first(n)));
    std::array<std::byte, hot::goBytes + 1> extra{};
    std::copy(bytes.begin(), bytes.end(), extra.begin());
    EXPECT_FALSE(hot::decodeGo(extra));
    for (const auto offset : {0u, 4u, 6u, 216u, 255u})
    {
        auto bad = bytes;
        bad[offset] ^= std::byte{1};
        EXPECT_FALSE(hot::decodeGo(bad));
    }
}
TEST(
    PublicHotProducerControl,
    RejectsZeroBindingsInvalidMembershipAndRetimedWindows
)
{
    for (unsigned field = 0; field != 10; ++field)
    {
        auto g = go();
        switch (field)
        {
        case 0:
            g.nonce = {};
            break;
        case 1:
            g.sourcePin = {};
            break;
        case 2:
            g.bootId = {};
            break;
        case 3:
            g.producerBirth = 0;
            break;
        case 4:
            g.controllerBirth = 0;
            break;
        case 5:
            g.lobbyBirth = 0;
            break;
        case 6:
            g.endNanos++;
            break;
        case 7:
            g.reply.members[1] = g.reply.members[0];
            break;
        case 8:
            g.reply.positionLimit = 0;
            break;
        case 9:
            g.endpoint.peerAddress = 0x08080808;
            break;
        }
        EXPECT_FALSE(hot::decodeGo(hot::encodeGo(g)));
    }
    auto bytes = hot::encodeGo(go());
    put(bytes, 120, 8, UINT64_MAX);
    EXPECT_FALSE(hot::decodeGo(bytes));
}
TEST(
    PublicHotProducerControl,
    TakeoverBindsMonotonicEpochAndActualParentCredentials
)
{
    hot::Takeover t;
    t.pid = 10;
    t.birthTicks = 20;
    t.parentPid = 30;
    t.uid = t.parentUid = 1000;
    t.socketType = SOCK_STREAM;
    t.clockId = CLOCK_MONOTONIC;
    t.bootId.fill(std::byte{1});
    t.monotonicNanos = 42;
    t.endpoint = go().endpoint;
    const auto bytes = hot::encodeTakeover(t);
    EXPECT_EQ(get(bytes, 32, 8), 42);
    EXPECT_EQ(get(bytes, 72, 8), 30);
    ASSERT_TRUE(hot::decodeTakeover(bytes));
    for (const auto offset : {28u, 68u, 80u, 84u, 127u})
    {
        auto bad = bytes;
        bad[offset] ^= std::byte{1};
        EXPECT_FALSE(hot::decodeTakeover(bad));
    }
}
TEST(
    PublicHotProducerControl,
    ResultKeepsPublicErrorsSeparateFromInputOutcomes
)
{
    hot::ProducerResult r;
    r.binding = go();
    r.flags = 15;
    r.generated = r.enqueued = r.written = r.replies = 2;
    r.peakOutstanding = 2;
    r.inputResults[1] = 1;
    r.publicErrors[7] = 1;
    r.failure = hot::ProducerFailure::Capacity;
    r.samples[0] = {
        1,
        r.binding.startNanos,
        r.binding.startNanos + 3,
        r.binding.startNanos + 5};
    r.samples[1] = {
        2,
        r.binding.startNanos + 10000,
        r.binding.startNanos + 10003,
        r.binding.startNanos + 10005};
    const auto bytes = hot::encodeResult(r);
    EXPECT_EQ(get(bytes, 128, 8), 2);
    EXPECT_EQ(get(bytes, 296, 8), 1);
    EXPECT_EQ(get(bytes, 408, 8), 1);
    const auto decoded = hot::decodeResult(bytes);
    ASSERT_TRUE(decoded);
    EXPECT_EQ(decoded->inputResults[1], 1);
    EXPECT_EQ(decoded->publicErrors[7], 1);
    EXPECT_EQ(decoded->samples[0].before, r.samples[0].before);
    EXPECT_EQ(decoded->failure, hot::ProducerFailure::Capacity);
}
TEST(
    PublicHotProducerControl,
    ResultRejectsCounterCorruptionAndFalseCompletion
)
{
    hot::ProducerResult r;
    r.binding = go();
    r.flags = 15;
    r.failure = hot::ProducerFailure::Capacity;
    r.generated = r.enqueued = r.written = r.replies = 1;
    r.peakOutstanding = 1;
    r.inputResults[1] = 1;
    r.samples[0] = {
        1,
        r.binding.startNanos,
        r.binding.startNanos + 3,
        r.binding.startNanos + 5};
    auto bytes = hot::encodeResult(r);
    ASSERT_TRUE(hot::decodeResult(bytes));
    put(bytes, 152, 8, 2);
    EXPECT_FALSE(hot::decodeResult(bytes));
    bytes = hot::encodeResult(r);
    put(bytes, 120, 4, 2049);
    EXPECT_FALSE(hot::decodeResult(bytes));
    bytes = hot::encodeResult(r);
    put(bytes, 424, 1, 1);
    EXPECT_FALSE(hot::decodeResult(bytes));
    bytes = hot::encodeResult(r);
    put(bytes, 112, 4, 16);
    EXPECT_FALSE(hot::decodeResult(bytes));
}
TEST(
    PublicHotProducerControl,
    FirstLast64KeepExactOriginalDueAndFinalByteBrackets
)
{
    hot::ProducerResult r;
    r.binding = go();
    r.flags = 31;
    r.generated = r.enqueued = r.written = r.replies = 6'000'000;
    r.inputResults[1] = 6'000'000;
    r.peakOutstanding = hot::pendingLimit;
    for (std::size_t i = 0; i < r.samples.size(); ++i)
    {
        const auto sequence = static_cast<std::uint32_t>(
            i < 64 ? i + 1 : 6'000'000 - 127 + i
        );
        const auto due = r.binding.startNanos +
                         (sequence - 1) * 10'000LL;
        r.samples[i] = {sequence, due, due + 1, due + 2};
    }
    auto bytes = hot::encodeResult(r);
    const auto decoded = hot::decodeResult(bytes);
    ASSERT_TRUE(decoded);
    EXPECT_EQ(decoded->samples[63].sequence, 64);
    EXPECT_EQ(decoded->samples[64].sequence, 5'999'937);
    EXPECT_EQ(decoded->samples[127].sequence, 6'000'000);
    EXPECT_EQ(decoded->samples[127].due, r.binding.endNanos - 10'000);
    put(bytes, 512 + 127 * 32 + 8, 8, r.binding.endNanos);
    EXPECT_FALSE(hot::decodeResult(bytes));
}
TEST(
    PublicHotProducerControl,
    CompletePublicTransportMakesNoActualAhOfferClaim
)
{
    hot::ProducerResult r;
    r.binding = go();
    r.flags = 31;
    r.generated = r.enqueued = r.written = r.replies = 6'000'000;
    r.publicErrors[7] = 6'000'000;
    r.peakOutstanding = hot::pendingLimit;
    for (std::size_t i = 0; i < r.samples.size(); ++i)
    {
        const auto sequence = static_cast<std::uint32_t>(
            i < 64 ? i + 1 : 6'000'000 - 127 + i
        );
        const auto due = r.binding.startNanos +
                         (sequence - 1) * 10'000LL;
        r.samples[i] = {sequence, due, due + 1, due + 2};
    }
    const auto decoded = hot::decodeResult(hot::encodeResult(r));
    ASSERT_TRUE(decoded);
    EXPECT_EQ(decoded->publicErrors[7], 6'000'000);
    EXPECT_EQ(decoded->inputResults[1], 0);
    EXPECT_EQ(decoded->flags & 16, 16u);
    // This value has no AH count, WAL result or performance-pass
    // field.
}
TEST(
    PublicHotProducerQueue,
    PopDoesNotReleaseTheGlobalOutstandingCredit
)
{
    hot::OutstandingQueue queue;
    for (unsigned i = 1; i <= hot::pendingLimit; ++i)
        ASSERT_TRUE(queue.push({i, i * 10000}));
    hot::ScheduledInput input;
    for (unsigned i = 1; i <= hot::pendingLimit; ++i)
    {
        ASSERT_TRUE(queue.pop(input));
        ASSERT_EQ(input.sequence, i);
    }
    EXPECT_FALSE(queue.pop(input));
    EXPECT_EQ(queue.outstanding(), hot::pendingLimit);
    EXPECT_FALSE(queue.push({hot::pendingLimit + 1, 0}));
    ASSERT_TRUE(queue.complete());
    EXPECT_TRUE(queue.push({hot::pendingLimit + 1, 0}));
    EXPECT_EQ(queue.outstanding(), hot::pendingLimit);
    EXPECT_EQ(queue.peak(), hot::pendingLimit);
    queue.resetAfterClose();
    EXPECT_EQ(queue.outstanding(), 0);
    EXPECT_FALSE(queue.complete());
}
TEST(
    PublicHotProducerQueue, RetainsOneRpcDeadlineOfOutstandingCredits
)
{
    hot::OutstandingQueue queue;
    constexpr unsigned requestsPerDeadline = 100'000;
    for (unsigned sequence = 1; sequence <= requestsPerDeadline;
         ++sequence)
        ASSERT_TRUE(
            queue.push({sequence, sequence * hot::spacingNanos})
        );
    EXPECT_EQ(queue.outstanding(), requestsPerDeadline);
}
TEST(
    PublicHotProducerQueue,
    OnePacerAndOneIoOwnerPreserveAllQueueValues
)
{
    hot::OutstandingQueue queue;
    std::atomic<bool> bad{false}, stop{false};
    const auto until = std::chrono::steady_clock::now() + 3s;
    std::thread pacer(
        [&]
        {
            for (unsigned i = 1; i <= 100000 && !stop.load(); ++i)
            {
                while (!queue.push({i, i * 10000LL}))
                {
                    if (stop.load() ||
                        std::chrono::steady_clock::now() >= until)
                    {
                        bad = true;
                        stop = true;
                        return;
                    }
                    std::this_thread::yield();
                }
            }
        }
    );
    for (unsigned i = 1; i <= 100000; ++i)
    {
        hot::ScheduledInput input;
        while (!queue.pop(input))
        {
            if (stop.load() ||
                std::chrono::steady_clock::now() >= until)
            {
                bad = true;
                stop = true;
                break;
            }
            std::this_thread::yield();
        }
        if (stop.load())
            break;
        if (input.sequence != i || input.due != i * 10000LL ||
            !queue.complete())
            bad = true;
    }
    pacer.join();
    EXPECT_FALSE(bad);
    EXPECT_EQ(queue.outstanding(), 0);
    EXPECT_LE(queue.peak(), hot::pendingLimit);
}
TEST(
    PublicHotProducerSocket,
    WritePreservesOffsetOnEintrAndUsesNoSigpipe
)
{
    OwnedPair pair;
    ASSERT_TRUE(pair.create());
    const auto frame = hot::encodeInput(UINT64_MAX, UINT64_MAX, 1);
    ASSERT_TRUE(frame);
    interruptSend = true;
    const auto interrupted = hot::writeSome(
        pair.tcp,
        std::span(frame->bytes).first(frame->size)
    );
    EXPECT_EQ(interrupted.bytes, 0);
    EXPECT_EQ(interrupted.error, EINTR);
    EXPECT_LE(interrupted.before, interrupted.after);
    const auto written = hot::writeSome(
        pair.tcp,
        std::span(frame->bytes).first(frame->size)
    );
    ASSERT_EQ(written.bytes, frame->size);
    EXPECT_EQ(written.error, 0);
    std::array<std::byte, 64> received{};
    ASSERT_TRUE(transfer(
        pair.peer,
        std::span(received).first(frame->size),
        false
    ));
    EXPECT_TRUE(std::equal(
        received.begin(),
        received.begin() + frame->size,
        frame->bytes.begin()
    ));
    const int sockets[2] = {pair.parentControl, pair.childControl};
    ::close(std::exchange(pair.childControl, -1));
    const auto broken = hot::writeSome(
        sockets[0],
        std::span(frame->bytes).first(frame->size)
    );
    EXPECT_EQ(broken.bytes, 0);
    EXPECT_EQ(broken.error, EPIPE);
}
TEST(
    PublicHotProducerSocket,
    ActualPartialWritesAndEagainResumeWithoutByteLoss
)
{
    OwnedPair pair;
    ASSERT_TRUE(pair.create());
    const int small = 4096;
    ASSERT_EQ(
        ::setsockopt(
            pair.tcp,
            SOL_SOCKET,
            SO_SNDBUF,
            &small,
            sizeof(small)
        ),
        0
    );
    ASSERT_EQ(
        ::fcntl(
            pair.tcp,
            F_SETFL,
            ::fcntl(pair.tcp, F_GETFL) | O_NONBLOCK
        ),
        0
    );
    ASSERT_EQ(
        ::fcntl(
            pair.peer,
            F_SETFL,
            ::fcntl(pair.peer, F_GETFL) | O_NONBLOCK
        ),
        0
    );
    std::vector<std::byte> bytes(1024 * 1024);
    for (std::size_t i = 0; i < bytes.size(); ++i)
        bytes[i] = std::byte(i % 251);
    std::size_t offset = 0, read = 0;
    bool partial = false, full = false;
    while (offset < bytes.size())
    {
        const auto attempt = hot::writeSome(
            pair.tcp,
            std::span(bytes).subspan(offset)
        );
        if (attempt.error == EAGAIN || attempt.error == EWOULDBLOCK)
        {
            full = true;
            break;
        }
        ASSERT_EQ(attempt.error, 0);
        ASSERT_GT(attempt.bytes, 0);
        partial |= attempt.bytes < bytes.size() - offset;
        offset += attempt.bytes;
    }
    ASSERT_TRUE(partial);
    ASSERT_TRUE(full);
    const auto deadline = std::chrono::steady_clock::now() + 3s;
    std::array<std::byte, 16384> buffer{};
    while (read < bytes.size() &&
           std::chrono::steady_clock::now() < deadline)
    {
        if (offset < bytes.size())
        {
            const auto attempt = hot::writeSome(
                pair.tcp,
                std::span(bytes).subspan(offset)
            );
            if (attempt.error && attempt.error != EAGAIN &&
                attempt.error != EWOULDBLOCK &&
                attempt.error != EINTR)
                FAIL() << attempt.error;
            offset += attempt.bytes;
        }
        const auto count = ::recv(
            pair.peer,
            buffer.data(),
            buffer.size(),
            0
        );
        if (count > 0)
        {
            for (ssize_t i = 0; i < count; ++i)
                ASSERT_EQ(buffer[i], bytes[read + i]);
            read += count;
        }
        else if (count < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
            FAIL() << errno;
        std::this_thread::yield();
    }
    EXPECT_EQ(offset, bytes.size());
    EXPECT_EQ(read, bytes.size());
}
TEST(
    PublicHotProducerHandoff,
    ParentDuplicateCloseNeverShutsDownTheChildTransport
)
{
    const auto baseline = fdCount();
    {
        OwnedPair pair;
        ASSERT_TRUE(pair.create());
        ASSERT_TRUE(pair.start());
        const auto takeover = pair.takeover();
        ASSERT_TRUE(takeover);
        EXPECT_EQ(
            takeover->pid,
            static_cast<std::uint64_t>(pair.child)
        );
        EXPECT_EQ(
            takeover->parentPid,
            static_cast<std::uint64_t>(::getpid())
        );
        ::close(std::exchange(pair.tcp, -1));
        std::byte byte{};
        EXPECT_EQ(::recv(pair.peer, &byte, 1, MSG_DONTWAIT), -1);
        EXPECT_EQ(errno, EAGAIN);
        auto binding = pair.bind(*takeover);
        binding.startNanos = now() - 1;
        binding.endNanos = binding.startNanos + 60'000'000'000LL;
        auto bytes = hot::encodeGo(binding);
        ASSERT_TRUE(transfer(pair.parentControl, bytes, true));
        const auto result = pair.result();
        ASSERT_TRUE(result);
        EXPECT_EQ(result->failure, hot::ProducerFailure::LateGo);
        EXPECT_EQ(result->generated, 0);
        EXPECT_EQ(result->flags & 12, 12u);
        pollfd closed{pair.peer, POLLIN, 0};
        ASSERT_GT(::poll(&closed, 1, 1000), 0);
        EXPECT_EQ(::recv(pair.peer, &byte, 1, 0), 0);
    }
    EXPECT_EQ(fdCount(), baseline);
}
TEST(
    PublicHotProducerHandoff,
    RejectsChangedChildBirthWithoutSendingAnyInput
)
{
    OwnedPair pair;
    ASSERT_TRUE(pair.create());
    ASSERT_TRUE(pair.start());
    const auto takeover = pair.takeover();
    ASSERT_TRUE(takeover);
    auto binding = pair.bind(*takeover);
    ++binding.producerBirth;
    auto bytes = hot::encodeGo(binding);
    ASSERT_TRUE(transfer(pair.parentControl, bytes, true));
    const auto result = pair.result();
    ASSERT_TRUE(result);
    EXPECT_EQ(result->failure, hot::ProducerFailure::Identity);
    EXPECT_EQ(result->written, 0);
}
TEST(
    PublicHotProducerHandoff,
    ExtraControlAfterOneGoStopsAndJoinsSleepingPacer
)
{
    OwnedPair pair;
    ASSERT_TRUE(pair.create());
    ASSERT_TRUE(pair.start());
    const auto takeover = pair.takeover();
    ASSERT_TRUE(takeover);
    auto bytes = hot::encodeGo(pair.bind(*takeover));
    ASSERT_TRUE(transfer(pair.parentControl, bytes, true));
    std::array<std::byte, 1> extra{std::byte{1}};
    ASSERT_TRUE(transfer(pair.parentControl, extra, true));
    const auto result = pair.result();
    ASSERT_TRUE(result);
    EXPECT_EQ(result->failure, hot::ProducerFailure::Control);
    EXPECT_EQ(result->controlExtraBytes, 1);
    EXPECT_EQ(result->generated, 0);
    EXPECT_EQ(result->flags & 14, 14u);
}
TEST(
    PublicHotProducerHandoff,
    PeerEofBeforeOriginalT0ProducesFailedRunEvidence
)
{
    OwnedPair pair;
    ASSERT_TRUE(pair.create());
    ASSERT_TRUE(pair.start());
    const auto takeover = pair.takeover();
    ASSERT_TRUE(takeover);
    auto bytes = hot::encodeGo(pair.bind(*takeover));
    ASSERT_TRUE(transfer(pair.parentControl, bytes, true));
    ::close(std::exchange(pair.peer, -1));
    const auto result = pair.result();
    ASSERT_TRUE(result);
    EXPECT_EQ(result->failure, hot::ProducerFailure::PeerClosed);
    EXPECT_EQ(result->generated, 0);
    EXPECT_EQ(result->receiveEof, 1);
}
TEST(
    PublicHotProducerHandoff,
    RejectsANonTcpInheritedSocketAndClosesOwnedDescriptors
)
{
    int pair[2];
    ASSERT_EQ(
        ::socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair),
        0
    );
    int control[2];
    ASSERT_EQ(
        ::socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, control),
        0
    );
    const auto result = hot::runProducer(pair[0], control[0]);
    EXPECT_EQ(result.failure, hot::ProducerFailure::Identity);
    EXPECT_EQ(::fcntl(pair[0], F_GETFD), -1);
    EXPECT_EQ(errno, EBADF);
    EXPECT_EQ(::fcntl(control[0], F_GETFD), -1);
    EXPECT_EQ(errno, EBADF);
    ::close(pair[1]);
    ::close(control[1]);
}
