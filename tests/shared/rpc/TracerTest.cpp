#include "tracing/Tracer.h"

#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <google/protobuf/struct.pb.h>
#include <google/protobuf/util/json_util.h>
#include <gtest/gtest.h>

namespace arena::tracing
{
namespace
{
using google::protobuf::Struct;

Struct readRecord(const std::string& bytes)
{
    EXPECT_TRUE(bytes.ends_with('\n'));
    EXPECT_EQ(bytes.find('\n'), bytes.size() - 1);
    Struct record;
    const auto result = google::protobuf::util::JsonStringToMessage(
        bytes,
        &record
    );
    EXPECT_TRUE(result.ok()) << result.ToString();
    return record;
}

const Struct& firstEntry(const Struct& row, const char* field)
{
    return row.fields().at(field).list_value().values(0).struct_value(
    );
}

const Struct& resourceSpan(const Struct& record)
{
    return firstEntry(record, "resourceSpans");
}

const Struct& recordedSpan(const Struct& record)
{
    return firstEntry(
        firstEntry(resourceSpan(record), "scopeSpans"),
        "spans"
    );
}

std::string_view textField(const Struct& row, const char* field)
{
    return row.fields().at(field).string_value();
}

double numericField(const Struct& row, const char* field)
{
    return row.fields().at(field).number_value();
}

double statusCode(const Struct& span)
{
    return numericField(
        span.fields().at("status").struct_value(),
        "code"
    );
}

struct Recorder
{
    std::vector<std::string> records;
    Tracer tracer{
        Service::Lobby,
        [this](std::string_view bytes)
        {
            records.emplace_back(bytes);
            return logging::WriteResult{
                bytes.size(),
                logging::WriteState::Progress};
        }};
};

TEST(
    TracerTest, CapturesRootAndChildWithOtlpIdentityDurationAndStatus
)
{
    Recorder capture;
    auto root = capture.tracer.start("match.join", SpanKind::Server);
    ASSERT_TRUE(root.context());
    auto name = std::string("match.assign");
    auto child = capture.tracer.start(
        name,
        SpanKind::Internal,
        &*root.context()
    );
    ASSERT_TRUE(child.context());
    EXPECT_EQ(root.context()->traceId(), child.context()->traceId());
    EXPECT_NE(
        root.context()->parentId(),
        child.context()->parentId()
    );
    EXPECT_TRUE(root.context()->view().ends_with("-01"));
    name = "reassigned";
    root.finish(false);
    child.finish(true);
    child.finish(false);
    ASSERT_EQ(capture.records.size(), 2U);
    const auto rootRecord = readRecord(capture.records[0]);
    const auto& rootSpan = recordedSpan(rootRecord);
    const auto& resource = resourceSpan(rootRecord)
                               .fields()
                               .at("resource")
                               .struct_value();
    const auto& attribute = firstEntry(resource, "attributes");
    EXPECT_EQ(textField(attribute, "key"), "service.name");
    EXPECT_EQ(
        textField(
            attribute.fields().at("value").struct_value(),
            "stringValue"
        ),
        "lobby"
    );
    const auto& scope = firstEntry(
        resourceSpan(rootRecord),
        "scopeSpans"
    );
    EXPECT_EQ(
        textField(scope.fields().at("scope").struct_value(), "name"),
        "arena.tracing"
    );
    EXPECT_EQ(rootSpan.fields().count("parentSpanId"), 0U);
    EXPECT_EQ(
        textField(rootSpan, "traceId"),
        root.context()->traceId()
    );
    EXPECT_EQ(
        textField(rootSpan, "spanId"),
        root.context()->parentId()
    );
    EXPECT_EQ(numericField(rootSpan, "kind"), 2);
    EXPECT_EQ(numericField(rootSpan, "flags"), 1);
    EXPECT_EQ(statusCode(rootSpan), 1);

    const auto childRecord = readRecord(capture.records[1]);
    const auto& childSpan = recordedSpan(childRecord);
    EXPECT_EQ(textField(childSpan, "name"), "match.assign");
    EXPECT_EQ(
        textField(childSpan, "traceId"),
        root.context()->traceId()
    );
    EXPECT_EQ(
        textField(childSpan, "parentSpanId"),
        root.context()->parentId()
    );
    EXPECT_EQ(
        textField(childSpan, "spanId"),
        child.context()->parentId()
    );
    EXPECT_EQ(numericField(childSpan, "kind"), 1);
    EXPECT_EQ(statusCode(childSpan), 2);
    const auto began = std::stoull(
        std::string(textField(childSpan, "startTimeUnixNano"))
    );
    const auto ended = std::stoull(
        std::string(textField(childSpan, "endTimeUnixNano"))
    );
    EXPECT_GT(began, 0U);
    EXPECT_GE(ended, began);
    const auto stats = capture.tracer.stats();
    EXPECT_EQ(stats.started, 2U);
    EXPECT_EQ(stats.exported, 2U);
    EXPECT_EQ(stats.dropped, 0U);
}

TEST(
    TracerTest, CompletesExactlyOnceAcrossMovesAndKeepsInheritedFlags
)
{
    Recorder capture;
    const auto parent = parseTraceParent(
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-82"
    );
    ASSERT_TRUE(parent);
    {
        auto displaced = capture.tracer.start(
            "abandoned",
            SpanKind::Internal
        );
        auto active = capture.tracer.start(
            "room.create",
            SpanKind::Client,
            &*parent
        );
        ASSERT_TRUE(active.context());
        EXPECT_TRUE(active.context()->view().ends_with("-83"));
        displaced = std::move(active);
        EXPECT_FALSE(active.context());
        active.finish(false);
        auto moved = std::move(displaced);
        EXPECT_FALSE(displaced.context());
        EXPECT_TRUE(moved.context());
        EXPECT_EQ(capture.records.size(), 1U);
    }
    ASSERT_EQ(capture.records.size(), 2U);
    const auto replaced = readRecord(capture.records[0]);
    const auto abandoned = readRecord(capture.records[1]);
    EXPECT_EQ(statusCode(recordedSpan(replaced)), 2);
    const auto& child = recordedSpan(abandoned);
    EXPECT_EQ(statusCode(child), 2);
    EXPECT_EQ(textField(child, "traceId"), parent->traceId());
    EXPECT_EQ(textField(child, "parentSpanId"), parent->parentId());
    EXPECT_EQ(numericField(child, "flags"), 0x83);
}

TEST(TracerTest, CountsRejectedAndUnwrittenRecordsWithoutRetry)
{
    unsigned sends = 0;
    const Tracer tracer{
        Service::Gateway,
        [&sends](std::string_view)
        {
            ++sends;
            return logging::WriteResult{
                0,
                logging::WriteState::WouldBlock};
        }};
    Span inactive;
    inactive.finish(true);
    EXPECT_FALSE(inactive.context());
    EXPECT_FALSE(tracer.start("bad\"name", SpanKind::Server).context()
    );
    EXPECT_FALSE(
        tracer.start(std::string(65, 'a'), SpanKind::Server).context()
    );
    EXPECT_FALSE(
        tracer.start("login", static_cast<SpanKind>(0)).context()
    );
    auto ok = tracer.start(std::string(64, 'a'), SpanKind::Server);
    ASSERT_TRUE(ok.context());
    ok.finish(false);
    ok.finish(true);
    EXPECT_EQ(sends, 1U);
    const auto stats = tracer.stats();
    EXPECT_EQ(stats.started, 1U);
    EXPECT_EQ(stats.exported, 0U);
    EXPECT_EQ(stats.dropped, 4U);
}
} // namespace
} // namespace arena::tracing
