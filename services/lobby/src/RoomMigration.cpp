/** @file
 * @brief Encodes and plans bounded per-room coordinator transactions.
 */
#include "lobby/RoomMigration.h"

#include <algorithm>
#include <array>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <vector>

#include <google/protobuf/io/coded_stream.h>
#include <google/protobuf/io/zero_copy_stream_impl_lite.h>
#include <google/protobuf/message.h>
#include <google/protobuf/wire_format_lite.h>
#include <openssl/sha.h>

#include "lobby_state.pb.h"
#include "room/RoomWire.h"

namespace service::lobby
{
namespace
{
namespace wire = arena::lobby_state;
using Error = RoomDirectoryError;
constexpr std::size_t wireLimit = 4 * 1024 * 1024;
constexpr std::size_t itemLimit = 65536;
constexpr std::string_view prefix = "room-directory/";
constexpr std::string_view replayPrefix = "room-directory/replay/";
constexpr std::string_view archivePrefix = "room-directory/archive/";
constexpr std::string_view metaKey = "room-directory/meta";
constexpr auto maximum = std::numeric_limits<std::uint64_t>::max();

bool label(std::string_view value)
{
    return !value.empty() && value.size() <= 128 &&
           std::all_of(
               value.begin(),
               value.end(),
               [](unsigned char c) { return c >= 33 && c <= 126; }
           );
}
bool validImageProof(std::string_view value)
{
    return value.size() == 64 &&
           std::all_of(
               value.begin(),
               value.end(),
               [](char c) {
                   return (c >= '0' && c <= '9') ||
                          (c >= 'a' && c <= 'f');
               }
           );
}
bool identity(RoomIdentity id)
{
    return id.room && id.incarnation;
}
std::string suffix(RoomIdentity id)
{
    return std::to_string(id.room) + "/" +
           std::to_string(id.incarnation);
}
std::string roomKey(RoomIdentity id)
{
    return std::string(roomRecordKeyPrefix) + suffix(id);
}
std::string replayKey(RoomIdentity id, std::uint64_t first)
{
    return std::string(replayPrefix) + suffix(id) + "/" +
           std::to_string(first);
}
bool known(
    const google::protobuf::Message& value,
    std::size_t& items,
    int depth = 0
)
{
    if (depth > 32 || ++items > itemLimit)
        return false;
    const auto* r = value.GetReflection();
    if (r->GetUnknownFields(value).field_count())
        return false;
    std::vector<const google::protobuf::FieldDescriptor*> fields;
    r->ListFields(value, &fields);
    for (const auto* f : fields)
        if (f->cpp_type() ==
            google::protobuf::FieldDescriptor::CPPTYPE_MESSAGE)
        {
            if (f->is_repeated())
                for (int i = 0; i < r->FieldSize(value, f); ++i)
                {
                    if (!known(
                            r->GetRepeatedMessage(value, f, i),
                            items,
                            depth + 1
                        ))
                        return false;
                }
            else if (!known(
                         r->GetMessage(value, f),
                         items,
                         depth + 1
                     ))
                return false;
        }
    return true;
}
template <class T> bool parse(std::string_view bytes, T& message)
{
    if (bytes.empty() || bytes.size() > wireLimit ||
        !message.ParseFromArray(
            bytes.data(),
            static_cast<int>(bytes.size())
        ))
        return false;
    std::size_t items = 0;
    // Canonical re-encoding rejects duplicated scalars and alternate
    // encodings.
    return known(message, items) &&
           message.SerializeAsString() == bytes;
}
RoomWorkerImage decodeImage(const wire::DirectoryImage& image)
{
    return {
        image.tick(),
        image.checksum(),
        image.cursor(),
        image.checkpoint(),
        image.logical_tick()};
}
void encodeOperation(
    const RoomOperation& op, wire::DirectoryOperation* out
)
{
    out->set_id(op.id);
    out->set_kind(static_cast<unsigned>(op.kind));
    out->set_tick(op.tick);
    out->set_payload(op.payload);
}
RoomOperation decodeOperation(const wire::DirectoryOperation& op)
{
    return {
        op.id(),
        static_cast<RoomIngressKind>(op.kind()),
        op.tick(),
        op.payload()};
}
static_assert(
    RoomReceipt::Fingerprint{}.size() == SHA256_DIGEST_LENGTH
);

RoomReceipt::Fingerprint
operationFingerprint(const RoomOperation& operation)
{
    wire::DirectoryOperation out;
    encodeOperation(operation, &out);
    const auto bytes = out.SerializeAsString();
    RoomReceipt::Fingerprint hash;
    if (!SHA256(
            reinterpret_cast<const unsigned char*>(bytes.data()),
            bytes.size(),
            reinterpret_cast<unsigned char*>(hash.data())
        ))
        throw std::runtime_error("operation fingerprint unavailable");
    return hash;
}
/** @brief Reuses independently computed operation digests within one
 * plan. */
class OperationFingerprintCache
{
public:
    /// Bounds retained digests independently of numeric sequence
    /// values.
    explicit OperationFingerprintCache(std::size_t limit)
        : m_limit(limit)
    {
    }

    /// Switching lifetimes also clears empty-room validation history.
    void select(RoomIdentity room)
    {
        if (!m_room || *m_room != room)
        {
            m_room = room;
            m_firstSequence = 0;
            m_digests.clear();
        }
    }

