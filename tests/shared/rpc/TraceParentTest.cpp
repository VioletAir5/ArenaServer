#include "tracing/TraceParent.h"

#include <set>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

namespace
{
using namespace arena::tracing;
constexpr std::string_view
    known = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
static_assert(!std::is_default_constructible_v<TraceParent>);
static_assert(std::is_trivially_copyable_v<TraceParent>);
static_assert(sizeof(TraceParent) <= 64);
} // namespace

TEST(TraceParentCodec, CanonicalVersionZeroOwnsItsInput)
{
    std::string input(known);
    const auto parent = parseTraceParent(input);
    ASSERT_TRUE(parent);
    input.assign(input.size(), 'x');
    EXPECT_EQ(parent->view(), known);
    EXPECT_EQ(parent->traceId(), "4bf92f3577b34da6a3ce929d0e0e4736");
    EXPECT_EQ(parent->parentId(), "00f067aa0ba902b7");
    EXPECT_EQ(parent->view().size(), 55U);
    const auto copy = *parent;
    EXPECT_EQ(copy.view(), parent->view());
}

TEST(TraceParentCodec, AllFlagsArePreservedWithoutNormalization)
{
    constexpr char digits[] = "0123456789abcdef";
    for (unsigned flags = 0; flags < 256; ++flags)
    {
        std::string input(known);
        input[53] = digits[flags >> 4];
        input[54] = digits[flags & 15];
        const auto parent = parseTraceParent(input);
        ASSERT_TRUE(parent);
        EXPECT_EQ(parent->view(), input);
    }
}

TEST(TraceParentCodec, RejectsMalformedVersionLengthHexAndZeroIds)
{
    std::vector<std::string> invalid{
        "",
        std::string(known.substr(0, 54)),
        std::string(known) + "x",
        " " + std::string(known),
        std::string(known) + "\n"};
    for (const auto index :
         {0U, 1U, 2U, 3U, 34U, 35U, 36U, 51U, 52U, 53U, 54U})
    {
        auto input = std::string(known);
        input[index] = 'G';
        invalid.push_back(std::move(input));
    }
    auto input = std::string(known);
    input.replace(0, 2, "01");
    invalid.push_back(input);
    input.replace(0, 2, "ff");
    invalid.push_back(input);
    input = known;
    input.replace(3, 32, 32, '0');
    invalid.push_back(input);
    input = known;
    input.replace(36, 16, 16, '0');
    invalid.push_back(input);
    input = known;
    input[10] = '\0';
    invalid.push_back(input);
    input = known;
    input[3] = 'A';
    invalid.push_back(input);
    for (std::size_t index = 0; index < invalid.size(); ++index)
    {
        SCOPED_TRACE(index);
        EXPECT_FALSE(parseTraceParent(invalid[index]));
    }
}

TEST(
    TraceParentCodec,
    FreshSecureRootsAreNonzeroAndUseRequestedSampleBit
)
{
    std::set<std::string> traces, parents;
    for (const bool sampled : {false, true})
        for (unsigned index = 0; index < 8; ++index)
        {
            const auto root = makeTraceParent(sampled);
            ASSERT_TRUE(root);
            EXPECT_TRUE(parseTraceParent(root->view()));
            EXPECT_EQ(root->view().substr(53), sampled ? "01" : "00");
            EXPECT_NE(root->traceId(), std::string(32, '0'));
            EXPECT_NE(root->parentId(), std::string(16, '0'));
            EXPECT_TRUE(
                traces.insert(std::string(root->traceId())).second
            );
            EXPECT_TRUE(
                parents.insert(std::string(root->parentId())).second
            );
        }
}
