#include "logging/SocketLogSink.h"

#include <fcntl.h>
#include <signal.h>
#include <sys/socket.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <system_error>
#include <utility>

#include <gtest/gtest.h>

namespace
{
using namespace arena::logging;

/** @brief Owns both real test endpoints until explicitly adopted. */
struct Pair
{
    explicit Pair(
        int flags = SOCK_NONBLOCK | SOCK_CLOEXEC,
        int type = SOCK_STREAM
    )
    {
        if (::socketpair(AF_UNIX, type | flags, 0, fds.data()) < 0)
            throw std::system_error(
                errno,
                std::generic_category(),
                "test socketpair"
            );
    }
    ~Pair()
    {
        for (const auto fd : fds)
            if (fd >= 0)
                ::close(fd);
    }
    int release(std::size_t index) noexcept
    {
        return std::exchange(fds[index], -1);
    }
    std::array<int, 2> fds{-1, -1};
};

void expectClosed(int fd)
{
    errno = 0;
    EXPECT_EQ(::fcntl(fd, F_GETFD), -1);
    EXPECT_EQ(errno, EBADF);
}
} // namespace

TEST(
    SocketLogSinkTest,
    RealPartialBackpressurePreservesEveryByteOnResume
)
{
    Pair pair;
    const int buffer = 4096;
    ASSERT_EQ(
        ::setsockopt(
            pair.fds[0],
            SOL_SOCKET,
            SO_SNDBUF,
            &buffer,
            sizeof(buffer)
        ),
        0
    );
    int actualBuffer = 0;
    socklen_t length = sizeof(actualBuffer);
    ASSERT_EQ(
        ::getsockopt(
            pair.fds[0],
            SOL_SOCKET,
            SO_SNDBUF,
            &actualBuffer,
            &length
        ),
        0
    );
    std::string payload(64 * 1024, '\0');
    ASSERT_LT(static_cast<std::size_t>(actualBuffer), payload.size());
    for (std::size_t i = 0; i < payload.size(); ++i)
        payload[i] = static_cast<char>(i % 251);
    const auto status = ::fcntl(pair.fds[0], F_GETFL);
    const auto descriptor = pair.release(0);
    SocketLogSink sink(descriptor);
    const auto write = sink.writer();
    EXPECT_EQ(::fcntl(descriptor, F_GETFL), status);
    EXPECT_NE(::fcntl(descriptor, F_GETFD) & FD_CLOEXEC, 0);
    const auto first = write(payload);
    ASSERT_EQ(first.state, WriteState::Progress);
    ASSERT_GT(first.consumed, 0u);
    ASSERT_LT(first.consumed, payload.size());
    std::size_t sent = first.consumed;
    bool pressured = false;
    for (unsigned attempt = 0; attempt < 128 && sent < payload.size();
         ++attempt)
    {
        const auto result = write(
            std::string_view(payload).substr(sent)
        );
        if (result.state == WriteState::WouldBlock)
        {
            EXPECT_EQ(result.consumed, 0u);
            pressured = true;
            break;
        }
        ASSERT_EQ(result.state, WriteState::Progress);
        ASSERT_GT(result.consumed, 0u);
        sent += result.consumed;
    }
    ASSERT_TRUE(pressured);
    ASSERT_LT(sent, payload.size());
    EXPECT_EQ(sink.error(), 0);

    std::string received;
    received.reserve(payload.size());
    std::size_t wouldBlock = 1;
    for (std::size_t step = 0; received.size() < payload.size() &&
                               step < payload.size() * 4;
         ++step)
    {
        if (sent < payload.size())
        {
            const auto result = write(
                std::string_view(payload).substr(sent)
            );
            ASSERT_LE(result.consumed, payload.size() - sent);
            if (result.state == WriteState::Progress)
            {
                ASSERT_GT(result.consumed, 0u);
                sent += result.consumed;
            }
            else
            {
                ASSERT_EQ(result.state, WriteState::WouldBlock);
                EXPECT_EQ(result.consumed, 0u);
                ++wouldBlock;
            }
        }
        char byte = 0;
        const auto read = ::recv(pair.fds[1], &byte, 1, MSG_DONTWAIT);
        if (read == 1)
            received.push_back(byte);
        else
        {
            ASSERT_EQ(read, -1);
            ASSERT_TRUE(
                errno == EAGAIN || errno == EWOULDBLOCK ||
                errno == EINTR
            );
        }
    }
    EXPECT_EQ(sent, payload.size());
    EXPECT_EQ(received, payload);
    EXPECT_EQ(sink.error(), 0);
    EXPECT_EQ(::fcntl(descriptor, F_GETFL), status);
    RecordProperty("resumed_bytes", std::to_string(received.size()));
    RecordProperty("would_block_calls", std::to_string(wouldBlock));
}