    /// Checks the current receipt against an owned, independently
    /// computed SHA.
    bool matches(
        RoomIdentity room,
        std::uint64_t sequence,
        const RoomOperation& operation,
        const RoomReceipt::Fingerprint& expected
    )
    {
        select(room);
        if (!m_digests.empty() && sequence >= m_firstSequence)
        {
            const auto offset = sequence - m_firstSequence;
            if (offset < m_digests.size())
            {
                const auto&
                    digest = m_digests[static_cast<std::size_t>(offset
                    )];
                return expected == digest;
            }
            if (offset != m_digests.size())
            {
                m_digests.clear();
                m_firstSequence = sequence;
            }
        }
        else
        {
            m_digests.clear();
            m_firstSequence = sequence;
        }
        const auto actual = operationFingerprint(operation);
        if (actual != expected)
            return false;
        if (m_digests.size() < m_limit)
        {
            // First actual hash allocates the bounded contiguous
            // storage.
            if (m_digests.capacity() < m_limit)
                m_digests.reserve(m_limit);
            m_digests.push_back(actual);
        }
        return true;
    }

private:
    /// Full room lifetime; public room IDs alone are insufficient.
    std::optional<RoomIdentity> m_room;
    /// First cached sequence, never combined with size using
    /// addition.
    std::uint64_t m_firstSequence{0};
    /// Owns fixed-size digests, never operation or receipt
    /// references.
    std::vector<RoomReceipt::Fingerprint> m_digests;
    /// At most initial inbox capacity plus this plan's command count.
    const std::size_t m_limit;
};

using Wire = google::protobuf::internal::WireFormatLite;

/** @brief Counts canonical protobuf fields and saturates at the room
 * wire limit. */
class RoomWireSize
{
public:
    /// Counts a nonzero uint32 field.
    void uint32Field(int field, std::uint32_t value)
    {
        if (value)
            add(tagSize(field) + Wire::UInt32Size(value));
    }
    /// Counts a nonzero uint64 field.
    void uint64Field(int field, std::uint64_t value)
    {
        if (value)
            add(tagSize(field) + Wire::UInt64Size(value));
    }
    /// Counts a nonzero ZigZag signed field.
    void sint64Field(int field, std::int64_t value)
    {
        if (value)
            add(tagSize(field) + Wire::SInt64Size(value));
    }
    /// Counts a nonempty string or bytes field.
    void bytesField(int field, std::string_view value)
    {
        if (!value.empty())
            lengthDelimited(field, value.size());
    }
    /// Counts a present nested message, including an empty one.
    template <class Fields>
    void message(int field, const Fields& fields)
    {
        RoomWireSize nested;
        fields(nested);
        lengthDelimited(field, nested.size());
    }
    /// Returns the exact size or the over-limit sentinel.
    std::size_t size() const
    {
        return m_size;
    }

private:
    static std::size_t tagSize(int field)
    {
        return Wire::UInt32Size(
            Wire::MakeTag(field, Wire::WIRETYPE_VARINT)
        );
    }
    void lengthDelimited(int field, std::size_t bytes)
    {
        add(tagSize(field) + Wire::UInt64Size(bytes));
        add(bytes);
    }
    void add(std::size_t bytes)
    {
        if (m_size > wireLimit || bytes > wireLimit - m_size)
            m_size = wireLimit + 1;
        else
            m_size += bytes;
    }
    /// Saturates at wireLimit + 1 before any addition can overflow.
    std::size_t m_size{0};
};

/** @brief Writes canonical protobuf fields into a bounded output
 * stream. */
class RoomWireWriter
{
public:
    /// Uses the caller's stream for the room and its nested messages.
    explicit RoomWireWriter(
        google::protobuf::io::CodedOutputStream& output
    )
        : m_output(output)
    {
    }
    /// Writes a nonzero uint32 field.
    void uint32Field(int field, std::uint32_t value)
    {
        if (value)
            Wire::WriteUInt32(field, value, &m_output);
    }
    /// Writes a nonzero uint64 field.
    void uint64Field(int field, std::uint64_t value)
    {
        if (value)
            Wire::WriteUInt64(field, value, &m_output);
    }
    /// Writes a nonzero ZigZag signed field.
    void sint64Field(int field, std::int64_t value)
    {
        if (value)
            Wire::WriteSInt64(field, value, &m_output);
    }
    /// Writes a nonempty string or bytes field.
    void bytesField(int field, std::string_view value)
    {
        if (value.empty())
            return;
        lengthPrefix(field, value.size());
        m_output.WriteRaw(
            value.data(),
            static_cast<int>(value.size())
        );
    }
    /// Writes a present nested message and its measured length
    /// prefix.
    template <class Fields>
    void message(int field, const Fields& fields)
    {
        RoomWireSize nested;
        fields(nested);
        lengthPrefix(field, nested.size());
        fields(*this);
    }

private:
    void lengthPrefix(int field, std::size_t bytes)
    {
        Wire::WriteTag(
            field,
            Wire::WIRETYPE_LENGTH_DELIMITED,
            &m_output
        );
        m_output.WriteVarint32(static_cast<std::uint32_t>(bytes));
    }
    /// Writes within the measured room buffer.
    google::protobuf::io::CodedOutputStream& m_output;
};

/** @brief Visits room fields in protobuf order for size checks and
 * WAL encoding. */
template <class Sink>
void roomFields(Sink& sink, const RoomRouteRecord& room)
{
    using Room = wire::DirectoryRoom;
    sink.uint32Field(Room::kVersionFieldNumber, 2);
    sink.uint64Field(Room::kRoomIdFieldNumber, room.identity.room);
    sink.uint64Field(
        Room::kIncarnationFieldNumber,
        room.identity.incarnation
    );
    sink.bytesField(Room::kOwnerFieldNumber, room.owner);
    sink.uint64Field(Room::kOwnerEpochFieldNumber, room.ownerEpoch);
    sink.message(
        Room::kImageFieldNumber,
        [&](auto& image)
        {
            using Image = wire::DirectoryImage;
            image.uint64Field(
                Image::kTickFieldNumber,
                room.image.tick
            );
            image.uint64Field(
                Image::kChecksumFieldNumber,
                room.image.checksum
            );
            image.uint64Field(
                Image::kCursorFieldNumber,
                room.image.cursor
            );
            image.bytesField(
                Image::kCheckpointFieldNumber,
                room.image.checkpoint
            );
            image.uint64Field(
                Image::kLogicalTickFieldNumber,
                room.image.logicalTick
            );
        }
    );
    sink.uint64Field(
        Room::kNextSequenceFieldNumber,
        room.nextSequence
    );
    sink.uint64Field(
        Room::kAdmittedTickFieldNumber,
        room.admittedTick
    );
    sink.uint64Field(Room::kInitialTickFieldNumber, room.initialTick);
    for (const auto& input : room.inbox)
    {
        sink.message(
            Room::kInboxFieldNumber,
            [&](auto& row)
            {
                using Input = wire::DirectoryInput;
                row.uint64Field(
                    Input::kSequenceFieldNumber,
                    input.sequence
                );
                row.message(
                    Input::kOperationFieldNumber,
                    [&](auto& op)
                    {
                        using Operation = wire::DirectoryOperation;
                        op.bytesField(
                            Operation::kIdFieldNumber,
                            input.operation.id
                        );
                        op.uint32Field(
                            Operation::kKindFieldNumber,
                            static_cast<std::uint32_t>(
                                input.operation.kind
                            )
                        );
                        op.uint64Field(
                            Operation::kTickFieldNumber,
                            input.operation.tick
                        );
                        op.bytesField(
                            Operation::kPayloadFieldNumber,
                            input.operation.payload
                        );
                    }
                );
            }
        );
    }
    for (const auto& [id, receipt] : room.receipts)
    {
        sink.message(
            Room::kReceiptsFieldNumber,
            [&](auto& row)
            {
                using Receipt = wire::DirectoryReceipt;
                row.bytesField(Receipt::kIdFieldNumber, id);
                row.uint64Field(
                    Receipt::kSequenceFieldNumber,
                    receipt.sequence
                );
                row.bytesField(
                    Receipt::kFingerprintFieldNumber,
                    std::string_view(
                        receipt.fingerprint.data(),
                        receipt.fingerprint.size()
                    )
                );
                row.sint64Field(
                    Receipt::kExpiresAtFieldNumber,
                    receipt.expiresAt
                );
                row.uint32Field(
                    Receipt::kAppliedFieldNumber,
                    receipt.applied
                );
                row.bytesField(
                    Receipt::kResponseFieldNumber,
                    receipt.response
                );
            }
        );
    }
    sink.uint64Field(
        Room::kMigrationWatermarkFieldNumber,
        room.migrationWatermark
    );
    if (room.handoff)
    {
        const auto& h = *room.handoff;
        sink.message(
            Room::kHandoffFieldNumber,
            [&](auto& row)
            {
                using Handoff = wire::DirectoryHandoff;
                row.uint64Field(Handoff::kIdFieldNumber, h.id);
                row.bytesField(Handoff::kSourceFieldNumber, h.source);
                row.bytesField(Handoff::kTargetFieldNumber, h.target);
                row.uint64Field(
                    Handoff::kSourceEpochFieldNumber,
                    h.sourceEpoch
                );
                row.uint64Field(
                    Handoff::kTargetEpochFieldNumber,
                    h.targetEpoch
                );
                row.uint64Field(
                    Handoff::kAbortEpochFieldNumber,
                    h.abortEpoch
                );
                row.uint64Field(
                    Handoff::kCutoffFieldNumber,
                    h.cutoff
                );
                row.sint64Field(
                    Handoff::kDeadlineFieldNumber,
                    h.deadline
                );
                row.uint32Field(
                    Handoff::kPhaseFieldNumber,
                    static_cast<std::uint32_t>(h.phase)
                );
                row.bytesField(
                    Handoff::kFrozenFingerprintFieldNumber,
                    h.frozenFingerprint
                );
            }
        );
    }
    sink.uint32Field(
        Room::kLifecycleFieldNumber,
        static_cast<std::uint32_t>(room.lifecycle)
    );
    sink.bytesField(
        Room::kFirstJoinTraceIdFieldNumber,
        room.matchJoinTraces[0].view()
    );
    sink.bytesField(
        Room::kSecondJoinTraceIdFieldNumber,
        room.matchJoinTraces[1].view()
    );
    if (room.matchJoinTraceParents[0])
        sink.bytesField(
            Room::kFirstJoinTraceparentFieldNumber,
            room.matchJoinTraceParents[0]->view()
        );
    if (room.matchJoinTraceParents[1])
        sink.bytesField(
            Room::kSecondJoinTraceparentFieldNumber,
            room.matchJoinTraceParents[1]->view()
        );
}

/** @brief Counts the canonical room encoding, saturated at wireLimit
 * + 1. */
std::size_t roomWireSize(const RoomRouteRecord& room)
{
    RoomWireSize size;
    roomFields(size, room);
    return size.size();
}

/** @brief Encodes an admitted room directly into its measured WAL
 * buffer. */
std::optional<std::string>
encodeRoom(const RoomRouteRecord& room, std::size_t size)
{
    if (size > wireLimit)
        return std::nullopt;
    std::string bytes(size, '\0');
    {
        google::protobuf::io::ArrayOutputStream buffer(
            bytes.data(),
            static_cast<int>(size)
        );
        google::protobuf::io::CodedOutputStream output(&buffer);
        RoomWireWriter writer(output);
        roomFields(writer, room);
        output.Trim();
        if (output.HadError() ||
            output.ByteCount() != static_cast<int>(size))
            return std::nullopt;
    }
    return bytes;
}
bool decodeRoom(std::string_view bytes, RoomRouteRecord& room)
{
    wire::DirectoryRoom in;
    if (!parse(bytes, in) || in.version() != 2 || !in.has_image())
        return false;
    room.identity = {in.room_id(), in.incarnation()};
    room.owner = in.owner();
    room.ownerEpoch = in.owner_epoch();
    room.image = decodeImage(in.image());
    room.nextSequence = in.next_sequence();
    room.admittedTick = in.admitted_tick();
    room.initialTick = in.initial_tick();
    if (in.lifecycle() >
        static_cast<unsigned>(RoomRouteLifecycle::Retired))
        return false;
    room.lifecycle = static_cast<RoomRouteLifecycle>(in.lifecycle());
    room.migrationWatermark = in.migration_watermark();
    for (const auto& row : in.inbox())
    {
        if (!row.has_operation() ||
            row.operation().kind() >
                static_cast<unsigned>(RoomIngressKind::Membership))
            return false;
        room.inbox.push_back(
            {row.sequence(), decodeOperation(row.operation())}
        );
    }
    room.receipts.reserve(static_cast<std::size_t>(in.receipts_size())
    );
    for (const auto& row : in.receipts())
    {
        RoomReceipt::Fingerprint digest;
        if (row.fingerprint().size() != digest.size() ||
            (!room.receipts.empty() &&
             room.receipts.rbegin()->first >= row.id()))
            return false;
        std::copy(
            row.fingerprint().begin(),
            row.fingerprint().end(),
            digest.begin()
        );
        room.receipts.emplace_hint(
            room.receipts.end(),
            row.id(),
            RoomReceipt{
                row.sequence(),
                digest,
                row.expires_at(),
                row.applied(),
                row.response()}
        );
    }
    if (in.has_handoff())
    {
        const auto& h = in.handoff();
        if (h.phase() >
            static_cast<unsigned>(RoomMigrationPhase::Aborted))
            return false;
        room.handoff = RoomHandoff{
            h.id(),
            h.source(),
            h.target(),
            h.source_epoch(),
            h.target_epoch(),
            h.abort_epoch(),
            h.cutoff(),
            h.deadline(),
            static_cast<RoomMigrationPhase>(h.phase()),
            h.frozen_fingerprint()};
    }
    const std::array sources{
        std::string_view(in.first_join_trace_id()),
        std::string_view(in.second_join_trace_id())};
    for (std::size_t i = 0; i < sources.size(); ++i)
        if (!sources[i].empty())
        {
            const auto trace = arena::logging::readTraceId(sources[i]
            );
            if (!trace)
                return false;
            room.matchJoinTraces[i] = *trace;
        }
    const std::array parents{
        std::string_view(in.first_join_traceparent()),
        std::string_view(in.second_join_traceparent())};
    for (std::size_t i = 0; i < parents.size(); ++i)
        if (!parents[i].empty())
        {
            const auto parent = arena::tracing::parseTraceParent(
                parents[i]
            );
            if (!parent)
                return false;
            room.matchJoinTraceParents[i] = parent;
        }
    return encodeRoom(room, roomWireSize(room)) == bytes;
}
bool validImage(
    const RoomWorkerImage& image, const RoomDirectoryLimits& limits
)
{
    return !image.checkpoint.empty() &&
           image.checkpoint.size() <= limits.maxImageBytes;
}
bool validOperation(
    const RoomOperation& op, const RoomDirectoryLimits& limits
)
{
    if (!label(op.id) ||
        static_cast<unsigned>(op.kind) >
            static_cast<unsigned>(RoomIngressKind::Membership) ||
        op.payload.size() > limits.maxOperationBytes)
        return false;
    return op.kind == RoomIngressKind::Tick
               ? op.tick != 0
               : op.tick == 0 && !op.payload.empty();
}
bool terminal(RoomMigrationPhase phase)
{
    return phase == RoomMigrationPhase::Committed ||
           phase == RoomMigrationPhase::Aborted;
}
/** @brief Applies the shared ordered Accept validation to one private
 * record. */
std::expected<void, Error> applyAccept(
    RoomRouteRecord& room,
    const RoomAccept& c,
    const RoomDirectoryLimits& limits,
    std::int64_t now
)
{
    if (c.epoch != room.ownerEpoch)
        return std::unexpected(Error::StaleEpoch);
    if (room.lifecycle == RoomRouteLifecycle::Retired ||
        (room.lifecycle == RoomRouteLifecycle::Closing &&
         c.operation.kind != RoomIngressKind::Tick))
        return std::unexpected(Error::Phase);
    if (!validOperation(c.operation, limits))
        return std::unexpected(Error::Invalid);
    const auto fingerprint = operationFingerprint(c.operation);
    if (const auto receipt = room.receipts.find(c.operation.id);
        receipt != room.receipts.end())
        return receipt->second.fingerprint == fingerprint
                   ? std::expected<void, Error>{}
                   : std::unexpected(Error::Conflict);
    if (room.inbox.size() >= limits.maxInbox ||
        room.receipts.size() >= limits.maxReceipts)
        return std::unexpected(Error::Capacity);
    if (room.nextSequence == maximum)
        return std::unexpected(Error::Exhausted);
    if (now > std::numeric_limits<std::int64_t>::max() -
                  limits.receiptRetentionNanos)
        return std::unexpected(Error::Exhausted);
    if (c.operation.kind == RoomIngressKind::Tick)
    {
        if (room.admittedTick == maximum ||
            c.operation.tick != room.admittedTick + 1)
            return std::unexpected(Error::Invalid);
        room.admittedTick = c.operation.tick;
    }
    const auto sequence = room.nextSequence++;
    room.inbox.push_back({sequence, c.operation});
    room.receipts.emplace(
        c.operation.id,
        RoomReceipt{
            sequence,
            fingerprint,
            now + limits.receiptRetentionNanos,
            false,
            {}}
    );
    return {};
}

enum class ReceiptValidation
{
    Full,
    CheckedTransition
};

bool validRoom(
    const RoomRouteRecord& room,
    const RoomDirectoryLimits& limits,
    std::vector<std::uint64_t>& sequences,
    ReceiptValidation receipts,
    OperationFingerprintCache* fingerprints = nullptr
)
{
    if (!identity(room.identity) || !label(room.owner) ||
        !room.ownerEpoch || !validImage(room.image, limits) ||
        !room.nextSequence ||
        room.image.cursor >= room.nextSequence ||
        room.initialTick > room.image.tick ||
        room.image.logicalTick > room.admittedTick ||
        room.inbox.size() > limits.maxInbox ||
        room.receipts.size() > limits.maxReceipts ||
        static_cast<unsigned>(room.lifecycle) >
            static_cast<unsigned>(RoomRouteLifecycle::Retired) ||
        (room.lifecycle == RoomRouteLifecycle::Retired &&
         !room.inbox.empty()) ||
        room.nextSequence - room.image.cursor - 1 !=
            room.inbox.size())
        return false;
    if (receipts == ReceiptValidation::Full)
    {
        // Validate all recovered or unrestricted receipt rows,
        // including uniqueness by sequence even when their keys
        // differ.
        sequences.clear();
        sequences.reserve(room.receipts.size());
        for (const auto& [id, r] : room.receipts)
        {
            if (!label(id) || !r.sequence ||
                r.sequence >= room.nextSequence || r.expiresAt < 0 ||
                r.response.size() > limits.maxOperationBytes ||
                r.applied != (r.sequence <= room.image.cursor) ||
                (!r.applied && !r.response.empty()))
                return false;
            sequences.push_back(r.sequence);
        }
        std::sort(sequences.begin(), sequences.end());
        if (std::adjacent_find(sequences.begin(), sequences.end()) !=
            sequences.end())
            return false;
    }
    if (fingerprints)
        fingerprints->select(room.identity);
    auto cursor = room.image.cursor;
    auto tick = room.image.logicalTick;
    for (const auto& input : room.inbox)
    {
        if (input.sequence != ++cursor ||
            !validOperation(input.operation, limits))
            return false;
        const auto receipt = room.receipts.find(input.operation.id);
        if (receipt == room.receipts.end() ||
            receipt->second.sequence != input.sequence ||
            !(fingerprints
                  ? fingerprints->matches(
                        room.identity,
                        input.sequence,
                        input.operation,
                        receipt->second.fingerprint
                    )
                  : receipt->second.fingerprint ==
                        operationFingerprint(input.operation)))
            return false;
        if (input.operation.kind == RoomIngressKind::Tick)
        {
            if (tick == maximum || input.operation.tick != ++tick)
                return false;
        }
    }
    if (tick != room.admittedTick)
        return false;
    if (!room.handoff)
        return room.migrationWatermark == 0;
    const auto& h = *room.handoff;
    if (room.lifecycle != RoomRouteLifecycle::Active &&
        !terminal(h.phase))
        return false;
    if (!h.id || h.id != room.migrationWatermark ||
        !label(h.source) || !label(h.target) ||
        h.source == h.target || !h.sourceEpoch ||
        h.sourceEpoch > maximum - 2 ||
        h.targetEpoch != h.sourceEpoch + 1 ||
        h.abortEpoch != h.sourceEpoch + 2 ||
        h.cutoff >= room.nextSequence || h.deadline <= 0)
        return false;
    if (h.phase == RoomMigrationPhase::Committed)
        return room.owner == h.target &&
               room.ownerEpoch == h.targetEpoch &&
               room.image.cursor >= h.cutoff &&
               validImageProof(h.frozenFingerprint);
    if (h.phase == RoomMigrationPhase::Aborted)
        return room.owner == h.source &&
               room.ownerEpoch == h.abortEpoch &&
               (h.frozenFingerprint.empty() ||
                validImageProof(h.frozenFingerprint));
    if (room.owner != h.source || room.ownerEpoch != h.sourceEpoch)
        return false;
    if (h.phase == RoomMigrationPhase::Preparing)
        return !h.cutoff && h.frozenFingerprint.empty();
    if (h.phase == RoomMigrationPhase::Freezing)
        return h.cutoff >= room.image.cursor &&
               h.frozenFingerprint.empty();
    return room.image.cursor == h.cutoff &&
           h.frozenFingerprint ==
               roomImageFingerprint(room.identity, room.image);
}
bool validRoom(
    const RoomRouteRecord& room, const RoomDirectoryLimits& limits
)
{
    std::vector<std::uint64_t> sequences;
    return validRoom(
        room,
        limits,
        sequences,
        ReceiptValidation::Full
    );
}
std::string
encodeReplay(RoomIdentity id, const RoomReplayExtent& extent)
{
    wire::DirectoryReplay out;
    out.set_version(2);
    out.set_room_id(id.room);
    out.set_incarnation(id.incarnation);
    out.set_first_tick(extent.firstTick);
    out.set_last_tick(extent.lastTick);
    out.set_payload(extent.bytes);
    return out.SerializeAsString();
}
/** @brief Uses a separate bounded namespace without changing
 * directory v2. */
std::string archiveKey(RoomIdentity id)
{
    return std::string(archivePrefix) + suffix(id);
}
bool validArchiveHead(const RoomArchiveHead& head)
{
    return identity(head.identity) &&
           validImageProof(head.reference.digest) &&
           head.reference.group < 64 &&
           head.archivedThrough > head.initialTick &&
           head.recordCount ==
               head.archivedThrough - head.initialTick &&
           head.sourceBytes >= head.recordCount &&
           (head.recordCount > maximum / (wireLimit + 256) ||
            head.sourceBytes <= head.recordCount * (wireLimit + 256));
}
std::string encodeArchiveHead(const RoomArchiveHead& head)
{
    wire::DirectoryArchiveHead out;
    out.set_version(1);
    out.set_room_id(head.identity.room);
    out.set_incarnation(head.identity.incarnation);
    out.set_pack_digest(head.reference.digest);
    out.set_pack_group(head.reference.group);
    out.set_initial_tick(head.initialTick);
    out.set_archived_through(head.archivedThrough);
    out.set_record_count(head.recordCount);
    out.set_source_bytes(head.sourceBytes);
    return out.SerializeAsString();
}
bool decodeArchiveHead(std::string_view bytes, RoomArchiveHead& head)
{
    wire::DirectoryArchiveHead in;
    if (!parse(bytes, in) || in.version() != 1)
        return false;
    head = {
        {in.room_id(), in.incarnation()},
        {in.pack_digest(), in.pack_group()},
        in.initial_tick(),
        in.archived_through(),
        in.record_count(),
        in.source_bytes()};
    return validArchiveHead(head);
}
std::string metadata(std::string_view boot)
{
    wire::DirectoryMeta out;
    out.set_version(2);
    out.set_boot_id(std::string(boot));
    return out.SerializeAsString();
}
} // namespace

std::uint64_t
RoomMigration::Candidate::expectedRevision() const noexcept
{
    return m_expected;
}
const std::vector<AtomicJournal::Mutation>&
RoomMigration::Candidate::mutations() const noexcept
{
    return m_mutations;
}
const RoomDirectory&
RoomMigration::Candidate::planned() const noexcept
{
    return *m_planned;
}
RoomMigration::RoomMigration(
    RoomDirectoryLimits limits,
    std::string boot,
    const ReplayArchiveStore* archiveStore
)
    : m_limits(limits)
    , m_boot(std::move(boot))
    , m_archiveStore(archiveStore)
{
    if (!label(m_boot) || !limits.maxRooms ||
        limits.maxRooms > itemLimit || !limits.maxInbox ||
        !limits.maxReceipts || limits.maxInbox > limits.maxReceipts ||
        limits.maxReceipts > itemLimit || !limits.maxOperationBytes ||
        limits.maxOperationBytes > wireLimit ||
        !limits.maxImageBytes ||
        limits.maxImageBytes > service::room::wire::kMaxImageBytes ||
        !limits.maxReplayBytes || limits.maxReplayBytes > wireLimit ||
        !limits.maxCommands || limits.maxCommands > itemLimit ||
        limits.receiptRetentionNanos <= 0 ||
        limits.receiptRetentionNanos > 3'600'000'000'000LL)
        throw std::invalid_argument(
            "invalid bounded room directory configuration"
        );
    // Root + image + optional handoff, two messages per pending
    // input, and one per receipt must fit the strict recovery node
    // budget.
    if (limits.maxReceipts > itemLimit - 3 ||
        limits.maxInbox > (itemLimit - 3 - limits.maxReceipts) / 2)
        throw std::invalid_argument(
            "room directory exceeds wire item budget"
        );
}
std::expected<
    std::shared_ptr<const RoomDirectory>,
    RoomMigration::Error>
RoomMigration::load(const AtomicJournal& store) const
{
    try
    {
        auto rooms = std::make_shared<RoomDirectory::Routes>();
        // Durable keys are lexical. Stage in numeric identity order
        // so recovery can populate the contiguous index in one pass.
        std::map<RoomIdentity, std::shared_ptr<const RoomRouteRecord>>
            recovered;
        auto out = std::shared_ptr<RoomDirectory>(
            new RoomDirectory(rooms)
        );
        auto archives = std::make_shared<RoomDirectory::ArchiveHeads>(
        );
        if (store.stats().poisoned)
            return std::unexpected(Error::NotDurable);
        out->m_boot = m_boot;
        out->m_limits = m_limits;
        out->m_durable = store.snapshot();
        out->m_revision = out->m_durable->revision;
        out->m_controlRevision = out->m_revision;
        const auto meta = out->m_durable->values.find(
            std::string(metaKey)
        );
        bool any = false;
        std::map<
            RoomIdentity,
            std::vector<std::pair<std::uint64_t, std::uint64_t>>>
            extents;
        std::size_t replayRecords = 0;
        for (const auto& [key, bytes] : out->m_durable->values)
        {
            if (!key.starts_with(prefix))
                continue;
            any = true;
            if (key == metaKey)
                continue;
            if (key.starts_with(roomRecordKeyPrefix))
            {
                RoomRouteRecord record;
                if (!decodeRoom(bytes, record) ||
                    !validRoom(record, m_limits) ||
                    key != roomKey(record.identity))
                    return std::unexpected(Error::Invalid);
                if (recovered.size() >= m_limits.maxRooms)
                    return std::unexpected(Error::Capacity);
                if (record.lifecycle != RoomRouteLifecycle::Retired)
                    for (auto existing = recovered.lower_bound(
                             RoomIdentity{record.identity.room, 0}
                         );
                         existing != recovered.end() &&
                         existing->first.room == record.identity.room;
                         ++existing)
                        if (existing->second->lifecycle !=
                            RoomRouteLifecycle::Retired)
                            return std::unexpected(Error::Invalid);
                auto saved = std::make_shared<const RoomRouteRecord>(
                    std::move(record)
                );
                if (!recovered.emplace(saved->identity, saved).second)
                    return std::unexpected(Error::Invalid);
            }
            else if (key.starts_with(replayPrefix))
            {
                wire::DirectoryReplay r;
                if (!parse(bytes, r) || r.version() != 2 ||
                    !identity({r.room_id(), r.incarnation()}) ||
                    !r.first_tick() ||
                    r.last_tick() < r.first_tick() ||
                    r.payload().empty() ||
                    r.payload().size() > m_limits.maxReplayBytes ||
                    key != replayKey(
                               {r.room_id(), r.incarnation()},
                               r.first_tick()
                           ))
                    return std::unexpected(Error::Invalid);
                if (++replayRecords > itemLimit)
                    return std::unexpected(Error::Capacity);
                extents[{r.room_id(), r.incarnation()}].push_back(
                    {r.first_tick(), r.last_tick()}
                );
            }
            else if (key.starts_with(archivePrefix))
            {
                RoomArchiveHead head;
                if (!decodeArchiveHead(bytes, head) ||
                    key != archiveKey(head.identity))
                    return std::unexpected(Error::Invalid);
                if (archives->size() >= m_limits.maxRooms)
                    return std::unexpected(Error::Capacity);
                if (!archives->emplace(head.identity, std::move(head))
                         .second)
                    return std::unexpected(Error::Invalid);
            }
            else
                return std::unexpected(Error::Invalid);
        }
        if (any)
        {
            wire::DirectoryMeta m;
            if (meta == out->m_durable->values.end() ||
                !parse(meta->second, m) || m.version() != 2 ||
                !label(m.boot_id()))
                return std::unexpected(Error::Invalid);
            if (m.boot_id() != m_boot)
                return std::unexpected(Error::BootMismatch);
        }
        rooms->insert(
            boost::container::ordered_unique_range,
            std::make_move_iterator(recovered.begin()),
            std::make_move_iterator(recovered.end())
        );
        recovered.clear();
        for (const auto& [id, spans] : extents)
            if (!rooms->contains(id))
                return std::unexpected(Error::Invalid);
        for (const auto& [id, head] : *archives)
        {
            const auto* room = out->find(id);
            if (!room || head.initialTick != room->initialTick ||
                head.archivedThrough >= room->image.tick)
                return std::unexpected(Error::Invalid);
        }
        if (!archives->empty())
            out->m_archives = std::move(archives);
        for (const auto& [id, room] : *rooms)
        {
            auto& spans = extents[id];
            std::sort(spans.begin(), spans.end());
            const auto* archived = out->archive(id);
            auto end = archived ? archived->archivedThrough
                                : room->initialTick;
            for (const auto& [first, last] : spans)
            {
                if (end == maximum || first != end + 1)
                    return std::unexpected(Error::Invalid);
                end = last;
            }
            if (end != room->image.tick)
                return std::unexpected(Error::Invalid);
        }
        out->m_replayRecords = replayRecords;
        return out;
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Error::Capacity);
    }
    catch (...)
    {
        return std::unexpected(Error::Invalid);
    }
}

