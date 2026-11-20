#include "logging/UnixDatagramSink.h"

#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

#include <gtest/gtest.h>

#include "os/FileDescriptor.h"

#include "logging/ProcessStructuredLog.h"

namespace
{
using namespace arena::logging;

TypedEvent event(std::uint64_t request)
{
    TypedEvent result;
    result.requestId = request;
    result.rpcRequestId = request + 100;
    const auto trace = makeTraceId(1, 2, request);
    if (!trace)
        throw std::runtime_error("test trace construction failed");
    result.trace = *trace;
    result.timestampUnixMs = 1700000000123ULL;
    result.durationNs = 42;
    return result;
}

class UnixDatagramSinkTest : public ::testing::Test
{
protected:
    std::string directory, path;
    service::FileDescriptor receiver;

    void SetUp() override
    {
        std::array<char, 32> pattern{};
        constexpr std::string_view
            prefix = "/tmp/arena-log-sink-XXXXXX";
        std::memcpy(pattern.data(), prefix.data(), prefix.size());
        const auto* created = ::mkdtemp(pattern.data());
        ASSERT_NE(created, nullptr);
        directory = created;
        path = directory + "/log.sock";
        receiver = service::FileDescriptor(::socket(
            AF_UNIX,
            SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC,
            0
        ));
        ASSERT_TRUE(receiver.valid());
        sockaddr_un address{};
        ASSERT_LT(path.size(), sizeof(address.sun_path));
        address.sun_family = AF_UNIX;
        std::memcpy(address.sun_path, path.data(), path.size());
        const auto length = static_cast<socklen_t>(
            offsetof(sockaddr_un, sun_path) + path.size() + 1
        );
        ASSERT_EQ(
            ::bind(
                receiver.get(),
                reinterpret_cast<const sockaddr*>(&address),
                length
            ),
            0
        );
    }

    void TearDown() override
    {
        receiver = service::FileDescriptor{};
        if (!path.empty())
        {
            EXPECT_EQ(::unlink(path.c_str()), 0);
        }
        if (!directory.empty())
        {
            EXPECT_EQ(::rmdir(directory.c_str()), 0);
        }
    }

    std::string receive()
    {
        std::array<char, maxRecordBytes + 1> bytes{};
        const auto size = ::recv(
            receiver.get(),
            bytes.data(),
            bytes.size(),
            MSG_DONTWAIT | MSG_TRUNC
        );
        EXPECT_GT(size, 0);
        if (size <= 0)
            return {};
        EXPECT_LE(static_cast<std::size_t>(size), maxRecordBytes);
        if (static_cast<std::size_t>(size) > maxRecordBytes)
            return {};
        return {bytes.data(), static_cast<std::size_t>(size)};
    }

    void expectNoRecord()
    {
        char byte{};
        const auto size = ::recv(
            receiver.get(),
            &byte,
            sizeof(byte),
            MSG_DONTWAIT
        );
        const auto failure = errno;
        ASSERT_EQ(size, -1);
        EXPECT_TRUE(failure == EAGAIN || failure == EWOULDBLOCK);
    }
};
} // namespace

TEST_F(UnixDatagramSinkTest, SendsExactEncodedNdjsonAsOneDatagram)
{
    const auto expected = encode(Service::Gateway, event(17));
    ASSERT_TRUE(expected);
    auto write = unixDatagramWriter(path);
    const auto result = write(expected->view());
    EXPECT_EQ(result.state, WriteState::Progress);
    EXPECT_EQ(result.consumed, expected->size);
    EXPECT_EQ(receive(), expected->view());
    expectNoRecord();
}

TEST_F(UnixDatagramSinkTest, ExplicitDrainPreservesOrderAndBudget)
{
    const auto first = encode(Service::Lobby, event(21));
    const auto second = encode(Service::Lobby, event(22));
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    StructuredLog logger(
        {Service::Lobby, 2, 1},
        unixDatagramWriter(path)
    );
    EXPECT_EQ(logger.emit(event(21)), EmitResult::Queued);
    EXPECT_EQ(logger.emit(event(22)), EmitResult::Queued);
    expectNoRecord();
    EXPECT_EQ(logger.drain(0).records, 0U);
    expectNoRecord();
    const auto drained = logger.drain(1);
    EXPECT_EQ(drained.records, 1U);
    EXPECT_FALSE(drained.failed);
    EXPECT_FALSE(drained.stalled);
    EXPECT_EQ(receive(), first->view());
    expectNoRecord();
    EXPECT_EQ(logger.stats().pending, 1U);
    EXPECT_EQ(logger.stats().emitted, 1U);
    EXPECT_EQ(logger.drain(1).records, 1U);
    EXPECT_EQ(receive(), second->view());
    expectNoRecord();
    EXPECT_EQ(logger.stats().pending, 0U);
    EXPECT_EQ(logger.stats().emitted, 2U);
    EXPECT_EQ(logger.stats().sinkFailures, 0U);
}

