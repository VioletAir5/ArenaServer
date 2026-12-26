/** @file
 * @brief Independently checks private HOT bytes and publication
 * failures.
 */
#include "../../services/lobby/app/HotOfferOperations.h"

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
#include <optional>\n#include <map>\n#include <stdexcept>\n#include <utility>
#include <span>
#include <string>
#include <thread>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/steady_timer.hpp>
#include <gtest/gtest.h>

#include "../../services/lobby/app/NormalAckOperationsServer.h"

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
using namespace std::chrono_literals;
NormalAckBinding binding()
{
    NormalAckBinding value;
    for (unsigned i = 0; i < 16; ++i)
        value.nonce[i] = Byte(i + 1);
    for (unsigned i = 0; i < 32; ++i)
        value.sourcePin[i] = Byte(255 - i);
    value.pid = 0x0102030405060708ULL;
    value.birthTicks = 0x1112131415161718ULL;
    return value;
}
void be(
    Bytes& bytes,
    std::size_t offset,
    std::uint64_t value,
    std::size_t width = 8
)
{
    for (std::size_t i = 0; i < width; ++i)
        bytes.at(offset + i) = Byte(
            (value >> ((width - i - 1) * 8)) & 255
        );
}
std::uint64_t number(
    std::span<const Byte> bytes,
    std::size_t offset,
    std::size_t width = 8
)
{
    std::uint64_t value = 0;
    for (std::size_t i = offset; i < offset + width; ++i)
        value = value * 256 + std::to_integer<unsigned>(bytes[i]);
    return value;
}
Bytes command(const NormalAckBinding& owner)
{
    Bytes bytes(96);
    std::memcpy(bytes.data(), "HOTOCTL1", 8);
    be(bytes, 8, 1, 2);
    be(bytes, 10, 1, 1);
    std::copy(
        owner.nonce.begin(),
        owner.nonce.end(),
        bytes.begin() + 16
    );
    std::copy(
        owner.sourcePin.begin(),
        owner.sourcePin.end(),
        bytes.begin() + 32
    );
    be(bytes, 64, owner.pid);
    be(bytes, 72, owner.birthTicks);
    be(bytes, 80, 6000000, 4);
    be(bytes, 84, 100000, 4);
    be(bytes, 88, 10000);
    return bytes;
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
    for (auto value : bytes)
        crc = table[(crc ^ std::to_integer<unsigned>(value)) & 255] ^
              (crc >> 8);
    return ~crc;
}
bool zeros(
    std::span<const Byte> bytes, std::size_t begin, std::size_t end
)
{
    return std::all_of(
        bytes.begin() + begin,
        bytes.begin() + end,
        [](Byte value) { return value == Byte{}; }
    );
}
std::filesystem::path privateRoot()
{
    char path[] = "/tmp/arena-hot-ops-XXXXXX";
    if (!::mkdtemp(path))
        throw std::runtime_error("private HOT test directory failed");
    return path;
}
struct Backing
{
    std::array<std::uint8_t, 750000> bitmap{};
    std::array<std::uint32_t, 6000> offers{}, accepted{};
    std::array<HotOfferBracket, 128> brackets{};
    HotOfferReport report;
    Backing()
        : report{{}, {}, bitmap, offers, accepted, brackets}
    {
        auto& s = report.status;
        s.enabled = s.begun = s.stopRequested = s.finalized =
            s.authorityWalClosed = true;
        s.start = Clock::time_point(1s);
        s.end = Clock::time_point(61s);
        s.observerErrors = 41;
        s.physicalCaptures = 0;
        s.peakPhysicalCaptures = 43;
        s.liveSlots = 44;
        s.awaitingReceipts = 45;
        s.peakSlots = 46;
        s.peakAwaitingReceipts = 47;
        s.pollTurns = 48;
        s.receiptLookups = 49;
        s.unchangedSkips = 50;
        s.recordChanges = 51;
        s.exceptionalApiCalls = 52;
        s.bracketSampleCount = 128;
        s.bracketSampleSeen.fill(UINT64_MAX);
        auto& c = s.counts;
        c.offered = 1;
        c.uniqueOffered = 2;
        c.apiAccepted = 3;
        c.apiRejected = 4;
        c.confirmedInWindow = 5;
        c.boundaryUnknown = 6;
        c.outsideWindow = 7;
        c.binBoundaryUnknown = 8;
        c.walAdmitted = 9;
        c.ingressRejected = 10;
        c.completionRejected = 11;
        c.outcomeUnknown = 12;
        c.unknown = 13;
        c.unknownReceipts = 14;
        c.applied = 15;
        c.gap = 16;
        c.duplicate = 17;
        c.stale = 18;
        c.conflict = 19;
        c.notMember = 20;
        c.invalid = 21;
        c.domainReject = 22;
        c.workerOverload = 23;
        c.malformedReceipt = 24;
        c.callbacksPending = 25;
        c.peakPending = 26;
        c.auditOverflow = 27;
        c.unresolved = 28;
        c.generatorMissed = 29;
        c.maxOfferLatenessNanos = 30;
        c.lastOfferedMono = 31;
        c.apiErrors = {101, 102, 103, 104, 105};
        c.completionErrors = {201, 202, 203, 204, 205};
        c.preAhFailures = {301, 302, 303, 304, 305, 306, 307};
        report.identity.room = {71, 8};
        report.identity.player = 101;
        report.identity.externalConnection = 201;
        report.identity.sessionEpoch = 301;
        report.identity.membershipEpoch = 401;
        report.identity.gatewayLength = 32;
        std::memcpy(
            report.identity.gateway.data(),
            "0123456789abcdef0123456789abcdef",
            32
        );
        bitmap.front() = 0x81;
        bitmap.back() = 0x40;
        offers.front() = 0x01020304;
        offers.back() = 0x11223344;
        accepted.front() = 0x05060708;
        accepted.back() = 0x55667788;
        for (std::size_t i = 0; i < 128; ++i)
        {
            const auto ordinal = i < 64 ? i + 1 : 5999937 + i - 64;
            const auto due = 1'000'000'000 +
                             static_cast<std::int64_t>(ordinal - 1) *
                                 10000;
            brackets[i] = {due, due + 1, due + 2};
        }
    }
};
struct ArtifactFixture
{
    std::filesystem::path root{privateRoot()};
    std::shared_ptr<Backing> backing{std::make_shared<Backing>()};
    std::shared_ptr<const HotOfferReport> report{
        backing, &backing->report};
    RpcStats rpc;
    LobbyService::Stats service;
    ArtifactFixture()
    {
        rpc.stopped = true;
        service.stopped = true;
        service.authority.stopped = true;
        service.authority.journal.closed = true;
        service.authority.journal.writerStopped = true;
    }
    ~ArtifactFixture()
    {
        io.enabled = false;
        std::error_code error;
        std::filesystem::remove_all(root, error);
    }
    auto write()
    {
        return writeHotOfferArtifact(
            root.native(),
            binding(),
            rpc,
            rpc,
            service,
            report
        );
    }
    Bytes bytes(const char* filename) const
    {
        std::ifstream stream(root / filename, std::ios::binary);
        std::vector<char> raw{
            std::istreambuf_iterator<char>(stream),
            {}};
        Bytes value(raw.size());
        std::memcpy(value.data(), raw.data(), raw.size());
        return value;
    }
};
struct FaultScope
{
    FaultScope()
    {
        io = {};
        io.enabled = true;
    }
    ~FaultScope()
    {
        io.enabled = false;
    }
};
}
TEST(
    HotOfferOperations,
    ExactRequestHasIndependentMagicBindingAndOriginalDimensions
)
{
    auto bytes = command(binding());
    ASSERT_TRUE(decodeHotOfferStatusRequest(bytes, binding()));
    for (auto size : {0u, 95u, 97u, 16112u})
    {
        auto wrong = bytes;
        wrong.resize(size);
        EXPECT_EQ(
            decodeHotOfferStatusRequest(wrong, binding()).error(),
            NormalAckCodecError::Size
        );
    }
    for (auto offset :
         {0u, 8u, 10u, 11u, 12u, 13u, 14u, 15u, 80u, 84u, 88u})
    {
        auto wrong = bytes;
        wrong[offset] ^= Byte{1};
        EXPECT_EQ(
            decodeHotOfferStatusRequest(wrong, binding()).error(),
            NormalAckCodecError::Header
        );
    }
    for (auto offset : {16u, 31u, 32u, 63u, 64u, 71u, 72u, 79u})
    {
        auto wrong = bytes;
        wrong[offset] ^= Byte{1};
        EXPECT_EQ(
            decodeHotOfferStatusRequest(wrong, binding()).error(),
            NormalAckCodecError::Binding
        );
    }
    auto wrongOwner = binding();
    wrongOwner.nonce.fill(Byte{});
    EXPECT_EQ(
        decodeHotOfferStatusRequest(bytes, wrongOwner).error(),
        NormalAckCodecError::Binding
    );
    EXPECT_FALSE(decodeNormalAckHeader(bytes, binding()));
}
TEST(
    HotOfferOperations,
    ScalarReplyPreservesEveryCountAndReservedByteWithoutPercentile
)
{
    Backing fixture;
    const auto encoded = encodeHotOfferStatus(
        fixture.report.status,
        binding()
    );
    ASSERT_TRUE(encoded);
    const auto& bytes = *encoded;
    EXPECT_EQ(bytes.size(), 640u);
    EXPECT_EQ(std::memcmp(bytes.data(), "HOTOSTA1", 8), 0);
    EXPECT_EQ(number(bytes, 8, 2), 1u);
    EXPECT_EQ(number(bytes, 10, 1), 1u);
    EXPECT_TRUE(zeros(bytes, 11, 16));
    EXPECT_TRUE(zeros(bytes, 100, 104));
    EXPECT_TRUE(zeros(bytes, 624, 640));
    EXPECT_EQ(number(bytes, 80, 4), 6000000u);
    EXPECT_EQ(number(bytes, 84, 4), 100000u);
    EXPECT_EQ(number(bytes, 88), 10000u);
    EXPECT_EQ(number(bytes, 96, 4), 31u);
    EXPECT_EQ(number(bytes, 104), 1000000000u);
    EXPECT_EQ(number(bytes, 112), 61000000000u);
    for (std::size_t i = 0; i < 31; ++i)
        EXPECT_EQ(number(bytes, 120 + i * 8), i + 1);
    for (std::size_t i = 0; i < 5; ++i)
    {
        EXPECT_EQ(number(bytes, 368 + i * 8), 101 + i);
        EXPECT_EQ(number(bytes, 408 + i * 8), 201 + i);
    }
    for (std::size_t i = 0; i < 7; ++i)
        EXPECT_EQ(number(bytes, 448 + i * 8), 301 + i);
    EXPECT_EQ(number(bytes, 504), 41u);
    EXPECT_EQ(number(bytes, 512), 0u);
    EXPECT_EQ(number(bytes, 600), 128u);
    EXPECT_EQ(number(bytes, 608), UINT64_MAX);
    EXPECT_EQ(number(bytes, 616), UINT64_MAX);
    HotOfferStatus notBegun;
    notBegun.enabled = true;
    ASSERT_TRUE(encodeHotOfferStatus(notBegun, binding()));
    notBegun.start = Clock::time_point(1ns);
    EXPECT_EQ(
        encodeHotOfferStatus(notBegun, binding()).error(),
        NormalAckCodecError::Status
    );
    fixture.report.status.end += 1ns;
    EXPECT_EQ(
        encodeHotOfferStatus(fixture.report.status, binding())
            .error(),
        NormalAckCodecError::Status
    );
}
TEST(
    HotOfferOperations,
    ArtifactLiteralLayoutBorrowedArraysAndIndependentCrc
)
{
    ArtifactFixture fixture;
    const auto* bitmap = fixture.report->uniqueness.data();
    const auto receipt = fixture.write();
    ASSERT_TRUE(receipt);
    EXPECT_EQ(receipt->bytes, 802128u);
    EXPECT_STREQ(
        receipt->filename.data(),
        "hot-offer-0102030405060708090a0b0c0d0e0f10.bin"
    );
    EXPECT_EQ(bitmap, fixture.report->uniqueness.data());
    const auto bytes = fixture.bytes(receipt->filename.data());
    ASSERT_EQ(bytes.size(), 802128u);
    EXPECT_EQ(std::memcmp(bytes.data(), "HOTOART1", 8), 0);
    EXPECT_EQ(number(bytes, 10, 1), 0u);
    EXPECT_TRUE(zeros(bytes, 11, 16));
    EXPECT_TRUE(zeros(bytes, 624, 640));
    EXPECT_TRUE(zeros(bytes, 100, 104));
    const auto owner = binding();
    EXPECT_TRUE(std::equal(
        owner.nonce.begin(),
        owner.nonce.end(),
        bytes.begin() + 16
    ));
    EXPECT_TRUE(std::equal(
        owner.sourcePin.begin(),
        owner.sourcePin.end(),
        bytes.begin() + 32
    ));
    EXPECT_EQ(number(bytes, 64), 0x0102030405060708ULL);
    EXPECT_EQ(number(bytes, 72), 0x1112131415161718ULL);
    EXPECT_EQ(number(bytes, 96, 4), 31u);
    EXPECT_EQ(number(bytes, 104), 1000000000u);
    EXPECT_EQ(number(bytes, 112), 61000000000u);
    for (std::size_t i = 0; i < 31; ++i)
        EXPECT_EQ(number(bytes, 120 + i * 8), i + 1);
    EXPECT_EQ(number(bytes, 368), 101u);
    EXPECT_EQ(number(bytes, 440), 205u);
    EXPECT_EQ(number(bytes, 496), 307u);
    EXPECT_EQ(number(bytes, 640), 71u);
    EXPECT_EQ(number(bytes, 648), 8u);
    EXPECT_EQ(number(bytes, 656), 101u);
    EXPECT_EQ(number(bytes, 664), 201u);
    EXPECT_EQ(number(bytes, 672), 301u);
    EXPECT_EQ(number(bytes, 680), 401u);
    EXPECT_EQ(number(bytes, 688, 2), 32u);
    EXPECT_TRUE(zeros(bytes, 690, 696));
    EXPECT_EQ(
        std::memcmp(
            bytes.data() + 696,
            "0123456789abcdef0123456789abcdef",
            32
        ),
        0
    );
    EXPECT_TRUE(zeros(bytes, 728, 824));
    EXPECT_TRUE(zeros(bytes, 876, 880));
    EXPECT_TRUE(zeros(bytes, 928, 1024));
    EXPECT_EQ(number(bytes, 824, 4), 750000u);
    EXPECT_EQ(number(bytes, 828, 4), 6000u);
    EXPECT_EQ(number(bytes, 832, 4), 128u);
    EXPECT_EQ(number(bytes, 836, 4), 24u);
    EXPECT_EQ(number(bytes, 840, 4), 1024u);
    EXPECT_EQ(number(bytes, 844, 4), 32u);
    EXPECT_EQ(number(bytes, 848), 802128u);
    EXPECT_EQ(number(bytes, 856), 60000000000u);
    EXPECT_EQ(number(bytes, 864), 30000000000u);
    EXPECT_EQ(number(bytes, 872, 4), 2048u);
    EXPECT_EQ(number(bytes, 880, 4), 48u);
    EXPECT_EQ(number(bytes, 884, 4), 15u);
    EXPECT_EQ(number(bytes, 888), 1024u);
    EXPECT_EQ(number(bytes, 896), 751024u);
    EXPECT_EQ(number(bytes, 904), 775024u);
    EXPECT_EQ(number(bytes, 912), 799024u);
    EXPECT_EQ(number(bytes, 920), 802096u);
    EXPECT_EQ(bytes[1024], Byte{0x81});
    EXPECT_EQ(bytes[751023], Byte{0x40});
    EXPECT_EQ(number(bytes, 751024, 4), 0x01020304u);
    EXPECT_EQ(number(bytes, 775020, 4), 0x11223344u);
    EXPECT_EQ(number(bytes, 775024, 4), 0x05060708u);
    EXPECT_EQ(number(bytes, 799020, 4), 0x55667788u);
    EXPECT_EQ(number(bytes, 799024), 1000000000u);
    EXPECT_EQ(number(bytes, 799032), 1000000001u);
    EXPECT_EQ(number(bytes, 802072), 60999990000u);
    EXPECT_EQ(number(bytes, 802088), 60999990002u);
    EXPECT_EQ(std::memcmp(bytes.data() + 802096, "HOTOEND1", 8), 0);
    EXPECT_EQ(number(bytes, 802104), 802128u);
    EXPECT_EQ(
        number(bytes, 802112, 4),
        independentCrc(std::span(bytes).first(802096))
    );
    EXPECT_EQ(number(bytes, 802112, 4), receipt->crc32);
    EXPECT_TRUE(zeros(bytes, 802116, 802128));
    struct stat info
    {
    };
    ASSERT_EQ(
        ::stat(
            (fixture.root / receipt->filename.data()).c_str(),
            &info
        ),
        0
    );
    EXPECT_EQ(info.st_mode & 07777, 0600u);
    EXPECT_EQ(info.st_nlink, 1u);
    auto mutated = bytes;
    mutated[1024] ^= Byte{1};
    EXPECT_NE(
        independentCrc(std::span(mutated).first(802096)),
        receipt->crc32
    );
}
TEST(
    HotOfferOperations,
    IncompleteFinalDiagnosticDoesNotRequireSuccessOrResolvedReceipts
)
{
    ArtifactFixture fixture;
    ASSERT_FALSE(fixture.report->status.originalHotGate);
    ASSERT_FALSE(fixture.report->status.auditResolved);
    ASSERT_GT(fixture.report->status.counts.unresolved, 0u);
    EXPECT_TRUE(fixture.write());
}
TEST(
    HotOfferOperations,
    PublicationRequiresBothPhysicalInboundAndSelectedCaptureDrain
)
{
    ArtifactFixture fixture;
    auto business = fixture.rpc;
    business.physicalJobs = 1;
    EXPECT_EQ(
        writeHotOfferArtifact(
            fixture.root.native(),
            binding(),
            business,
            fixture.rpc,
            fixture.service,
            fixture.report
        )
            .error(),
        NormalAckArtifactError::NotDrained
    );
    auto operations = fixture.rpc;
    operations.physicalPeers = 1;
    EXPECT_EQ(
        writeHotOfferArtifact(
            fixture.root.native(),
            binding(),
            fixture.rpc,
            operations,
            fixture.service,
            fixture.report
        )
            .error(),
        NormalAckArtifactError::NotDrained
    );
    fixture.service.authority.journal.reclaimPending = 1;
    EXPECT_EQ(
        fixture.write().error(),
        NormalAckArtifactError::NotDrained
    );
    fixture.service.authority.journal.reclaimPending = 0;
    fixture.backing->report.status.physicalCaptures = 1;
    EXPECT_EQ(
        fixture.write().error(),
        NormalAckArtifactError::Report
    );
    EXPECT_TRUE(std::filesystem::is_empty(fixture.root));
}
TEST(
    HotOfferOperations,
    BindingAndFinalReportStructureFailBeforeAnyFileCreation
)
{
    ArtifactFixture fixture;
    auto wrong = binding();
    wrong.sourcePin.fill(Byte{});
    EXPECT_EQ(
        writeHotOfferArtifact(
            fixture.root.native(),
            wrong,
            fixture.rpc,
            fixture.rpc,
            fixture.service,
            fixture.report
        )
            .error(),
        NormalAckArtifactError::Binding
    );
    EXPECT_EQ(
        writeHotOfferArtifact(
            fixture.root.native(),
            binding(),
            fixture.rpc,
            fixture.rpc,
            fixture.service,
            {}
        )
            .error(),
        NormalAckArtifactError::Report
    );
    fixture.backing->report.identity.gatewayLength = 129;
    EXPECT_EQ(
        fixture.write().error(),
        NormalAckArtifactError::Report
    );
    fixture.backing->report.identity.gatewayLength = 32;
    fixture.backing->report.status.finalized = false;
    EXPECT_EQ(
        fixture.write().error(),
        NormalAckArtifactError::Report
    );
    fixture.backing->report.status.finalized = true;
    fixture.backing->report.status.authorityWalClosed = false;
    EXPECT_EQ(
        fixture.write().error(),
        NormalAckArtifactError::Report
    );
    EXPECT_TRUE(std::filesystem::is_empty(fixture.root));
}