std::expected<RoomMigration::ArchiveSelection, RoomMigration::Error>
RoomMigration::selectArchives(
    const RoomDirectory& base,
    ArchiveBudget budget,
    std::optional<RoomIdentity> after
) const
{
    if (base.m_boot != m_boot || base.m_limits != m_limits ||
        !base.m_durable)
        return std::unexpected(Error::Invalid);
    if (base.m_revision != base.m_durable->revision)
        return std::unexpected(Error::NotDurable);
    if (!budget.maxGroups || budget.maxGroups > 64 ||
        !budget.maxRecords || budget.maxRecords > 4096 ||
        budget.maxWireBytes < 48 ||
        budget.maxWireBytes > 1024 * 1024 ||
        !budget.maxRecordsPerRoom ||
        budget.maxRecordsPerRoom > 4096 || !budget.maxVisitedRooms ||
        budget.maxVisitedRooms > itemLimit)
        return std::unexpected(Error::Invalid);
    if (after && !identity(*after))
        return std::unexpected(Error::Invalid);
    try
    {
        ArchiveSelection result;
        result.after = after;
        if (base.m_rooms->empty())
            return result;
        const auto visitLimit = std::min(
            budget.maxVisitedRooms,
            base.m_rooms->size()
        );
        auto position = after ? base.m_rooms->upper_bound(*after)
                              : base.m_rooms->begin();
        if (position == base.m_rooms->end())
            position = base.m_rooms->begin();
        for (std::size_t visited = 0; visited < visitLimit; ++visited)
        {
            if (result.groups.size() == budget.maxGroups ||
                result.records == budget.maxRecords)
                break;
            const auto id = position->first;
            const auto& route = *position->second;
            if (++position == base.m_rooms->end())
                position = base.m_rooms->begin();
            const auto previousAfter = result.after;
            result.after = id;
            ++result.visitedRooms;
            const auto* prior = base.archive(id);
            const auto through = prior ? prior->archivedThrough
                                       : route.initialTick;
            if (through > route.image.tick)
                return std::unexpected(Error::Invalid);
            if (route.image.tick - through <= 1)
                continue;
            ReplayArchiveStore::Group group{
                id.room,
                id.incarnation,
                through + 1,
                through,
                prior ? std::optional(prior->reference)
                      : std::nullopt,
                {}};
            // ARRPACK1 has a 16-byte header, 32-byte digest, 40-byte
            // group frame, optional 68-byte predecessor and 16 bytes
            // of framing per original record. No payload is recoded.
            const auto headerBytes = std::size_t{40} +
                                     (prior ? 68 : 0);
            const auto packBytes = result.groups.empty()
                                       ? std::size_t{48}
                                       : result.wireBytes;
            auto groupBytes = headerBytes;
            std::size_t sourceBytes = 0;
            bool packFull = false;
            const auto endTick = route.image.tick - 1;
            for (auto tick = through + 1;
                 tick <= endTick &&
                 group.records.size() < budget.maxRecordsPerRoom &&
                 group.records.size() <
                     budget.maxRecords - result.records;
                 ++tick)
            {
                const auto key = replayKey(id, tick);
                const auto found = base.m_durable->values.find(key);
                if (found == base.m_durable->values.end())
                    return std::unexpected(Error::NotDurable);
                wire::DirectoryReplay extent;
                if (!parse(found->second, extent) ||
                    extent.version() != 2 ||
                    extent.room_id() != id.room ||
                    extent.incarnation() != id.incarnation ||
                    extent.first_tick() != tick ||
                    extent.last_tick() < tick ||
                    extent.last_tick() > route.image.tick ||
                    extent.payload().empty() ||
                    extent.payload().size() > m_limits.maxReplayBytes)
                    return std::unexpected(Error::Invalid);
                if (extent.last_tick() != tick)
                {
                    ++result.blockedRooms;
                    break;
                }
                const auto recordBytes = std::size_t{16} +
                                         key.size() +
                                         found->second.size();
                if (headerBytes + recordBytes >
                    budget.maxWireBytes - 48)
                {
                    ++result.blockedRooms;
                    break;
                }
                if (groupBytes > budget.maxWireBytes - packBytes ||
                    recordBytes >
                        budget.maxWireBytes - packBytes - groupBytes)
                {
                    // An eligible room deferred only by this pack's
                    // remaining bytes must start the next selection.
                    if (group.records.empty())
                    {
                        result.after = previousAfter;
                        return result;
                    }
                    packFull = true;
                    break;
                }
                group.records.push_back({tick, key, found->second});
                group.lastTick = tick;
                groupBytes += recordBytes;
                sourceBytes += key.size() + found->second.size();
            }
            if (group.records.empty())
                continue;
            result.records += group.records.size();
            result.sourceBytes += sourceBytes;
            result.wireBytes = packBytes + groupBytes;
            result.priorHeads.emplace_back(
                prior ? std::optional(*prior) : std::nullopt
            );
            result.groups.push_back(std::move(group));
            if (packFull)
                return result;
        }
        return result;
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Error::Capacity);
    }
    catch (...)
    {
        return std::unexpected(Error::Invalid);
    }
}