TEST_F(UnixDatagramSinkTest, LoggerRetainsCopiedWriterSocket)
{
    auto original = unixDatagramWriter(path);
    auto copied = original;
    StructuredLog logger({Service::Storage, 1, 1}, copied);
    original = {};
    copied = {};
    const auto expected = encode(Service::Storage, event(31));
    ASSERT_TRUE(expected);
    EXPECT_EQ(logger.emit(event(31)), EmitResult::Queued);
    EXPECT_EQ(logger.drain(1).records, 1U);
    EXPECT_EQ(receive(), expected->view());
    expectNoRecord();
}

TEST_F(UnixDatagramSinkTest, CloseNeedsExplicitDrainOfPendingRecord)
{
    const auto expected = encode(Service::Auth, event(41));
    ASSERT_TRUE(expected);
    StructuredLog logger(
        {Service::Auth, 1, 1},
        unixDatagramWriter(path)
    );
    EXPECT_EQ(logger.emit(event(41)), EmitResult::Queued);
    logger.close();
    EXPECT_FALSE(logger.stats().accepting);
    EXPECT_EQ(logger.stats().pending, 1U);
    expectNoRecord();
    EXPECT_EQ(logger.emit(event(42)), EmitResult::Closed);
    EXPECT_EQ(logger.drain(1).records, 1U);
    EXPECT_EQ(receive(), expected->view());
    EXPECT_EQ(logger.stats().pending, 0U);
    expectNoRecord();
}

TEST_F(
    UnixDatagramSinkTest, ProcessCloseReleasesSocketWithBorrowedLogger
)
{
    struct Environment
    {
        std::optional<std::string> old;
        ~Environment()
        {
            if (old)
                ::setenv(
                    "ARENA_STRUCTURED_LOG_SOCKET",
                    old->c_str(),
                    1
                );
            else
                ::unsetenv("ARENA_STRUCTURED_LOG_SOCKET");
        }
    };
    const auto* configured = ::getenv("ARENA_STRUCTURED_LOG_SOCKET");
    const Environment restore{
        configured ? std::optional<std::string>(configured)
                   : std::nullopt};
    ASSERT_EQ(
        ::setenv("ARENA_STRUCTURED_LOG_SOCKET", path.c_str(), 1),
        0
    );
    const auto countDescriptors = []
    {
        return std::distance(
            std::filesystem::directory_iterator("/proc/self/fd"),
            std::filesystem::directory_iterator{}
        );
    };
    const auto before = countDescriptors();
    ProcessStructuredLog process(Service::Room);
    auto borrowed = process.logger();
    ASSERT_TRUE(borrowed);
    EXPECT_EQ(countDescriptors(), before + 1);
    const auto expected = encode(Service::Room, event(51));
    ASSERT_TRUE(expected);
    ASSERT_EQ(borrowed->emit(event(51)), EmitResult::Queued);
    const auto closed = process.close();
    ASSERT_TRUE(closed);
    EXPECT_EQ(closed->recordsWritten, 1U);
    EXPECT_EQ(closed->pending, 0U);
    EXPECT_EQ(closed->sinkFailures, 0U);
    EXPECT_EQ(receive(), expected->view());
    expectNoRecord();
    EXPECT_EQ(countDescriptors(), before);
    EXPECT_EQ(borrowed->emit(event(52)), EmitResult::Closed);
    EXPECT_FALSE(process.close());
}

TEST(
    UnixDatagramSinkConfiguration,
    RequiresBoundedExplicitFilesystemPath
)
{
    const std::array<std::string, 4> invalid{
        "",
        "relative.sock",
        std::string("/tmp/") + '\0' + "log.sock",
        "/" + std::string(107, 'x')};
    for (const auto& path : invalid)
    {
        try
        {
            (void)unixDatagramWriter(path);
            FAIL() << "invalid configuration was accepted";
        }
        catch (const std::invalid_argument& error)
        {
            EXPECT_STREQ(error.what(), "invalid logging socket path");
        }
    }
}
