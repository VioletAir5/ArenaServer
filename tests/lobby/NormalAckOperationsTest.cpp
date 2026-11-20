/** @file
 * @brief Independently checks private ACK bytes and publication
 * failures.
 */
#include "../../services/lobby/app/NormalAckOperations.h"

#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iterator>
#include <limits>
#include <span>
#include <string>
#include <vector>

#include <gtest/gtest.h>

// Link this target with --wrap=write,fsync,close,renameat2. No
// production hook.
namespace
{
enum class WriteFault
{
    None,
    Partial,
    Interrupted,
    StuckInterrupted,
    Zero,
    NoSpace
};
struct IoFaults
{
    bool enabled{false};
    WriteFault write{WriteFault::None};
    unsigned writes{0}, syncs{0}, interruptSyncs{0}, failSync{0};
    int artifactFd{-1};
    bool failClose{false}, closeFailed{false}, failRename{false};
    bool failDirectoryClose{false}, artifactClosed{false};
};
thread_local IoFaults io;
} // namespace
extern "C" ssize_t __real_write(int, const void*, size_t);
extern "C" int __real_fsync(int);
extern "C" int __real_close(int);
extern "C" int
__real_renameat2(int, const char*, int, const char*, unsigned);
extern "C" ssize_t
__wrap_write(int fd, const void* bytes, size_t count)
{
    if (!io.enabled)
        return __real_write(fd, bytes, count);
    io.artifactFd = fd;
    ++io.writes;
    if (io.write == WriteFault::StuckInterrupted ||
        (io.write == WriteFault::Interrupted && io.writes <= 3))
    {
        errno = EINTR;
        return -1;
    }
    if (io.write == WriteFault::Zero)
        return 0;
    if (io.write == WriteFault::NoSpace)
    {
        errno = ENOSPC;
        return -1;
    }
    return __real_write(
        fd,
        bytes,
        io.write == WriteFault::Partial ? std::min(count, size_t{17})
                                        : count
    );
}
extern "C" int __wrap_fsync(int fd)
{
    if (!io.enabled)
        return __real_fsync(fd);
    ++io.syncs;
    if (io.interruptSyncs)
    {
        --io.interruptSyncs;
        errno = EINTR;
        return -1;
    }
    if (io.failSync == io.syncs)
    {
        errno = EIO;
        return -1;
    }
    return __real_fsync(fd);
}
extern "C" int __wrap_close(int fd)
{
    const int result = __real_close(fd);
    if (io.enabled && io.artifactFd >= 0)
    {
        const bool artifact = fd == io.artifactFd;
        const bool fail = (artifact && io.failClose) ||
                          (!artifact && io.artifactClosed &&
                           io.failDirectoryClose);
        io.artifactClosed = io.artifactClosed || artifact;
        if (fail && !io.closeFailed)
        {
            io.closeFailed = true;
            errno = EIO;
            return -1;
        }
    }
    return result;
}
extern "C" int __wrap_renameat2(
    int oldfd,
    const char* oldname,
    int newfd,
    const char* newname,
    unsigned flags
)
{
    if (io.enabled && io.failRename)
    {
        errno = EIO;
        return -1;
    }
    return __real_renameat2(oldfd, oldname, newfd, newname, flags);
}