TEST(
    SocketLogSinkTest,
    ClosedPeerIsStickyFailureWithoutChangingSigpipePolicy
)
{
    struct sigaction before
    {
    }, after{};
    ASSERT_EQ(::sigaction(SIGPIPE, nullptr, &before), 0);
    ASSERT_EXIT(
        {
            ::signal(SIGPIPE, SIG_DFL);
            int fds[2];
            if (::socketpair(
                    AF_UNIX,
                    SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC,
                    0,
                    fds
                ) != 0)
                ::_exit(1);
            {
                SocketLogSink sink(fds[0]);
                auto write = sink.writer();
                ::close(fds[1]);
                const auto result = write("terminal-result\n");
                if (result.state != WriteState::Failed ||
                    result.consumed != 0 || sink.error() != EPIPE)
                    ::_exit(2);
                const auto again = write("no-retry\n");
                if (again.state != WriteState::Failed ||
                    again.consumed != 0 || sink.error() != EPIPE)
                    ::_exit(3);
            }
            ::_exit(0);
        },
        ::testing::ExitedWithCode(0),
        ""
    );
    ASSERT_EQ(::sigaction(SIGPIPE, nullptr, &after), 0);
    EXPECT_EQ(before.sa_handler, after.sa_handler);
}

TEST(
    SocketLogSinkTest,
    WriterCopiesAndLoggerRetainFdAfterSinkHandleDestruction
)
{
    Pair pair;
    const auto descriptor = pair.release(0);
    StructuredLog::Write first, last;
    {
        SocketLogSink sink(descriptor);
        first = sink.writer();
        last = first;
    }
    ASSERT_GE(::fcntl(descriptor, F_GETFD), 0);
    first = {};
    ASSERT_GE(::fcntl(descriptor, F_GETFD), 0);
    auto logger = std::make_unique<StructuredLog>(
        StructuredLog::Config{Service::Gateway, 2, 1},
        last
    );
    last = {};
    ASSERT_GE(::fcntl(descriptor, F_GETFD), 0);
    TypedEvent event;
    event.trace = makeTraceId(1, 2, 3).value();
    event.requestId = 3;
    event.status = 9;
    const auto expected = encode(Service::Gateway, event);
    ASSERT_TRUE(expected);
    ASSERT_EQ(logger->emit(event), EmitResult::Queued);
    const auto drained = logger->drain(1);
    EXPECT_FALSE(drained.failed);
    EXPECT_EQ(drained.records, 1u);
    std::array<char, maxRecordBytes> received{};
    const auto count = ::recv(
        pair.fds[1],
        received.data(),
        received.size(),
        MSG_DONTWAIT
    );
    ASSERT_EQ(count, static_cast<ssize_t>(expected->size));
    EXPECT_EQ(
        std::string_view(
            received.data(),
            static_cast<std::size_t>(count)
        ),
        expected->view()
    );
    logger->close();
    EXPECT_EQ(logger->stats().pending, 0u);
    logger.reset();
    expectClosed(descriptor);
}

TEST(
    SocketLogSinkTest,
    InvalidTypeAndBlockingAdoptionCloseOnlyTransferredDescriptors
)
{
    EXPECT_THROW(SocketLogSink{-1}, std::system_error);
    const auto reject = [](int fd, int expected)
    {
        try
        {
            SocketLogSink invalid(fd);
            ADD_FAILURE() << "invalid descriptor was adopted";
        }
        catch (const std::system_error& error)
        {
            EXPECT_EQ(error.code().value(), expected);
        }
        expectClosed(fd);
    };
    std::unique_ptr<std::FILE, int (*)(std::FILE*)> file(
        std::tmpfile(),
        &std::fclose
    );
    ASSERT_TRUE(file);
    const auto original = ::fileno(file.get());
    const auto originalStatus = ::fcntl(original, F_GETFL);
    const auto regular = ::fcntl(original, F_DUPFD_CLOEXEC, 3);
    ASSERT_GE(regular, 0);
    reject(regular, ENOTSOCK);
    EXPECT_EQ(::fcntl(original, F_GETFL), originalStatus);

    const auto inet = ::socket(
        AF_INET,
        SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC,
        0
    );
    ASSERT_GE(inet, 0);
    reject(inet, EAFNOSUPPORT);
    Pair datagram(SOCK_NONBLOCK | SOCK_CLOEXEC, SOCK_DGRAM);
    reject(datagram.release(0), EPROTOTYPE);
    Pair blocking(0);
    const auto blockingStatus = ::fcntl(blocking.fds[0], F_GETFL);
    const auto duplicate = ::fcntl(
        blocking.fds[0],
        F_DUPFD_CLOEXEC,
        3
    );
    ASSERT_GE(duplicate, 0);
    reject(duplicate, EINVAL);
    EXPECT_EQ(::fcntl(blocking.fds[0], F_GETFL), blockingStatus);
    EXPECT_EQ(::fcntl(blocking.fds[0], F_GETFL) & O_NONBLOCK, 0);
}