std::expected<RoomMigration::AcceptCost, RoomMigration::Error>
RoomMigration::acceptCost(
    const RoomDirectory& seeded,
    const RoomAccept& command,
    std::int64_t now
) const
{
    return acceptCostImpl(seeded, command, now, nullptr);
}

std::expected<RoomMigration::PreparedTick, RoomMigration::Error>
RoomMigration::prepareTick(
    const RoomDirectory& seeded,
    const RoomAccept& command,
    std::int64_t now
) const
{
    if (command.operation.kind != RoomIngressKind::Tick)
        return std::unexpected(Error::Invalid);

    PreparedTick prepared;
    auto
        cost = acceptCostImpl(seeded, command, now, &prepared.m_room);
    if (!cost)
        return std::unexpected(cost.error());
    prepared.m_cost = std::move(*cost);
    prepared.m_source = seeded.weakRecord(command.room);
    prepared.m_durable = seeded.m_durable;
    prepared.m_now = now;
    return prepared;
}

std::expected<RoomMigration::AcceptCost, RoomMigration::Error>
RoomMigration::acceptCostImpl(
    const RoomDirectory& seeded,
    const RoomAccept& command,
    std::int64_t now,
    std::shared_ptr<RoomRouteRecord>* prepared
) const
{
    if (seeded.m_boot != m_boot || seeded.m_limits != m_limits ||
        !seeded.m_durable || now < 0 || !identity(command.room))
        return std::unexpected(Error::Invalid);
    try
    {
        const auto* original = seeded.find(command.room);
        if (!original)
            return std::unexpected(Error::NotFound);
        auto room = *original;
        const auto
            applied = applyAccept(room, command, m_limits, now);
        if (!applied)
            return std::unexpected(applied.error());
        AcceptCost result;
        result.roomKey = roomKey(command.room);
        result.changesRoom = room.nextSequence !=
                             original->nextSequence;
        if (!result.changesRoom)
            return result;
        std::vector<std::uint64_t> sequences;
        if (!validRoom(
                room,
                m_limits,
                sequences,
                ReceiptValidation::CheckedTransition
            ))
            return std::unexpected(Error::Invalid);
        // A new Accept advances nextSequence beyond this seed and
        // its durable predecessor. The room value will be replaced.
        // The final planner checks the exact size against its
        // encoding.
        const auto bytes = roomWireSize(room);
        if (bytes > wireLimit)
            return std::unexpected(Error::Capacity);
        result.roomValueBytes = bytes;
        const auto oldMeta = seeded.m_durable->values.find(
            std::string(metaKey)
        );
        const auto meta = metadata(m_boot);
        if (oldMeta == seeded.m_durable->values.end())
            result.metadataWrite.emplace(
                std::string(metaKey),
                meta.size()
            );
        else if (oldMeta->second != meta)
            return std::unexpected(Error::BootMismatch);
        if (prepared)
            *prepared = std::make_shared<RoomRouteRecord>(
                std::move(room)
            );
        return result;
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Error::Capacity);
    }
    catch (...)
    {
        return std::unexpected(Error::Invalid);
    }
}