namespace
{
using namespace service::lobby;
using namespace service::lobby::app;
using Byte = std::byte;
using Bytes = std::vector<Byte>;
using RpcStats = arena::internal_rpc::Server::Stats;
using Clock = std::chrono::steady_clock;
NormalAckBinding binding()
{
    NormalAckBinding result;
    for (unsigned i = 0; i < 16; ++i)
        result.nonce[i] = Byte(i + 1);
    for (unsigned i = 0; i < 32; ++i)
        result.sourcePin[i] = Byte(255 - i);
    result.pid = 0x0102030405060708ULL;
    result.birthTicks = 0x1112131415161718ULL;
    return result;
}
// Independent literal-format helpers; production encoders never build
// inputs.
void be(
    Bytes& bytes, size_t offset, std::uint64_t value, size_t width = 8
)
{
    for (size_t i = 0; i < width; ++i)
        bytes.at(offset + i) = Byte(
            (value >> ((width - i - 1) * 8)) & 255
        );
}
std::uint64_t
number(std::span<const Byte> bytes, size_t offset, size_t width = 8)
{
    std::uint64_t value = 0;
    for (size_t i = offset; i < offset + width; ++i)
        value = value * 256 + std::to_integer<unsigned>(bytes[i]);
    return value;
}
Bytes command(unsigned opcode = 1)
{
    Bytes result(opcode == 1 ? 16112 : 96);
    const auto owner = binding();
    std::memcpy(result.data(), "NACKCTL1", 8);
    be(result, 8, 1, 2);
    be(result, 10, opcode, 1);
    std::copy(
        owner.nonce.begin(),
        owner.nonce.end(),
        result.begin() + 16
    );
    std::copy(
        owner.sourcePin.begin(),
        owner.sourcePin.end(),
        result.begin() + 32
    );
    be(result, 64, owner.pid);
    be(result, 72, owner.birthTicks);
    be(result, 80, 1000, 4);
    be(result, 84, 1200, 4);
    be(result, 88, 50000000);
    if (opcode == 1)
    {
        for (size_t i = 0; i < 1000; ++i)
        {
            be(result, 96 + i * 16, i + 1);
            be(result, 104 + i * 16, 7);
        }
        be(result, 16096, 9000);
        be(result, 16104, 9);
    }
    return result;
}
std::uint32_t independentCrc(std::span<const Byte> bytes)
{
    std::array<std::uint32_t, 256> table{};
    for (unsigned i = 0; i < table.size(); ++i)
    {
        auto value = i;
        for (unsigned j = 0; j < 8; ++j)
            value = value & 1 ? (value >> 1) ^ 0xedb88320U
                              : value >> 1;
        table[i] = value;
    }
    std::uint32_t crc = 0xffffffffU;
    for (auto byte : bytes)
        crc = table[(crc ^ std::to_integer<unsigned>(byte)) & 255] ^
              (crc >> 8);
    return ~crc;
}
bool zeros(std::span<const Byte> bytes, size_t begin, size_t end)
{
    return std::all_of(
        bytes.begin() + begin,
        bytes.begin() + end,
        [](Byte b) { return b == Byte{}; }
    );
}
bool decodeArtifact(std::span<const Byte> bytes)
{
    if (bytes.size() != 215536 ||
        std::memcmp(bytes.data(), "NACKRPT1", 8) ||
        number(bytes, 8, 2) != 1 || number(bytes, 10, 1) ||
        !zeros(bytes, 11, 16))
        return false;
    const auto owner = binding();
    if (!std::equal(
            owner.nonce.begin(),
            owner.nonce.end(),
            bytes.begin() + 16
        ) ||
        !std::equal(
            owner.sourcePin.begin(),
            owner.sourcePin.end(),
            bytes.begin() + 32
        ) ||
        number(bytes, 64) != owner.pid ||
        number(bytes, 72) != owner.birthTicks ||
        number(bytes, 80, 4) != 1000 ||
        number(bytes, 84, 4) != 1200 ||
        number(bytes, 88) != 50000000 ||
        (number(bytes, 96, 4) & ~127U) || !zeros(bytes, 100, 104) ||
        number(bytes, 104) != 1200000 ||
        number(bytes, 112) > 1200000 ||
        number(bytes, 120) != 1200000 - number(bytes, 112) ||
        number(bytes, 128) > 1000 || number(bytes, 192, 1) > 1 ||
        !zeros(bytes, 193, 200) ||
        (!number(bytes, 192, 1) && number(bytes, 200)) ||
        number(bytes, 208) != 9000 || number(bytes, 216) != 9 ||
        number(bytes, 224, 4) != 1000 ||
        number(bytes, 228, 4) != 64 ||
        number(bytes, 232, 4) != 18750 ||
        number(bytes, 236, 4) != 116 ||
        number(bytes, 240) != 215536 ||
        number(bytes, 248) != 10000000000ULL ||
        number(bytes, 256) != 60000000000ULL ||
        number(bytes, 264) != 30000000000ULL ||
        !zeros(bytes, 272, 512))
        return false;
    for (size_t i = 0; i < 1000; ++i)
    {
        const size_t offset = 512 + i * 64;
        if (number(bytes, offset) != i + 1 ||
            number(bytes, offset + 8) != 7 ||
            number(bytes, offset + 16) != 1000000000 + i * 1000 ||
            number(bytes, offset + 24) != 1400 ||
            number(bytes, offset + 32) != 201 ||
            number(bytes, offset + 40) != 1400 ||
            number(bytes, offset + 48) != i * 1200 ||
            number(bytes, offset + 56, 1) != 1 ||
            !zeros(bytes, offset + 57, offset + 64))
            return false;
    }
    const size_t footer = 215504;
    return !std::memcmp(bytes.data() + footer, "NACKEND1", 8) &&
           number(bytes, footer + 8) == 215536 &&
           zeros(bytes, footer + 20, footer + 32) &&
           number(bytes, footer + 16, 4) ==
               independentCrc(bytes.first(footer));
}
Clock::time_point time(std::int64_t ns)
{
    return Clock::time_point(std::chrono::nanoseconds(ns));
}
struct ReportOwner
{
    std::array<std::uint64_t, NormalAckManifest::bitmapWords>
        bitmap{};
    std::array<NormalAckRow, NormalAckManifest::roomCount> rows{};
    NormalAckReport report{{}, {}, false, bitmap, rows, {}};
};
std::shared_ptr<ReportOwner> completedReport()
{
    auto owner = std::make_shared<ReportOwner>();
    auto& report = owner->report;
    auto& status = report.status;
    status.enabled = status.begun = status
                                        .armed = status
                                                     .stopRequested =
        status.finalized = status.cohortComplete = true;
    status.seen = 1200000;
    status.missing = 0;
    status.warmRooms = 1000;
    status.warmStart = time(1000000000);
    status.start = time(11000000000);
    status.end = time(71000000000);
    status.tailDeadline = time(101000000000);
    status.p99UpperNanos = 1000000;
    report.hot = {9000, 9};
    report.durableDrained = true;
    owner->bitmap.fill(std::numeric_limits<std::uint64_t>::max());
    for (size_t i = 0; i < 1000; ++i)
        owner->rows[i] = {
            {i + 1, 7},
            time(1000000000 + i * 1000),
            1400,
            201,
            1400,
            i * 1200,
            true};
    report.histogram.buckets[9] = 1200000;
    report.histogram.totalAckCount = report.histogram
                                         .sampleCount = 1200000;
    report.histogram.totalLagNanos = 1200000000000ULL;
    return owner;
}
RpcStats rpcDrained()
{
    RpcStats stats;
    stats.stopping = stats.stopped = true;
    return stats;
}
LobbyService::Stats serviceDrained()
{
    LobbyService::Stats stats;
    stats.stopping = stats.stopped = true;
    stats.authority.stopped = true;
    stats.authority.journal.closed = stats.authority.journal
                                         .writerStopped = true;
    return stats;
}
class NormalAckOperationsTest : public testing::Test
{
protected:
    void SetUp() override
    {
        char pattern[] = "/tmp/arena-normal-ack-codec-XXXXXX";
        const char* result = ::mkdtemp(pattern);
        ASSERT_NE(result, nullptr);
        directory = result;
        ASSERT_EQ(::chmod(directory.c_str(), 0700), 0);
        owner = completedReport();
        report = std::shared_ptr<const NormalAckReport>(
            owner,
            &owner->report
        );
        io = {};
    }
    void TearDown() override
    {
        io = {};
        std::error_code error;
        std::filesystem::remove_all(directory, error);
        EXPECT_FALSE(error);
    }
    auto write()
    {
        io.enabled = true;
        auto result = writeNormalAckArtifact(
            directory,
            binding(),
            rpc,
            service,
            report
        );
        io.enabled = false;
        return result;
    }
    std::string finalPath() const
    {
        return directory +
               "/normal-ack-0102030405060708090a0b0c0d0e0f10.bin";
    }
    Bytes readFile() const
    {
        std::ifstream input(finalPath(), std::ios::binary);
        std::vector<char> chars(
            (std::istreambuf_iterator<char>(input)),
            {}
        );
        Bytes bytes(chars.size());
        std::memcpy(bytes.data(), chars.data(), chars.size());
        return bytes;
    }
    std::string directory;
    std::shared_ptr<ReportOwner> owner;
    std::shared_ptr<const NormalAckReport> report;
    RpcStats rpc = rpcDrained();
    LobbyService::Stats service = serviceDrained();
};

TEST(
    NormalAckCodec,
    FixedOriginalManifestAndCommandsDecodeIndependently
)
{
    const auto decoded = decodeNormalAckManifest(
        command(),
        binding()
    );
    ASSERT_TRUE(decoded);
    EXPECT_EQ(decoded->normal.front(), (RoomIdentity{1, 7}));
    EXPECT_EQ(decoded->normal.back(), (RoomIdentity{1000, 7}));
    EXPECT_EQ(decoded->hot, (RoomIdentity{9000, 9}));
    EXPECT_EQ(
        *decodeNormalAckHeader(command(2), binding()),
        NormalAckCommand::Status
    );
    EXPECT_EQ(
        *decodeNormalAckHeader(command(3), binding()),
        NormalAckCommand::Stop
    );
    EXPECT_FALSE(decodeNormalAckManifest(command(2), binding()));
}
TEST(
    NormalAckCodec, RejectsMalformedLengthsAndReservedOrChangedLimits
)
{
    for (size_t length :
         {size_t{0},
          size_t{95},
          size_t{97},
          size_t{16111},
          size_t{16113},
          size_t{32769}})
        EXPECT_FALSE(decodeNormalAckHeader(Bytes(length), binding()));
    for (size_t offset :
         {size_t{0},
          size_t{8},
          size_t{10},
          size_t{11},
          size_t{12},
          size_t{80},
          size_t{84},
          size_t{88}})
    {
        auto bytes = command();
        bytes[offset] ^= Byte{0x80};
        EXPECT_FALSE(decodeNormalAckHeader(bytes, binding()))
            << offset;
    }
    auto extra = command(2);
    extra.push_back(Byte{});
    EXPECT_FALSE(decodeNormalAckHeader(extra, binding()));
}
TEST(NormalAckCodec, EveryBindingFieldIsExactAndNonzero)
{
    for (size_t offset :
         {size_t{16}, size_t{32}, size_t{64}, size_t{72}})
    {
        auto bytes = command();
        bytes[offset] ^= Byte{1};
        const auto result = decodeNormalAckHeader(bytes, binding());
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), NormalAckCodecError::Binding);
    }
    auto empty = binding();
    empty.nonce.fill(Byte{});
    EXPECT_FALSE(decodeNormalAckHeader(command(), empty));
    empty = binding();
    empty.sourcePin.fill(Byte{});
    EXPECT_FALSE(decodeNormalAckHeader(command(), empty));
    empty = binding();
    empty.pid = 0;
    EXPECT_FALSE(decodeNormalAckHeader(command(), empty));
    empty = binding();
    empty.birthTicks = 0;
    EXPECT_FALSE(decodeNormalAckHeader(command(), empty));
}
TEST(
    NormalAckCodec, RejectsDuplicateUnsortedZeroAndHotOverlapLifetimes
)
{
    for (auto mutate :
         std::vector<std::function<void(Bytes&)>>{
             [](Bytes& b) { be(b, 96, 0); },
             [](Bytes& b) { be(b, 104, 0); },
             [](Bytes& b) { be(b, 112, 1); },
             [](Bytes& b) { be(b, 96, 2); },
             [](Bytes& b)
             {
                 be(b, 16096, 1);
                 be(b, 16104, 7);
             },
             [](Bytes& b) { be(b, 16104, 0); }})
    {
        auto bytes = command();
        mutate(bytes);
        const auto result = decodeNormalAckManifest(bytes, binding());
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), NormalAckCodecError::Identity);
    }
}
TEST(
    NormalAckCodec, LiveReplyHasLiteralScalarLayoutAndNeverAPercentile
)
{
    auto owner = completedReport();
    auto& status = owner->report.status;
    status.collectorErrors = 11;
    status.lifecycleErrors = 12;
    status.observerFailures = 13;
    const auto reply = encodeNormalAckStatus(
        status,
        binding(),
        NormalAckCommand::Status
    );
    ASSERT_TRUE(reply);
    EXPECT_EQ(reply->size(), 208);
    EXPECT_EQ(number(*reply, 10, 1), 2);
    EXPECT_EQ(number(*reply, 96, 4), 63);
    EXPECT_EQ(number(*reply, 104), 1200000);
    EXPECT_EQ(number(*reply, 112), 1200000);
    EXPECT_EQ(number(*reply, 120), 0);
    EXPECT_EQ(number(*reply, 128), 1000);
    EXPECT_EQ(number(*reply, 136), 11);
    EXPECT_EQ(number(*reply, 144), 12);
    EXPECT_EQ(number(*reply, 152), 13);
    EXPECT_EQ(number(*reply, 160), 1000000000);
    EXPECT_EQ(number(*reply, 168), 11000000000ULL);
    EXPECT_EQ(number(*reply, 176), 71000000000ULL);
    EXPECT_EQ(number(*reply, 184), 101000000000ULL);
    EXPECT_TRUE(zeros(*reply, 192, 208));
}
TEST(NormalAckCodec, RejectsInvalidScalarCountsAndBinding)
{
    NormalAckStatus status;
    status.seen = 1;
    EXPECT_FALSE(encodeNormalAckStatus(
        status,
        binding(),
        NormalAckCommand::Arm
    ));
    status.seen = 0;
    status.expectedCount = 1;
    EXPECT_FALSE(encodeNormalAckStatus(
        status,
        binding(),
        NormalAckCommand::Arm
    ));
    status = {};
    status.warmRooms = 1001;
    EXPECT_FALSE(encodeNormalAckStatus(
        status,
        binding(),
        NormalAckCommand::Arm
    ));
    EXPECT_FALSE(encodeNormalAckStatus({}, {}, NormalAckCommand::Arm)
    );
    EXPECT_FALSE(encodeNormalAckStatus(
        {},
        binding(),
        static_cast<NormalAckCommand>(4)
    ));
}
TEST_F(
    NormalAckOperationsTest,
    ExactArtifactIsIndependentlyDecodedAndPrivate
)
{
    const auto result = write();
    ASSERT_TRUE(result);
    EXPECT_EQ(result->bytes, 215536);
    EXPECT_EQ(
        std::string(result->filename.data()),
        std::filesystem::path(finalPath()).filename().string()
    );
    const auto bytes = readFile();
    ASSERT_TRUE(decodeArtifact(bytes));
    EXPECT_EQ(number(bytes, 96, 4), 127);
    EXPECT_EQ(number(bytes, 192, 1), 1);
    EXPECT_EQ(number(bytes, 200), 1000000);
    for (size_t index = 0; index < 18750; ++index)
        EXPECT_EQ(
            number(bytes, 64512 + index * 8),
            std::numeric_limits<std::uint64_t>::max()
        );
    for (size_t index = 0; index < 116; ++index)
        EXPECT_EQ(
            number(bytes, 214512 + index * 8),
            index == 9 ? 1200000 : 0
        );
    EXPECT_EQ(number(bytes, 215440), 1200000);
    EXPECT_EQ(number(bytes, 215448), 1200000);
    EXPECT_EQ(number(bytes, 215472), 1200000000000ULL);
    EXPECT_EQ(
        result->crc32,
        independentCrc(std::span(bytes).first(215504))
    );
    struct stat info
    {
    };
    ASSERT_EQ(::lstat(finalPath().c_str(), &info), 0);
    EXPECT_TRUE(S_ISREG(info.st_mode));
    EXPECT_EQ(info.st_mode & 07777, 0600);
    EXPECT_EQ(info.st_uid, ::geteuid());
    EXPECT_EQ(info.st_nlink, 1);
    EXPECT_FALSE(std::filesystem::exists(finalPath() + ".partial"));
}
TEST_F(
    NormalAckOperationsTest,
    IndependentDecoderRejectsCorruptionAndWrongLayout
)
{
    ASSERT_TRUE(write());
    const auto original = readFile();
    for (size_t offset :
         {size_t{0},
          size_t{16},
          size_t{224},
          size_t{272},
          size_t{512},
          size_t{64512},
          size_t{215504},
          size_t{215520}})
    {
        auto changed = original;
        changed[offset] ^= Byte{1};
        EXPECT_FALSE(decodeArtifact(changed)) << offset;
    }
    auto shortFile = original;
    shortFile.pop_back();
    EXPECT_FALSE(decodeArtifact(shortFile));
    constexpr std::string_view known = "123456789";
    EXPECT_EQ(
        independentCrc(std::as_bytes(std::span(known))),
        0xcbf43926U
    );
}
TEST_F(
    NormalAckOperationsTest,
    AliasedOwnerOutlivesWrapperWithoutReportSnapshot
)
{
    const auto* address = report.get();
    std::weak_ptr<ReportOwner> lifetime = owner;
    owner.reset();
    ASSERT_FALSE(lifetime.expired());
    const auto count = report.use_count();
    ASSERT_TRUE(write());
    EXPECT_EQ(report.get(), address);
    EXPECT_EQ(report.use_count(), count);
    EXPECT_FALSE(lifetime.expired());
    report.reset();
    EXPECT_TRUE(lifetime.expired());
}
TEST_F(
    NormalAckOperationsTest,
    IncompleteFinalDiagnosticPreservesAbsentP99
)
{
    auto& value = owner->report;
    value.status.p99UpperNanos.reset();
    value.status.cohortComplete = false;
    value.status.seen = 1199999;
    value.status.missing = 1;
    value.status.lifecycleErrors = 3;
    owner->bitmap[0] &= ~std::uint64_t{1};
    ASSERT_TRUE(write());
    const auto bytes = readFile();
    ASSERT_TRUE(decodeArtifact(bytes));
    EXPECT_TRUE(zeros(bytes, 192, 208));
    EXPECT_EQ(number(bytes, 120), 1);
    EXPECT_EQ(number(bytes, 144), 3);
    EXPECT_EQ(
        number(bytes, 64512),
        std::numeric_limits<std::uint64_t>::max() - 1
    );
}
TEST_F(
    NormalAckOperationsTest,
    InvalidFinalPercentileOrOriginalScheduleCannotPublish
)
{
    for (auto mutate :
         std::vector<std::function<void(ReportOwner&)>>{
             [](auto& r) { r.report.status.collectorErrors = 1; },
             [](auto& r) { r.report.status.lifecycleErrors = 1; },
             [](auto& r) { r.report.status.observerFailures = 1; },
             [](auto& r) { r.report.status.cohortComplete = false; },
             [](auto& r) { r.report.status.p99UpperNanos = 1; },
             [](auto& r) { r.bitmap[0] = 0; },
             [](auto& r) { r.rows[4].low++; },
             [](auto& r) { r.rows[4].offset++; },
             [](auto& r)
             { r.rows[4].firstDue += std::chrono::milliseconds(50); },
             [](auto& r) {
                 r.report.status.start += std::chrono::nanoseconds(1);
             },
             [](auto& r) { r.report.histogram.sampleCount--; },
             [](auto& r) { r.report.durableDrained = false; }})
    {
        owner = completedReport();
        report = std::shared_ptr<const NormalAckReport>(
            owner,
            &owner->report
        );
        mutate(*owner);
        const auto result = write();
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), NormalAckArtifactError::Report);
        EXPECT_TRUE(std::filesystem::is_empty(directory));
    }
}
TEST_F(
    NormalAckOperationsTest, EveryPhysicalDrainTailFencesBeforeAnyFile
)
{
    const std::vector<std::function<void()>> mutate{
        [&] { rpc.stopped = false; },
        [&] { rpc.peers = 1; },
        [&] { rpc.active = 1; },
        [&] { rpc.pendingHandlers = 1; },
        [&] { rpc.physicalPeers = 1; },
        [&] { rpc.physicalJobs = 1; },
        [&] { service.stopped = false; },
        [&] { service.active = 1; },
        [&] { service.authInflight = 1; },
        [&] { service.storageInflight = 1; },
        [&] { service.roomInflight = 1; },
        [&] { service.coordinatorPending = 1; },
        [&] { service.authority.stopped = false; },
        [&] { service.authority.writeInFlight = true; },
        [&] { service.authority.pending = 1; },
        [&] { service.authority.roomPending = 1; },
        [&] { service.authority.journal.closed = false; },
        [&] { service.authority.journal.writerStopped = false; },
        [&] { service.authority.journal.pending = 1; },
        [&] { service.authority.journal.pendingBytes = 1; },
        [&] { service.authority.journal.deliveryFailures = 1; },
        [&] { service.authority.journal.reclaimPending = 1; },
        [&] { service.authority.journal.reclaimBytes = 1; },
        [&] { service.archiveEnabled = true; }};
    for (const auto& change : mutate)
    {
        rpc = rpcDrained();
        service = serviceDrained();
        change();
        auto result = write();
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), NormalAckArtifactError::NotDrained);
        EXPECT_TRUE(std::filesystem::is_empty(directory));
    }
    service = serviceDrained();
    service.archiveEnabled = true;
    service.archiver.stopped = true;
    service.archive.closed = service.archive.writerStopped = true;
    ASSERT_TRUE(write());
}
TEST_F(
    NormalAckOperationsTest,
    NullOrUnfinalizedReportAndInvalidBindingDoNotWrite
)
{
    report.reset();
    EXPECT_EQ(write().error(), NormalAckArtifactError::Report);
    report = std::shared_ptr<const NormalAckReport>(
        owner,
        &owner->report
    );
    owner->report.status.finalized = false;
    EXPECT_EQ(write().error(), NormalAckArtifactError::Report);
    owner->report.status.finalized = true;
    EXPECT_EQ(
        writeNormalAckArtifact(directory, {}, rpc, service, report)
            .error(),
        NormalAckArtifactError::Binding
    );
    EXPECT_TRUE(std::filesystem::is_empty(directory));
}
TEST_F(
    NormalAckOperationsTest,
    PartialWritesAndInterruptedWritesOrSyncsCompleteExactly
)
{
    io.write = WriteFault::Partial;
    ASSERT_TRUE(write());
    EXPECT_GT(io.writes, 10000U);
    EXPECT_TRUE(decodeArtifact(readFile()));
    ASSERT_TRUE(std::filesystem::remove(finalPath()));
    io = {};
    io.write = WriteFault::Interrupted;
    io.interruptSyncs = 3;
    ASSERT_TRUE(write());
    EXPECT_GE(io.writes, 4U);
    EXPECT_EQ(io.syncs, 5U);
    EXPECT_TRUE(decodeArtifact(readFile()));
}
TEST_F(
    NormalAckOperationsTest,
    PersistentEintrZeroAndDiskFullAreBoundedFailures
)
{
    for (auto fault :
         {WriteFault::StuckInterrupted,
          WriteFault::Zero,
          WriteFault::NoSpace})
    {
        io = {};
        io.write = fault;
        const auto result = write();
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), NormalAckArtifactError::Write);
        EXPECT_LE(io.writes, 1025U);
        EXPECT_FALSE(std::filesystem::exists(finalPath()));
        EXPECT_TRUE(std::filesystem::exists(finalPath() + ".partial")
        );
        io = {};
        ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial")
        );
    }
}
TEST_F(NormalAckOperationsTest, FileSyncAndCloseFailureNeverPublish)
{
    io.failSync = 1;
    EXPECT_EQ(write().error(), NormalAckArtifactError::Sync);
    EXPECT_FALSE(std::filesystem::exists(finalPath()));
    ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial"));
    io = {};
    io.failClose = true;
    EXPECT_EQ(write().error(), NormalAckArtifactError::Close);
    EXPECT_TRUE(io.closeFailed);
    EXPECT_FALSE(std::filesystem::exists(finalPath()));
}
TEST_F(
    NormalAckOperationsTest,
    RenameAndDirectorySyncFailuresNeverReportSuccess
)
{
    io.failRename = true;
    EXPECT_EQ(write().error(), NormalAckArtifactError::Publish);
    EXPECT_FALSE(std::filesystem::exists(finalPath()));
    ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial"));
    io = {};
    io.failSync = 2;
    EXPECT_EQ(write().error(), NormalAckArtifactError::Sync);
    EXPECT_TRUE(std::filesystem::exists(finalPath()));
    EXPECT_TRUE(decodeArtifact(readFile()));
}
TEST_F(
    NormalAckOperationsTest,
    ExistingFinalAndPartialFilesAreNeverOverwritten
)
{
    {
        std::ofstream file(finalPath());
        file << "existing final";
    }
    EXPECT_EQ(write().error(), NormalAckArtifactError::Publish);
    {
        std::ifstream file(finalPath());
        std::string text;
        std::getline(file, text);
        EXPECT_EQ(text, "existing final");
    }
    ASSERT_TRUE(std::filesystem::remove(finalPath()));
    EXPECT_EQ(write().error(), NormalAckArtifactError::Open);
    ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial"));
    {
        std::ofstream file(finalPath() + ".partial");
        file << "existing partial";
    }
    EXPECT_EQ(write().error(), NormalAckArtifactError::Open);
    {
        std::ifstream file(finalPath() + ".partial");
        std::string text;
        std::getline(file, text);
        EXPECT_EQ(text, "existing partial");
    }
}
TEST_F(
    NormalAckOperationsTest,
    SymlinkTargetsAndDirectoryComponentsCannotEscape
)
{
    const auto marker = directory + "/marker";
    {
        std::ofstream file(marker);
        file << "unchanged";
    }
    ASSERT_EQ(
        ::symlink(marker.c_str(), (finalPath() + ".partial").c_str()),
        0
    );
    EXPECT_EQ(write().error(), NormalAckArtifactError::Open);
    ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial"));
    ASSERT_EQ(::symlink(marker.c_str(), finalPath().c_str()), 0);
    EXPECT_EQ(write().error(), NormalAckArtifactError::Publish);
    ASSERT_TRUE(std::filesystem::remove(finalPath() + ".partial"));
    const auto link = directory + "/link";
    ASSERT_EQ(::symlink(directory.c_str(), link.c_str()), 0);
    EXPECT_EQ(
        writeNormalAckArtifact(link, binding(), rpc, service, report)
            .error(),
        NormalAckArtifactError::Path
    );
    std::ifstream file(marker);
    std::string text;
    std::getline(file, text);
    EXPECT_EQ(text, "unchanged");
}
TEST_F(
    NormalAckOperationsTest,
    RejectsNonprivateAndNoncanonicalDirectories
)
{
    for (const auto& path : std::vector<std::string>{
             "relative",
             directory + "/",
             directory + "/.",
             directory + "/../" +
                 std::filesystem::path(directory).filename().string(),
             directory + "//child",
             std::string(4097, 'x'),
             directory + std::string("\0bad", 4)})
        EXPECT_EQ(
            writeNormalAckArtifact(
                path,
                binding(),
                rpc,
                service,
                report
            )
                .error(),
            NormalAckArtifactError::Path
        );
    ASSERT_EQ(::chmod(directory.c_str(), 0755), 0);
    EXPECT_EQ(write().error(), NormalAckArtifactError::Path);
    EXPECT_TRUE(std::filesystem::is_empty(directory));
}