TEST(HotOfferOperations, NoReplaceAndPreservedPrivatePartialEvidence)
{
    ArtifactFixture fixture;
    const auto first = fixture.write();
    ASSERT_TRUE(first);
    const auto original = fixture.bytes(first->filename.data());
    const auto second = fixture.write();
    ASSERT_FALSE(second);
    EXPECT_EQ(second.error(), NormalAckArtifactError::Publish);
    EXPECT_EQ(fixture.bytes(first->filename.data()), original);
    EXPECT_TRUE(std::filesystem::exists(
        fixture.root /
        (std::string(first->filename.data()) + ".partial")
    ));
    EXPECT_EQ(fixture.write().error(), NormalAckArtifactError::Open);
}
TEST(
    HotOfferOperations,
    PrivatePathRejectsSymlinksPermissionsAndTraversalBeforeWriting
)
{
    ArtifactFixture fixture;
    const auto link = fixture.root / "alias";
    std::filesystem::create_directory_symlink(fixture.root, link);
    EXPECT_EQ(
        writeHotOfferArtifact(
            link.native(),
            binding(),
            fixture.rpc,
            fixture.rpc,
            fixture.service,
            fixture.report
        )
            .error(),
        NormalAckArtifactError::Path
    );
    EXPECT_EQ(
        writeHotOfferArtifact(
            fixture.root.native() + "/../" +
                fixture.root.filename().native(),
            binding(),
            fixture.rpc,
            fixture.rpc,
            fixture.service,
            fixture.report
        )
            .error(),
        NormalAckArtifactError::Path
    );
    ASSERT_EQ(::chmod(fixture.root.c_str(), 0755), 0);
    EXPECT_EQ(fixture.write().error(), NormalAckArtifactError::Path);
    ASSERT_EQ(::chmod(fixture.root.c_str(), 0700), 0);
}
TEST(
    HotOfferOperations,
    PartialWritesAndBoundedInterruptedWritesAndSyncsPreserveBytes
)
{
    for (auto fault : {WriteFault::Partial, WriteFault::Interrupted})
    {
        ArtifactFixture fixture;
        std::optional<NormalAckArtifactReceipt> receipt;
        {
            FaultScope scope;
            io.write = fault;
            io.interruptSyncs = 3;
            const auto result = fixture.write();
            ASSERT_TRUE(result);
            receipt = *result;
        }
        const auto bytes = fixture.bytes(receipt->filename.data());
        ASSERT_EQ(bytes.size(), 802128u);
        EXPECT_EQ(
            independentCrc(std::span(bytes).first(802096)),
            receipt->crc32
        );
    }
}
TEST(
    HotOfferOperations,
    WriteFailuresReturnNoSuccessAndKeepPrivateEvidence
)
{
    for (auto fault :
         {WriteFault::Zero,
          WriteFault::NoSpace,
          WriteFault::StuckInterrupted})
    {
        ArtifactFixture fixture;
        {
            FaultScope scope;
            io.write = fault;
            const auto result = fixture.write();
            ASSERT_FALSE(result);
            EXPECT_EQ(result.error(), NormalAckArtifactError::Write);
            EXPECT_LE(io.writes, 1025u);
        }
        EXPECT_FALSE(std::filesystem::is_empty(fixture.root));
        for (const auto& entry :
             std::filesystem::directory_iterator(fixture.root))
            EXPECT_TRUE(
                entry.path().filename().native().ends_with(".partial")
            );
    }
}
TEST(
    HotOfferOperations,
    CheckedSyncCloseAndNoReplaceFailuresRemainDistinct
)
{
    for (unsigned fault = 0; fault < 5; ++fault)
    {
        ArtifactFixture fixture;
        {
            FaultScope scope;
            io.failSync = fault < 2 ? fault + 1 : 0;
            io.failClose = fault == 2;
            io.failRename = fault == 3;
            io.failDirectoryClose = fault == 4;
            const auto result = fixture.write();
            ASSERT_FALSE(result);
            EXPECT_EQ(
                result.error(),
                fault < 2    ? NormalAckArtifactError::Sync
                : fault == 3 ? NormalAckArtifactError::Publish
                             : NormalAckArtifactError::Close
            );
        }
        EXPECT_FALSE(std::filesystem::is_empty(fixture.root));
    }
}
\nnamespace\n
{
    \nusing namespace std::chrono_literals;
    using namespace service::lobby;
    using namespace service::lobby::app;
    namespace rpc = arena::rpc;
    using Client = arena::internal_rpc::Client;
    using Tcp = boost::asio::ip::tcp;
    constexpr const char* nonce = "0102030405060708090a0b0c0d0e0f10";
    constexpr const char*
        sourcePin = "0102030405060708090a0b0c0d0e0f1011"
                    "12131415161718191a1b1c1d1e1f20";
    const std::string token(48, 'O');
    constexpr std::array names{
        "ARENA_NORMAL_ACK_CAPTURE",
        "ARENA_NORMAL_ACK_OPERATIONS_PORT",
        "ARENA_NORMAL_ACK_REPORT_DIR",
        "ARENA_NORMAL_ACK_RUN_NONCE",
        "ARENA_NORMAL_ACK_SOURCE_PIN",
        "ARENA_OPERATIONS_TOKEN"};
    struct Environment
    {
        std::map<std::string, std::optional<std::string>> saved;
        Environment()
        {
            for (auto name : names)
            {
                if (const auto* value = std::getenv(name))
                    saved[name] = value;
                else
                    saved[name] = std::nullopt;
                ::unsetenv(name);
            }
        }
        ~Environment()
        {
            for (const auto& [name, value] : saved)
                if (value)
                    ::setenv(name.c_str(), value->c_str(), 1);
                else
                    ::unsetenv(name.c_str());
        }
        void enable(const std::filesystem::path& root)
        {
            ::setenv("ARENA_NORMAL_ACK_CAPTURE", "1", 1);
            ::setenv("ARENA_NORMAL_ACK_REPORT_DIR", root.c_str(), 1);
            ::setenv("ARENA_NORMAL_ACK_RUN_NONCE", nonce, 1);
            ::setenv("ARENA_NORMAL_ACK_SOURCE_PIN", sourcePin, 1);
            ::setenv("ARENA_OPERATIONS_TOKEN", token.c_str(), 1);
        }
    };
    void put(
        std::string & bytes,
        std::size_t offset,
        std::uint64_t value,
        std::size_t width = 8
    )
    {
        for (std::size_t i = 0; i < width; ++i)
            bytes.at(offset + i) = static_cast<char>(
                (value >> ((width - i - 1) * 8)) & 255
            );
    }
    std::uint64_t read(
        std::string_view bytes,
        std::size_t offset,
        std::size_t width = 8
    )
    {
        std::uint64_t value = 0;
        for (std::size_t i = 0; i < width; ++i)
            value = value * 256 +
                    static_cast<unsigned char>(bytes[offset + i]);
        return value;
    }
    std::string message(
        const NormalAckBinding& binding,
        NormalAckCommand command
    )
    {
        // Literal independent wire builder; no production encoder
        // builds requests.
        std::string bytes(
            command == NormalAckCommand::Arm ? 16112 : 96,
            '\0'
        );
        bytes.replace(0, 8, "NACKCTL1");
        put(bytes, 8, 1, 2);
        put(bytes, 10, static_cast<unsigned>(command), 1);
        std::memcpy(bytes.data() + 16, binding.nonce.data(), 16);
        std::memcpy(bytes.data() + 32, binding.sourcePin.data(), 32);
        put(bytes, 64, binding.pid);
        put(bytes, 72, binding.birthTicks);
        put(bytes, 80, 1000, 4);
        put(bytes, 84, 1200, 4);
        put(bytes, 88, 50000000);
        if (command == NormalAckCommand::Arm)
        {
            for (std::size_t i = 0; i < 1000; ++i)
            {
                put(bytes, 96 + i * 16, i + 1);
                put(bytes, 104 + i * 16, 1);
            }
            put(bytes, 16096, 1001);
            put(bytes, 16104, 1);
        }
        return bytes;
    }
    std::size_t entries(const char* path)
    {
        return static_cast<std::size_t>(std::distance(
            std::filesystem::directory_iterator(path),
            std::filesystem::directory_iterator{}
        ));
    }
    class HotOperationsServerTest : public testing::Test
    {
    protected:
        void SetUp() override
        {
            // io_context keeps reactor descriptors until its own
            // destruction. Initialize both reactors before counting
            // fixture-owned resources.
            for (auto* context : {&io, &serviceIo})
            {
                {
                    Tcp::acceptor listener(
                        *context,
                        Tcp::endpoint(
                            boost::asio::ip::address_v4::loopback(),
                            0
                        )
                    );
                    boost::asio::steady_timer timer(*context);
                    timer.expires_after(1s);
                    timer.async_wait(
                        [](const boost::system::error_code&) {}
                    );
                    timer.cancel();
                }
                context->restart();
                context->poll();
            }
            fdBaseline = entries("/proc/self/fd");
            threadBaseline = entries("/proc/self/task");
            root = privateRoot();
            environment.enable(root);
            config = *normalAckOperationsConfig();
            // These owned inert loopback listeners prevent accidental
            // contact with another process. No Auth/Storage mock API
            // or PG process is started.
            for (auto& listener : dependencies)
                listener = std::make_unique<Tcp::acceptor>(
                    serviceIo,
                    Tcp::endpoint(
                        boost::asio::ip::address_v4::loopback(),
                        0
                    )
                );
            LobbyService::Config settings;
            settings.normalAckObservation = true;
            settings.hotOfferObservation = true;
            settings.authority.journal.directory = root / "lobby";
            settings.authority.bootId = "normal-operations-unit";
            settings.authority.wallNow = []
            {
                return std::chrono::duration_cast<
                           std::chrono::seconds>(
                           std::chrono::system_clock::now()
                               .time_since_epoch()
                )
                    .count();
            };
            settings.authority.rooms.externalTicks = true;
            settings.authority.rooms.externalSettlement = true;
            settings.auth.endpoint = {
                boost::asio::ip::address_v4::loopback(),
                dependencies[0]->local_endpoint().port()};
            settings.auth.token = std::string(48, 'A');
            settings.auth.maxInflight = 2;
            settings.storage.endpoint = {
                boost::asio::ip::address_v4::loopback(),
                dependencies[1]->local_endpoint().port()};
            settings.storage.token = std::string(48, 'S');
            settings.storage.maxInflight = 2;
            settings.rooms.nodes = {
                {"room-a",
                 {boost::asio::ip::address_v4::loopback(),
                  dependencies[2]->local_endpoint().port()}}};
            settings.rooms.token = std::string(48, 'R');
            settings.rooms.maxInflight = 2;
            service = std::make_shared<LobbyService>(
                serviceIo.get_executor(),
                std::move(settings)
            );
            ASSERT_TRUE(until(
                [&]
                {
                    const auto stats = service->stats();
                    return stats.failed || (stats.initialized &&
                                            stats.authority.ready);
                }
            ));
            ASSERT_FALSE(service->stats().failed);
            server = std::make_unique<NormalAckOperationsServer>(
                io.get_executor(),
                config,
                service,
                token
            );
            client = std::make_unique<Client>(
                io.get_executor(),
                endpoint(),
                4
            );
        }
        void TearDown() override
        {
            driveService = true;
            if (client)
                client->stop();
            if (server)
                server->stop();
            EXPECT_TRUE(until(
                [&]
                {
                    return (!client || client->stats().stopped) &&
                           (!server || (server->stats().stopped &&
                                        !server->commandPending()));
                }
            ));
            client.reset();
            server.reset();
            if (service)
            {
                service->stop();
                EXPECT_TRUE(
                    until([&] { return service->stats().stopped; })
                );
                EXPECT_TRUE(service->stats().authority.journal.closed
                );
                EXPECT_EQ(
                    service->stats().authority.journal.pending,
                    0u
                );
                service.reset();
            }
            for (auto& listener : dependencies)
                listener.reset();
            io.restart();
            io.poll();
            serviceIo.restart();
            serviceIo.poll();
            std::error_code error;
            std::filesystem::remove_all(root, error);
            EXPECT_FALSE(error);
            EXPECT_TRUE(until(
                [&]
                {
                    return entries("/proc/self/fd") == fdBaseline &&
                           entries("/proc/self/task") ==
                               threadBaseline;
                }
            ));
        }
        template <class Predicate>
        bool until(
            Predicate predicate, std::chrono::milliseconds budget = 4s
        )
        {
            const auto end = std::chrono::steady_clock::now() +
                             budget;
            while (!predicate() &&
                   std::chrono::steady_clock::now() < end)
            {
                io.restart();
                io.run_for(1ms);
                if (driveService)
                {
                    serviceIo.restart();
                    serviceIo.run_for(1ms);
                }
                std::this_thread::sleep_for(1ms);
            }
            return predicate();
        }
        Tcp::endpoint endpoint() const
        {
            return {
                boost::asio::ip::address_v4::loopback(),
                server->port()};
        }
        rpc::Request request(
            NormalAckCommand command = NormalAckCommand::Status
        ) const
        {
            rpc::Request value;
            value.set_method(
                command == NormalAckCommand::Arm
                    ? "lobby.normal_ack.arm"
                : command == NormalAckCommand::Stop
                    ? "lobby.normal_ack.stop"
                    : "lobby.normal_ack.status"
            );
            value.set_protocol_version(1);
            value.set_caller_service("operations");
            value.set_target_service("lobby");
            value.set_service_token(token);
            value.add_service_path("operations");
            value.set_correlation_id("normal-operations-unit");
            value.set_payload(message(config.binding, command));
            return value;
        }
        rpc::Request hotRequest() const
        {
            auto value = request();
            value.set_method("lobby.hot_offer.status");
            const auto bytes = command(config.binding);
            value.set_payload(bytes.data(), bytes.size());
            return value;
        }
        rpc::Response call(rpc::Request value)
        {
            auto result = std::make_shared<
                std::optional<rpc::Response>>();
            auto admitted = client->call(
                std::move(value),
                {},
                [result](auto reply)
                { result->emplace(std::move(reply)); }
            );
            if (!admitted)
            {
                rpc::Response reply;
                reply.set_status(admitted.error());
                return reply;
            }
            if (!until([&] { return result->has_value(); }))
                throw std::runtime_error(
                    "private operations reply missing"
                );
            if (!until(
                    [&]
                    {
                        return !server->stats().physicalPeers &&
                               !server->commandPending();
                    }
                ))
                throw std::runtime_error(
                    "private operations response tail missing"
                );
            return std::move(**result);
        }
        Environment environment;
        std::filesystem::path root;
        NormalAckOperationsConfig config;
        boost::asio::io_context io, serviceIo;
        std::array<std::unique_ptr<Tcp::acceptor>, 3> dependencies;
        std::shared_ptr<LobbyService> service;
        std::unique_ptr<NormalAckOperationsServer> server;
        std::unique_ptr<Client> client;
        bool driveService{true};
        std::size_t fdBaseline{0}, threadBaseline{0};
    };
    TEST_F(
        HotOperationsServerTest,
        RealHotOwnerReplyIsSeparateAndNormalV1StillWorks
    )
    {
        const auto hot = call(hotRequest());
        ASSERT_EQ(hot.status(), rpc::OK);
        ASSERT_EQ(hot.payload().size(), 640u);
        EXPECT_EQ(hot.payload().substr(0, 8), "HOTOSTA1");
        EXPECT_EQ(
            read(hot.payload(), 96, 4),
            1u
        ); // Enabled, not begun, no success/P99 inference.
        EXPECT_EQ(read(hot.payload(), 344), 6000000u);
        EXPECT_EQ(read(hot.payload(), 104), 0u);
        EXPECT_EQ(read(hot.payload(), 112), 0u);
        const auto normal = call(request());
        ASSERT_EQ(normal.status(), rpc::OK);
        ASSERT_EQ(normal.payload().size(), 208u);
        EXPECT_EQ(normal.payload().substr(0, 8), "NACKCTL1");
        EXPECT_FALSE(service->finalHotOfferReport());
        EXPECT_FALSE(server->commandPending());
    }
    TEST_F(
        HotOperationsServerTest,
        HotHeaderBindingAndClosedMethodRejectBeforeServiceObservation
    )
    {
        auto wrong = hotRequest();
        (*wrong.mutable_payload())[16] ^= 1;
        EXPECT_EQ(
            call(std::move(wrong)).status(),
            rpc::INVALID_ARGUMENT
        );
        auto normalBytes = hotRequest();
        normalBytes.set_payload(
            message(config.binding, NormalAckCommand::Status)
        );
        EXPECT_EQ(
            call(std::move(normalBytes)).status(),
            rpc::INVALID_ARGUMENT
        );
        auto arm = hotRequest();
        arm.set_method("lobby.hot_offer.arm");
        EXPECT_NE(call(std::move(arm)).status(), rpc::OK);
        auto credential = hotRequest();
        credential.set_service_token(std::string(48, 'X'));
        EXPECT_NE(call(std::move(credential)).status(), rpc::OK);
        EXPECT_FALSE(service->finalHotOfferReport());
        EXPECT_FALSE(server->commandPending());
    }
    TEST_F(
        HotOperationsServerTest,
        HotCancellationKeepsPhysicalCreditUntilActualOwnerCallbackRetires
    )
    {
        driveService = false;
        auto result = std::make_shared<std::optional<rpc::Response>>(
        );
        auto admitted = client->call(
            hotRequest(),
            {},
            [result](auto reply)
            { result->emplace(std::move(reply)); }
        );
        ASSERT_TRUE(admitted);
        ASSERT_TRUE(until([&] { return server->commandPending(); }));
        EXPECT_EQ(server->stats().physicalJobs, 1u);
        admitted->cancel();
        admitted->cancel();
        ASSERT_TRUE(until(
            [&] {
                return result->has_value() &&
                       server->stats().cancelled == 1;
            }
        ));
        EXPECT_TRUE(server->commandPending());
        EXPECT_EQ(server->stats().physicalJobs, 1u);
        server->stop();
        EXPECT_FALSE(server->stats().stopped);
        driveService = true;
        ASSERT_TRUE(until(
            [&] {
                return server->stats().stopped &&
                       !server->commandPending();
            }
        ));
        EXPECT_EQ(server->stats().physicalJobs, 0u);
        EXPECT_EQ(server->stats().physicalPeers, 0u);
        EXPECT_FALSE(service->stats().stopping);
        EXPECT_FALSE(service->finalHotOfferReport());
    }
    TEST_F(
        HotOperationsServerTest,
        HotStopCannotInventCallbackDrainForAPausedRealOwner
    )
    {
        driveService = false;
        auto result = std::make_shared<std::optional<rpc::Response>>(
        );
        ASSERT_TRUE(client->call(
            hotRequest(),
            {},
            [result](auto reply)
            { result->emplace(std::move(reply)); }
        ));
        ASSERT_TRUE(until([&] { return server->commandPending(); }));
        server->stop();
        ASSERT_TRUE(until([&] { return result->has_value(); }));
        EXPECT_FALSE(server->stats().stopped);
        EXPECT_TRUE(server->commandPending());
        driveService = true;
        ASSERT_TRUE(until(
            [&] {
                return server->stats().stopped &&
                       !server->commandPending();
            }
        ));
        EXPECT_FALSE(service->stats().stopping);
    }