std::expected<RoomMigration::Candidate, RoomMigration::Error>
RoomMigration::plan(
    const RoomDirectory& base,
    const std::vector<RoomDirectoryCommand>& commands,
    std::int64_t now
) const
{
    return planImpl(base, commands, now, nullptr);
}

std::expected<RoomMigration::Candidate, RoomMigration::Error>
RoomMigration::extendTicks(
    Candidate&& candidate,
    std::span<const RoomDirectoryCommand> suffix,
    std::int64_t now,
    std::span<PreparedTick> prepared
) const
try
{
    auto prefix = std::move(candidate);
    if (!prepared.empty() && prepared.size() != suffix.size())
        return std::unexpected(Error::Invalid);
    if (!prefix.m_planned || prefix.m_now != now ||
        !prefix.m_planned->m_durable ||
        prefix.m_expected != prefix.m_planned->m_durable->revision ||
        prefix.m_planned->m_boot != m_boot ||
        prefix.m_planned->m_limits != m_limits)
        return std::unexpected(Error::Invalid);
    if (prefix.m_commandCount > m_limits.maxCommands ||
        suffix.size() > m_limits.maxCommands - prefix.m_commandCount)
        return std::unexpected(Error::Capacity);
    for (const auto& command : suffix)
    {
        const auto* accepted = std::get_if<RoomAccept>(&command);
        if (!accepted ||
            accepted->operation.kind != RoomIngressKind::Tick)
            return std::unexpected(Error::Invalid);
    }
    if (suffix.empty())
        return std::move(prefix);
    return planImpl(
        *prefix.m_planned,
        suffix,
        now,
        &prefix,
        prepared
    );
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
catch (...)
{
    return std::unexpected(Error::Invalid);
}

std::expected<RoomMigration::Candidate, RoomMigration::Error>
RoomMigration::planImpl(
    const RoomDirectory& base,
    std::span<const RoomDirectoryCommand> commands,
    std::int64_t now,
    Candidate* prefix,
    std::span<PreparedTick> prepared
) const
{
    if (base.m_boot != m_boot || base.m_limits != m_limits ||
        !base.m_durable || now < 0)
        return std::unexpected(Error::Invalid);
    if (commands.size() > m_limits.maxCommands ||
        base.size() > m_limits.maxRooms)
        return std::unexpected(Error::Capacity);
    try
    {
        auto next = std::shared_ptr<RoomDirectory>(
            new RoomDirectory(base)
        );
        std::map<std::string, std::optional<std::string>> writes;
        if (prefix)
            for (auto& mutation : prefix->m_mutations)
                writes.emplace(
                    std::move(mutation.key),
                    std::move(mutation.value)
                );
        std::shared_ptr<RoomDirectory::Routes> detachedRoutes;
        // Only this disposable plan owns mutable records. Repeated
        // commands use the preceding command's validated state
        // without copying its entire inbox and receipt history again.
        // The base and other candidates keep their immutable records.
        std::map<
            RoomIdentity,
            std::pair<std::shared_ptr<RoomRouteRecord>, std::size_t>>
            mutableRooms;
        std::vector<std::uint64_t> receiptSequences;
        if (commands.size() > std::numeric_limits<std::size_t>::max(
                              ) - m_limits.maxInbox)
            return std::unexpected(Error::Capacity);
        OperationFingerprintCache fingerprints(
            m_limits.maxInbox + commands.size()
        );
        // Detach at most once, only after a real archive mutation
        // passes all gates.
        std::shared_ptr<RoomDirectory::ArchiveHeads> archiveChanges;
        const auto reject = [](Error error
                            ) -> std::expected<void, Error>
        { return std::unexpected(error); };
        for (const auto& command : commands)
        {
            const auto id = std::visit(
                [](const auto& c) { return c.room; },
                command
            );
            if (!identity(id))
                return std::unexpected(Error::Invalid);
            const auto found = next->m_rooms->find(id);
            const auto mutableRoom = mutableRooms.find(id);
            std::shared_ptr<RoomRouteRecord> room;
            auto*
                checked = prepared.empty()
                              ? nullptr
                              : &prepared[&command - commands.data()];
            if (checked && !checked->m_room)
                checked = nullptr;
            if (checked)
            {
                const auto& accept = std::get<RoomAccept>(command);
                const auto& record = *checked->m_room;
                if (found == next->m_rooms->end() ||
                    checked->m_source.lock() != found->second ||
                    checked->m_durable.lock() != base.m_durable ||
                    checked->m_now != now || record.identity != id ||
                    record.ownerEpoch != accept.epoch ||
                    record.inbox.empty() ||
                    record.inbox.back().operation != accept.operation)
                    return std::unexpected(Error::Invalid);
                room = std::move(checked->m_room);
            }
            else if (mutableRoom != mutableRooms.end())
                room = mutableRoom->second.first;
            else if (found != next->m_rooms->end())
                room = std::make_shared<RoomRouteRecord>(
                    *found->second
                );
            const auto outcome = std::visit(
                [&](const auto& c) -> std::expected<void, Error>
                {
                    using T = std::decay_t<decltype(c)>;
                    if constexpr (std::is_same_v<T, RoomCreate>)
                    {
                        if (!label(c.owner) ||
                            !validImage(c.image, m_limits) ||
                            c.image.cursor)
                            return reject(Error::Invalid);
                        if (room)
                            return room->lifecycle ==
                                               RoomRouteLifecycle::
                                                   Active &&
                                           room->owner == c.owner &&
                                           room->ownerEpoch == 1 &&
                                           room->image == c.image &&
                                           room->matchJoinTraces ==
                                               c.matchJoinTraces &&
                                           room->matchJoinTraceParents ==
                                               c.matchJoinTraceParents &&
                                           room->inbox.empty() &&
                                           !room->handoff
                                       ? std::expected<void, Error>{}
                                       : reject(Error::Conflict);
                        for (auto existing =
                                 next->m_rooms->lower_bound(
                                     RoomIdentity{id.room, 0}
                                 );
                             existing != next->m_rooms->end() &&
                             existing->first.room == id.room;
                             ++existing)
                            if (existing->second->lifecycle !=
                                RoomRouteLifecycle::Retired)
                                return reject(Error::Conflict);
                        if (next->size() >= m_limits.maxRooms)
                            return reject(Error::Capacity);
                        room = std::make_shared<RoomRouteRecord>();
                        room->identity = id;
                        room->owner = c.owner;
                        room->image = c.image;
                        room->matchJoinTraces = c.matchJoinTraces;
                        room->matchJoinTraceParents =
                            c.matchJoinTraceParents;
                        room->initialTick = c.image.tick;
                        room->admittedTick = c.image.logicalTick;
                        return {};
                    }
                    else if constexpr (std::is_same_v<
                                           T,
                                           RoomArchivePublish>)
                    {
                        if (!m_archiveStore || !c.receipt ||
                            !m_archiveStore->owns(*c.receipt))
                            return reject(Error::NotDurable);
                        if (!room)
                            return reject(Error::NotFound);
                        const auto& pack = c.receipt->pack();
                        if (c.group >= pack.groups.size())
                            return reject(Error::Invalid);
                        const auto& group = pack.groups[c.group];
                        if (group.room != id.room ||
                            group.incarnation != id.incarnation ||
                            group.records.empty() ||
                            !group.firstTick ||
                            group.lastTick < group.firstTick ||
                            group.lastTick - group.firstTick >=
                                4096 ||
                            group.records.size() !=
                                group.lastTick - group.firstTick + 1)
                            return reject(Error::Invalid);
                        if (c.priorHead &&
                            (!validArchiveHead(*c.priorHead) ||
                             c.priorHead->identity != id ||
                             c.priorHead->initialTick !=
                                 room->initialTick))
                            return reject(Error::Invalid);
                        const auto
                            previous = c.priorHead
                                           ? std::optional(
                                                 c.priorHead
                                                     ->reference
                                             )
                                           : std::nullopt;
                        const auto from = c.priorHead
                                              ? c.priorHead
                                                    ->archivedThrough
                                              : room->initialTick;
                        if (group.previous != previous)
                            return reject(Error::Conflict);
                        if (from == maximum ||
                            group.firstTick != from + 1)
                            return reject(Error::Invalid);
                        auto count = c.priorHead
                                         ? c.priorHead->recordCount
                                         : 0;
                        auto bytes = c.priorHead
                                         ? c.priorHead->sourceBytes
                                         : 0;
                        if (group.records.size() > maximum - count)
                            return reject(Error::Exhausted);
                        count += group.records.size();
                        for (const auto& record : group.records)
                        {
                            const auto size = record.key.size() +
                                              record.value.size();
                            if (size > maximum - bytes)
                                return reject(Error::Exhausted);
                            bytes += size;
                        }
                        RoomArchiveHead head{
                            id,
                            {pack.digest, c.group},
                            room->initialTick,
                            group.lastTick,
                            count,
                            bytes};
                        if (!validArchiveHead(head))
                            return reject(Error::Invalid);
                        const auto* current = next->archive(id);
                        if (archiveChanges)
                        {
                            const auto found = archiveChanges->find(id
                            );
                            current = found == archiveChanges->end()
                                          ? nullptr
                                          : &found->second;
                        }
                        // An exact repeated publication no longer has
                        // inline source keys.
                        if (current && *current == head)
                            return {};
                        if (current ? (!c.priorHead ||
                                       *current != *c.priorHead)
                                    : c.priorHead.has_value())
                            return reject(Error::Conflict);
                        const auto* canonicalRoom = base.find(id);
                        if (!canonicalRoom ||
                            group.lastTick >=
                                canonicalRoom->image.tick ||
                            group.lastTick >= room->image.tick)
                            return reject(Error::NotDurable);
                        for (std::size_t index = 0;
                             index < group.records.size();
                             ++index)
                        {
                            const auto& record = group.records[index];
                            wire::DirectoryReplay extent;
                            if (record.tick !=
                                    group.firstTick + index ||
                                record.key !=
                                    replayKey(id, record.tick) ||
                                !parse(record.value, extent) ||
                                extent.version() != 2 ||
                                extent.room_id() != id.room ||
                                extent.incarnation() !=
                                    id.incarnation ||
                                extent.first_tick() != record.tick ||
                                extent.last_tick() != record.tick ||
                                extent.payload().empty() ||
                                extent.payload().size() >
                                    m_limits.maxReplayBytes)
                                return reject(Error::Invalid);
                            // A durable file alone cannot promote a
                            // staged proposal into its first
                            // canonical record. The source must
                            // already be ACKed.
                            const auto canonical = base.m_durable
                                                       ->values.find(
                                                           record.key
                                                       );
                            if (canonical ==
                                base.m_durable->values.end())
                                return reject(Error::NotDurable);
                            if (canonical->second != record.value)
                                return reject(Error::Conflict);
                            // Earlier commands may have removed or
                            // replaced a canonical key. Read their
                            // current overlay before planning
                            // deletion.
                            const auto changed = writes.find(
                                record.key
                            );
                            if (changed != writes.end() &&
                                (!changed->second ||
                                 *changed->second != record.value))
                                return reject(Error::Conflict);
                        }
                        // All source checks precede this command's
                        // first mutation.
                        if (!archiveChanges)
                            archiveChanges =
                                next->m_archives
                                    ? std::make_shared<
                                          RoomDirectory::
                                              ArchiveHeads>(
                                          *next->m_archives
                                      )
                                    : std::make_shared<
                                          RoomDirectory::
                                              ArchiveHeads>();
                        archiveChanges->insert_or_assign(id, head);
                        writes.insert_or_assign(
                            archiveKey(id),
                            encodeArchiveHead(head)
                        );
                        for (const auto& record : group.records)
                            writes.insert_or_assign(
                                record.key,
                                std::nullopt
                            );
                        return {};
                    }
                    else
                    {
                        if (!room)
                            return reject(Error::NotFound);
                        if constexpr (std::is_same_v<T, RoomAccept>)
                        {
                            if (checked)
                                return {};
                            return applyAccept(
                                *room,
                                c,
                                m_limits,
                                now
                            );
                        }
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomApply>)
                        {
                            if (c.epoch != room->ownerEpoch ||
                                c.owner != room->owner)
                                return reject(Error::StaleEpoch);
                            if (room->lifecycle ==
                                RoomRouteLifecycle::Retired)
                                return reject(Error::Phase);
                            if (!validImage(c.image, m_limits))
                                return reject(Error::Invalid);
                            if (c.image == room->image)
                            {
                                // A lost ACK may repeat the current
                                // proposal, but cannot change
                                // results.
                                for (const auto& reply : c.replies)
                                {
                                    const auto r = std::find_if(
                                        room->receipts.begin(),
                                        room->receipts.end(),
                                        [&](const auto& pair) {
                                            return pair.second
                                                       .sequence ==
                                                   reply.sequence;
                                        }
                                    );
                                    if (r == room->receipts.end() ||
                                        !r->second.applied ||
                                        r->second.response !=
                                            reply.response)
                                        return reject(Error::Conflict
                                        );
                                }
                                if (c.replay)
                                {
                                    const auto key = replayKey(
                                        id,
                                        c.replay->firstTick
                                    );
                                    const auto prior = writes.find(key
                                    );
                                    const auto
                                        durable = base.m_durable
                                                      ->values.find(
                                                          key
                                                      );
                                    const auto bytes = encodeReplay(
                                        id,
                                        *c.replay
                                    );
                                    if (prior != writes.end())
                                    {
                                        if (!prior->second ||
                                            *prior->second != bytes)
                                            return reject(
                                                Error::Conflict
                                            );
                                    }
                                    else if (
                                        durable ==
                                            base.m_durable->values
                                                .end() ||
                                        durable->second != bytes
                                    )
                                        return reject(Error::Conflict
                                        );
                                }
                                return {};
                            }
                            if (room->handoff &&
                                (room->handoff->phase ==
                                     RoomMigrationPhase::Frozen ||
                                 room->handoff->phase ==
                                     RoomMigrationPhase::Transferred))
                                return reject(Error::Phase);
                            if (c.image.cursor <=
                                    room->image.cursor ||
                                c.image.cursor >= room->nextSequence)
                                return reject(Error::Conflict);
                            if (room->handoff &&
                                room->handoff->phase ==
                                    RoomMigrationPhase::Freezing &&
                                c.image.cursor >
                                    room->handoff->cutoff)
                                return reject(Error::Phase);
                            const auto count = c.image.cursor -
                                               room->image.cursor;
                            if (count > room->inbox.size() ||
                                c.replies.size() != count)
                                return reject(Error::Invalid);
                            auto logical = room->image.logicalTick;
                            for (std::size_t i = 0; i < count; ++i)
                            {
                                const auto& input = room->inbox[i];
                                const auto& reply = c.replies[i];
                                if (reply.sequence !=
                                        input.sequence ||
                                    reply.response.size() >
                                        m_limits.maxOperationBytes)
                                    return reject(Error::Invalid);
                                if (input.operation.kind ==
                                    RoomIngressKind::Tick)
                                    ++logical;
                                auto& receipt = room->receipts.at(
                                    input.operation.id
                                );
                                receipt.applied = true;
                                receipt.response = reply.response;
                            }
                            if (c.image.logicalTick != logical ||
                                c.image.tick < room->image.tick ||
                                c.image.tick - room->image.tick >
                                    logical - room->image.logicalTick)
                                return reject(Error::Invalid);
                            if (c.image.tick != room->image.tick)
                            {
                                if (!c.replay ||
                                    c.replay->bytes.empty() ||
                                    c.replay->bytes.size() >
                                        m_limits.maxReplayBytes ||
                                    c.replay->firstTick !=
                                        room->image.tick + 1 ||
                                    c.replay->lastTick !=
                                        c.image.tick)
                                    return reject(Error::Invalid);
                                const auto key = replayKey(
                                    id,
                                    c.replay->firstTick
                                );
                                if (writes.contains(key) ||
                                    base.m_durable->values.contains(
                                        key
                                    ))
                                    return reject(Error::Conflict);
                                writes.emplace(
                                    key,
                                    encodeReplay(id, *c.replay)
                                );
                            }
                            else if (c.replay)
                                return reject(Error::Invalid);
                            room->inbox.erase(
                                room->inbox.begin(),
                                room->inbox.begin() +
                                    static_cast<std::ptrdiff_t>(count)
                            );
                            room->image = c.image;
                            return {};
                        }
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomPrepare>)
                        {
                            if (room->lifecycle !=
                                RoomRouteLifecycle::Active)
                                return reject(Error::Phase);
                            if (!c.migration || !label(c.target))
                                return reject(Error::Invalid);
                            if (c.migration ==
                                    room->migrationWatermark &&
                                room->handoff)
                            {
                                const auto& h = *room->handoff;
                                return c.target == h.target &&
                                               c.epoch ==
                                                   h.sourceEpoch &&
                                               c.deadline ==
                                                   h.deadline
                                           ? std::expected<
                                                 void,
                                                 Error>{}
                                           : reject(Error::Conflict);
                            }
                            if (c.epoch != room->ownerEpoch)
                                return reject(Error::StaleEpoch);
                            if (c.target == room->owner)
                                return reject(Error::Invalid);
                            if (c.migration <=
                                    room->migrationWatermark ||
                                (room->handoff &&
                                 !terminal(room->handoff->phase)))
                                return reject(Error::Conflict);
                            if (room->ownerEpoch > maximum - 2)
                                return reject(Error::Exhausted);
                            if (c.deadline <= now ||
                                c.deadline - now > 10'000'000'000LL)
                                return reject(Error::Invalid);
                            room->migrationWatermark = c.migration;
                            room->handoff = RoomHandoff{
                                c.migration,
                                room->owner,
                                c.target,
                                room->ownerEpoch,
                                room->ownerEpoch + 1,
                                room->ownerEpoch + 2,
                                0,
                                c.deadline,
                                RoomMigrationPhase::Preparing,
                                {}};
                            return {};
                        }
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomRetire>)
                        {
                            if (c.owner != room->owner ||
                                c.epoch != room->ownerEpoch)
                                return reject(Error::StaleEpoch);
                            if (c.cursor != room->image.cursor ||
                                c.fingerprint != roomImageFingerprint(
                                                     id,
                                                     room->image
                                                 ))
                                return reject(Error::Conflict);
                            if (room->handoff &&
                                !terminal(room->handoff->phase))
                                return reject(Error::Phase);
                            room->lifecycle =
                                room->inbox.empty()
                                    ? RoomRouteLifecycle::Retired
                                    : RoomRouteLifecycle::Closing;
                            return {};
                        }
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomPruneReceipts>)
                        {
                            auto& receipts = room->receipts;
                            const auto remaining = std::remove_if(
                                receipts.begin(),
                                receipts.end(),
                                [&](const auto& row) {
                                    return row.second.applied &&
                                           row.second.expiresAt <= now;
                                }
                            );
                            receipts.erase(remaining, receipts.end());
                            if (room->lifecycle ==
                                    RoomRouteLifecycle::Retired &&
                                receipts.empty())
                            {
                                // A retired route cannot acquire any
                                // more receipts.
                                decltype(room->receipts){}.swap(
                                    receipts
                                );
                            }
                            return {};
                        }
                        else
                        {
                            // Closing and retired records can only
                            // retain a terminal handoff, whose exact
                            // retries stay no-ops.
                            if (!room->handoff ||
                                c.migration != room->handoff->id)
                                return reject(Error::Conflict);
                            auto& h = *room->handoff;
                            if constexpr (std::is_same_v<
                                              T,
                                              RoomFreeze>)
                            {
                                if (terminal(h.phase))
                                    return {};
                                if (h.phase ==
                                        RoomMigrationPhase::Frozen ||
                                    h.phase == RoomMigrationPhase::
                                                   Transferred)
                                    return {};
                                if (h.phase == RoomMigrationPhase::
                                                   Freezing &&
                                    !c.recoverCommittedImage)
                                    return {};
                                h.cutoff = c.recoverCommittedImage
                                               ? room->image.cursor
                                               : room->nextSequence -
                                                     1;
                                h.phase = c.recoverCommittedImage
                                              ? RoomMigrationPhase::
                                                    Frozen
                                              : RoomMigrationPhase::
                                                    Freezing;
                                if (c.recoverCommittedImage)
                                    h.frozenFingerprint =
                                        roomImageFingerprint(
                                            id,
                                            room->image
                                        );
                                return {};
                            }
                            else if constexpr (std::is_same_v<
                                                   T,
                                                   RoomFrozen>)
                            {
                                if (h.phase ==
                                        RoomMigrationPhase::Frozen ||
                                    h.phase == RoomMigrationPhase::
                                                   Transferred ||
                                    h.phase ==
                                        RoomMigrationPhase::Committed)
                                    return c.fingerprint ==
                                                   h.frozenFingerprint
                                               ? std::expected<
                                                     void,
                                                     Error>{}
                                               : reject(
                                                     Error::Conflict
                                                 );
                                if (c.fingerprint !=
                                    roomImageFingerprint(
                                        id,
                                        room->image
                                    ))
                                    return reject(Error::Conflict);
                                if (h.phase != RoomMigrationPhase::
                                                   Freezing ||
                                    room->image.cursor != h.cutoff)
                                    return reject(Error::Phase);
                                h.frozenFingerprint = c.fingerprint;
                                h.phase = RoomMigrationPhase::Frozen;
                                return {};
                            }
                            else if constexpr (std::is_same_v<
                                                   T,
                                                   RoomTransferred>)
                            {
                                if (c.target != h.target ||
                                    c.epoch != h.targetEpoch ||
                                    c.fingerprint !=
                                        h.frozenFingerprint)
                                    return reject(Error::Conflict);
                                if (h.phase == RoomMigrationPhase::
                                                   Transferred ||
                                    h.phase ==
                                        RoomMigrationPhase::Committed)
                                    return {};
                                if (h.phase !=
                                    RoomMigrationPhase::Frozen)
                                    return reject(Error::Phase);
                                h.phase = RoomMigrationPhase::
                                    Transferred;
                                return {};
                            }
                            else if constexpr (std::is_same_v<
                                                   T,
                                                   RoomCommit>)
                            {
                                if (h.phase ==
                                    RoomMigrationPhase::Committed)
                                    return {};
                                if (h.phase !=
                                    RoomMigrationPhase::Transferred)
                                    return reject(Error::Phase);
                                room->owner = h.target;
                                room->ownerEpoch = h.targetEpoch;
                                h.phase = RoomMigrationPhase::
                                    Committed;
                                return {};
                            }
                            else if constexpr (std::is_same_v<
                                                   T,
                                                   RoomAbort>)
                            {
                                if (h.phase ==
                                    RoomMigrationPhase::Aborted)
                                    return {};
                                if (h.phase ==
                                    RoomMigrationPhase::Committed)
                                    return reject(Error::Phase);
                                // A staged target owns sourceEpoch+1;
                                // rollback must fence it too.
                                room->owner = h.source;
                                room->ownerEpoch = h.abortEpoch;
                                h.phase = RoomMigrationPhase::Aborted;
                                return {};
                            }
                        }
                    }
                    return reject(Error::Invalid);
                },
                command
            );
            if (!outcome)
                return std::unexpected(outcome.error());
            // The immutable predecessor was fully validated. Accept
            // adds one fresh sequence, Apply changes only the verified
            // inbox prefix and Prune removes only applied receipts.
            const auto validation =
                std::holds_alternative<RoomAccept>(command) ||
                        std::holds_alternative<RoomApply>(command) ||
                        std::holds_alternative<RoomPruneReceipts>(
                            command
                        )
                    ? ReceiptValidation::CheckedTransition
                    : ReceiptValidation::Full;
            if (!room || (!checked && !validRoom(
                                          *room,
                                          m_limits,
                                          receiptSequences,
                                          validation,
                                          &fingerprints
                                      )))
                return std::unexpected(Error::Invalid);
            const auto wireBytes = checked ? *checked->m_cost
                                                  .roomValueBytes
                                           : roomWireSize(*room);
            if (wireBytes > wireLimit)
                return std::unexpected(Error::Capacity);
            mutableRooms.insert_or_assign(
                id,
                std::pair{room, wireBytes}
            );
            if (!detachedRoutes)
            {
                detachedRoutes = std::make_shared<
                    RoomDirectory::Routes>(*base.m_rooms);
                next->m_rooms = detachedRoutes;
            }
            detachedRoutes->insert_or_assign(id, std::move(room));
        }
        // No command reads room-key wire from writes; replay overlays
        // remain immediate. Every intermediate room already passed
        // its exact size gate, including states later pruned back
        // down.
        for (const auto& [id, record] : mutableRooms)
        {
            const auto& [room, measuredWireBytes] = record;
            auto bytes = encodeRoom(*room, measuredWireBytes);
            if (!bytes)
                return std::unexpected(Error::Invalid);
            const auto old = base.m_durable->values.find(roomKey(id));
            if (old == base.m_durable->values.end() ||
                old->second != *bytes)
                writes[roomKey(id)] = std::move(*bytes);
            else
                writes.erase(roomKey(id));
        }
        if (archiveChanges)
            next->m_archives = std::move(archiveChanges);
        Candidate candidate;
        candidate.m_expected = prefix ? prefix->m_expected
                                      : base.revision();
        candidate.m_commandCount = commands.size() +
                                   (prefix ? prefix->m_commandCount
                                           : 0);
        candidate.m_now = now;
        if (!writes.empty())
        {
            if (candidate.m_expected == maximum)
                return std::unexpected(Error::Exhausted);
            next->m_revision = candidate.m_expected + 1;
            const auto oldMeta = base.m_durable->values.find(
                std::string(metaKey)
            );
            const auto bytes = metadata(m_boot);
            if (oldMeta == base.m_durable->values.end())
                writes[std::string(metaKey)] = bytes;
            else if (oldMeta->second != bytes)
                return std::unexpected(Error::BootMismatch);
        }
        // Only final control facts invalidate scheduler cache
        // disposal. Tick images, inboxes, receipts and unrelated
        // authority CASes do not.
        for (const auto& command : commands)
        {
            const auto id = std::visit(
                [](const auto& value) { return value.room; },
                command
            );
            const auto* before = base.find(id);
            const auto* after = next->find(id);
            if (!before || !after ||
                before->identity != after->identity ||
                before->owner != after->owner ||
                before->ownerEpoch != after->ownerEpoch ||
                before->lifecycle != after->lifecycle ||
                before->handoff != after->handoff ||
                before->migrationWatermark !=
                    after->migrationWatermark)
            {
                next->m_controlRevision = next->m_revision;
                break;
            }
        }
        auto replayRecords = base.m_replayRecords;
        if (replayRecords > itemLimit)
            return std::unexpected(Error::Capacity);
        // A closed Tick suffix cannot add or remove replay records.
        // Its prefix already accounted for every replay/archive
        // write.
        for (const auto& [key, value] : writes)
            if (!prefix && key.starts_with(replayPrefix))
            {
                const bool existed = base.m_durable->values.contains(
                    key
                );
                if (value && !existed)
                {
                    if (replayRecords == itemLimit)
                        return std::unexpected(Error::Capacity);
                    ++replayRecords;
                }
                else if (!value && existed)
                {
                    if (!replayRecords)
                        return std::unexpected(Error::Invalid);
                    --replayRecords;
                }
            }
        next->m_replayRecords = replayRecords;
        std::size_t total = 0;
        for (auto& [key, value] : writes)
        {
            const auto size = key.size() +
                              (value ? value->size() : 0) + 32;
            if (size > wireLimit || total > wireLimit - size)
                return std::unexpected(Error::Capacity);
            total += size;
            candidate.m_mutations.push_back(
                {std::move(key), std::move(value)}
            );
        }
        candidate.m_planned = std::move(next);
        return candidate;
    }
    catch (const std::bad_alloc&)
    {
        return std::unexpected(Error::Capacity);
    }
    catch (...)
    {
        return std::unexpected(Error::Invalid);
    }
}