TEST_F(
    NormalAckOperationsTest,
    DirectoryCloseFailureLeavesNoSuccessReceipt
)
{
    io.failDirectoryClose = true;
    const auto result = write();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), NormalAckArtifactError::Close);
    EXPECT_TRUE(io.closeFailed);
    EXPECT_TRUE(std::filesystem::exists(finalPath()));
    EXPECT_TRUE(decodeArtifact(readFile()));
}
TEST_F(
    NormalAckOperationsTest,
    WriterSuccessAndErrorsRetireAllOwnedDescriptors
)
{
    auto descriptors = []
    {
        return std::distance(
            std::filesystem::directory_iterator("/proc/self/fd"),
            std::filesystem::directory_iterator{}
        );
    };
    const auto baseline = descriptors();
    for (unsigned scenario = 0; scenario < 6; ++scenario)
    {
        io = {};
        if (scenario == 1)
            io.write = WriteFault::NoSpace;
        if (scenario == 2)
            io.failSync = 1;
        if (scenario == 3)
            io.failClose = true;
        if (scenario == 4)
            io.failRename = true;
        if (scenario == 5)
            io.failDirectoryClose = true;
        const auto result = write();
        EXPECT_EQ(result.has_value(), scenario == 0);
        EXPECT_EQ(descriptors(), baseline) << scenario;
        io = {};
        std::filesystem::remove(finalPath());
        std::filesystem::remove(finalPath() + ".partial");
    }
}
TEST_F(
    NormalAckOperationsTest,
    FirstDueAfterStartCannotClaimACompletePercentile
)
{
    auto& row = owner->rows.front();
    row.firstDue = owner->report.status.start +
                   std::chrono::nanoseconds(1);
    row.low = 1;
    row.high = row.lastOrdinal = 1200;
    const auto result = write();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), NormalAckArtifactError::Report);
    EXPECT_TRUE(std::filesystem::is_empty(directory));
}
} // namespace