std::expected<
    std::shared_ptr<const RoomDirectory>,
    RoomMigration::Error>
RoomMigration::publish(
    Candidate&& candidate,
    const AtomicJournal& store,
    std::uint64_t acknowledged
) const noexcept
{
    if (store.stats().poisoned)
        return std::unexpected(Error::NotDurable);
    if (!candidate.m_planned ||
        candidate.m_planned->m_boot != m_boot ||
        candidate.m_planned->m_limits != m_limits)
        return std::unexpected(Error::Invalid);
    const auto durable = store.snapshot();
    const auto expected = candidate.m_expected;
    const bool same = acknowledged == expected;
    const bool next = expected != maximum &&
                      acknowledged == expected + 1;
    if (durable->revision != acknowledged ||
        (candidate.m_mutations.empty() ? !(same || next) : !next))
        return std::unexpected(Error::NotDurable);
    // Journal proves this exact durable transition, including the
    // unchanged owned namespace. Verification scales with the
    // admitted batch, not history.
    if (!candidate.m_planned->m_durable ||
        !durable->verifiesNamespaceTransition(
            *candidate.m_planned->m_durable,
            prefix,
            candidate.m_mutations
        ))
        return std::unexpected(Error::NotDurable);
    // The directory, map nodes and immutable records were allocated
    // before WAL admission. After ACK this is only a noexcept
    // shared-pointer handoff.
    auto published = std::move(candidate.m_planned);
    published->m_revision = acknowledged;
    published->m_durable = durable;
    return std::shared_ptr<const RoomDirectory>(std::move(published));
}
} // namespace service::lobby