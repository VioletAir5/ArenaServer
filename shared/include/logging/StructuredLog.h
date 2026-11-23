/** @file
 * @brief Typed, bounded diagnostic records; never business retries.
 */
#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <string_view>

namespace arena::logging
{
inline constexpr std::size_t maxRecordBytes = 4096;
inline constexpr std::size_t rpcStatusCount = 13;
enum class Service
{
    Gateway,
    Lobby,
    Room,
    Storage,
    Auth,
    Match
};
enum class Kind
{
    RpcRequest,
    RpcResult,
    Lifecycle,
    Diagnostic,
    ErrorSummary,
    PublicResult,
    ChatAudit
};
enum class Operation
{
    Rpc,
    Connection,
    Process,
    Persistence
};
enum class Severity
{
    Info,
    Warning,
    Error,
    Critical
};
enum class Retryability
{
    Never,
    ExplicitOnly
};
enum class EncodeError
{
    InvalidEvent,
    InvalidUtf8,
    TooLarge,
    CryptoFailure
};

struct ErrorDescriptor
{
    /// Stable public RPC status label.
    std::string_view name;
    /// Diagnostic level; never changes a business result.
    Severity severity;
    /// ExplicitOnly still requires the original peer's retryable
    /// hint.
    Retryability retryability;
    /// The first valid event has a dedicated retained slot.
    bool preserveFirst;
};
/** @brief Describes only the existing thirteen RPC status values.
 * @param[in] status Existing wire status, not an exception string.
 */
std::optional<ErrorDescriptor> describeRpcStatus(std::uint32_t status
) noexcept;

class TraceId
{
public:
    /** @brief Returns bounded public correlation bytes. */
    std::string_view view() const noexcept;
    /** @brief Returns the root request identity. */
    std::uint64_t requestId() const noexcept;
    bool operator==(const TraceId&) const = default;

private:
    friend std::expected<TraceId, EncodeError> makeTraceId(
        std::uint64_t, std::uint64_t, std::uint64_t
    ) noexcept;
    /// Public nonce/counter spelling, never an arbitrary input
    /// string.
    std::array<char, 56> m_text{};
    /// Zero denotes an uninitialized identity.
    std::uint64_t m_request{0};
};
/** @brief Creates a trace from a process nonce and root request
 * counter.
 * @param[in] nonceHigh Nonsecret process-origin nonce high word.
 * @param[in] nonceLow Nonsecret process-origin nonce low word.
 * @param[in] request Nonzero root request counter.
 */
std::expected<TraceId, EncodeError> makeTraceId(
    std::uint64_t nonceHigh,
    std::uint64_t nonceLow,
    std::uint64_t request
) noexcept;

/** @brief Reads only the exact canonical public trace spelling.
 * @param[in] value Bounded correlation bytes, never logged verbatim.
 */
std::expected<TraceId, EncodeError> readTraceId(std::string_view value
) noexcept;

/** @brief Owns one nonce and an independent, nonwrapping root
 * counter. A child fork must exec before using this source; copied
 * fork state is not a new nonce. The supervised service launcher uses
 * exec.
 */
class TraceSource
{
public:
    /** @brief Generates a nonzero process nonce; crypto failure
     * throws. */
    TraceSource();
    /** @brief Owns an explicitly supplied nonsecret nonce.
     * @param[in] high Nonsecret nonce high word.
     * @param[in] low Nonsecret nonce low word.
     */
    TraceSource(std::uint64_t high, std::uint64_t low);
    /** @brief Allocates one root, or refuses counter exhaustion. */
    std::expected<TraceId, EncodeError> next() noexcept;
    /** @brief Reuses canonical correlation or counts a local break.
     * Legacy transport bytes are never modified or emitted.
     * @param[in] correlation Incoming public correlation bytes.
     * @param[in] parentExpected Empty input is a break when a parent
     * is expected.
     */
    std::expected<TraceId, EncodeError> select(
        std::string_view correlation, bool parentExpected = true
    ) noexcept;
    /** @brief Counts local trace breaks, saturating at UINT64_MAX. */
    std::uint64_t discontinuities() const noexcept;
    /** @brief Counts refused roots after exhaustion, saturating. */
    std::uint64_t exhaustions() const noexcept;

private:
    /// Immutable, nonsecret root namespace.
    std::uint64_t m_high{0}, m_low{0};
    /// Shared across callers; UINT64_MAX permanently closes
    /// admission.
    std::atomic<std::uint64_t> m_next{0};
    /// Explicit legacy/invalid-context observability, never a trace
    /// join.
    std::atomic<std::uint64_t> m_discontinuities{0};
    /// Exhaustion never reuses a root, including failed selections.
    std::atomic<std::uint64_t> m_exhaustions{0};
};
/** @brief Returns the process-owned source; initialize before
 * admission. First construction may throw a fixed crypto failure.
 * Enabled RPC owners initialize it during construction, never in
 * completion loops.
 */
TraceSource& processTraceSource();

class PlayerHash
{
public:
    /** @brief Returns the keyed, lowercase SHA-256 pseudonym. */
    std::string_view view() const noexcept;

private:
    friend class PlayerHasher;
    /// Only PlayerHasher can create a nonempty pseudonym.
    std::array<char, 64> m_hex{};
    /// Distinguishes a computed digest from default storage.
    bool m_valid{false};
};
class PlayerHasher
{
public:
    /** @brief Owns an explicitly injected key; no default secret
     * exists.
     * @param[in] key Independent logging key, 32 through 64 bytes.
     */
    explicit PlayerHasher(std::span<const unsigned char> key);
    /** @brief Erases only the owned key buffer. */
    ~PlayerHasher() noexcept;
    PlayerHasher(const PlayerHasher&) = delete;
    PlayerHasher& operator=(const PlayerHasher&) = delete;
    /** @brief Hashes a player ID using a versioned binary preimage.
     * @param[in] player Nonzero stable ID; never emitted as raw text.
     */
    std::expected<PlayerHash, EncodeError> hash(std::uint64_t player
    ) const noexcept;

private:
    /// Fixed owning secret storage, erased at destruction.
    std::array<unsigned char, 64> m_key{};
    /// Validated injected key length.
    std::size_t m_keySize{0};
};

struct PublicResponse
{
    /// Logical ID echoed to the client after protocol decoding.
    std::uint64_t requestId{0};
    /// Registered protocol message ID, or zero for an unknown route.
    std::uint32_t messageId{0};
    /// Exact public protocol response code.
    std::uint32_t errorCode{0};
};

struct ChatAuditDetails
{
    /// Process-local chat event sequence, paired with the unique
    /// trace.
    std::uint64_t eventId{0};
    /// A channel ID for channel sends and a pseudonym for direct
    /// sends.
    std::uint64_t room{0};
    std::optional<PlayerHash> recipient{};
    bool direct{false};
    /// Exact public chat outcome code.
    std::uint8_t outcome{0};
};

struct TypedEvent
{
    /// Fixed diagnostic family, with no free-form payload.
    Kind kind{Kind::RpcResult};
    /// Infrastructure operation family, not arbitrary method text.
    Operation operation{Operation::Rpc};
    /// Nonzero original request, distinct from optional hop request.
    std::uint64_t requestId{0}, rpcRequestId{0};
    /// Generated public identity; must match requestId.
    TraceId trace;
    /// Optional pseudonym, never a raw player ID or credential.
    std::optional<PlayerHash> playerHash;
    /// Existing RPC status and its original explicit hint.
    std::uint32_t status{0};
    bool retryableHint{false};
    /// Supplied observation timestamps; no domain clock is consulted.
    std::uint64_t timestampUnixMs{0}, durationNs{0};
    /// Present only on Gateway public results.
    std::optional<PublicResponse> publicResponse{};
    /// Present only on Lobby chat send attempts.
    std::optional<ChatAuditDetails> chatAudit{};
};
struct CodeCounters
{
    /// Every recognized-status attempt, including invalid events.
    std::uint64_t seen{0};
    /// Fully written logical events.
    std::uint64_t emitted{0};
    /// Valid repetitions removed by deterministic sampling.
    std::uint64_t suppressed{0};
    /// Invalid, recursive, closed or queue-full attempts.
    std::uint64_t dropped{0};
    /// Retained queued events, including partial sink writes.
    std::uint64_t pending{0};
};
struct Stats : CodeCounters
{
    /// Complete newline-delimited records accepted by the sink.
    std::uint64_t recordsWritten{0};
    /// Subsets of dropped; never added again to conservation.
    std::uint64_t invalid{0}, recursive{0};
    /// Failed/throwing/invalid sink results; pending records remain.
    std::uint64_t sinkFailures{0};
    /// Retained first-critical events still not fully written.
    std::size_t pendingCritical{0};
    /// Overflow invalidates exact counter accounting.
    bool counterOverflow{false};
    bool healthy{true}, accepting{true};
    /// Fixed-cardinality aggregation, never keyed by user values.
    std::array<CodeCounters, rpcStatusCount> codes{};
};
struct Record
{
    /// Includes at most one final newline, never heap allocated.
    std::array<char, maxRecordBytes> bytes{};
    std::size_t size{0};
    /** @brief Borrows encoded bytes until this Record changes. */
    std::string_view view() const noexcept;
};
/** @brief Encodes one typed whitelist; not a generic redactor.
 * @param[in] service Fixed emitting service.
 * @param[in] event Typed context and public result.
 * @param[in] summary Required only for ErrorSummary; copied as
 * counters.
 */
std::expected<Record, EncodeError> encode(
    Service service,
    const TypedEvent& event,
    const Stats* summary = nullptr
) noexcept;
/** @brief Encodes one bounded UTF-8 JSON string, without redaction.
 * This primitive is not a field accepted by StructuredLog.
 * @param[in] value At most 96 valid UTF-8 bytes.
 */
std::expected<Record, EncodeError> jsonString(std::string_view value
) noexcept;

enum class EmitResult
{
    Queued,
    Suppressed,
    Dropped,
    Invalid,
    Recursive,
    Closed
};
enum class WriteState
{
    Progress,
    WouldBlock,
    Failed
};
struct WriteResult
{
    /// Exact consumed prefix; zero unless state is Progress.
    std::size_t consumed{0};
    WriteState state{WriteState::WouldBlock};
};
struct DrainResult
{
    /// Complete records during this bounded drain call.
    std::size_t records{0};
    bool stalled{false}, failed{false};
};
class StructuredLog
{
public:
    struct Config
    {
        /// One fixed service per logger instance.
        Service service{Service::Gateway};
        /// Ordinary record slots, in [1,1024].
        std::size_t queueCapacity{64};
        /// First and every Nth valid non-OK status, in [1,1000000].
        std::uint64_t sampleEvery{64};
    };
    /// A synchronous nonblocking consumer; it must report exact
    /// bytes. It must not retain the view or expose exceptions/secret
    /// text. WouldBlock/Failed/throw must consume zero bytes. Unknown
    /// write progress requires closing that stream, not retrying a
    /// prefix. FD adapters must handle SIGPIPE and translate EAGAIN
    /// to WouldBlock.
    /// Caller keeps logger/sink alive through active calls;
    /// destruction is not concurrent with callbacks.
    using Write = std::function<WriteResult(std::string_view)>;

    /** @brief Allocates every queue and critical slot before
     * admission.
     * @param[in] config Validated finite queue/sampling policy.
     * @param[in] write Caller-owned transport; no thread or FD is
     * owned.
     */
    StructuredLog(Config config, Write write);
    /** @brief Releases buffers without I/O or a durability promise.
     */
    ~StructuredLog() noexcept;
    StructuredLog(const StructuredLog&) = delete;
    StructuredLog& operator=(const StructuredLog&) = delete;
    /** @brief Attempts one event without throwing or recursive
     * logging.
     * @param[in] event All borrowed data is encoded before return.
     */
    EmitResult emit(const TypedEvent& event) noexcept;
    /** @brief Writes at most min(maxWrites,4096) sink chunks.
     * First-critical slots cannot be overwritten. Failed/partial
     * writes remain pending; no durability after destruction/process
     * death is promised. The caller must observe close-time
     * pending/failure.
     * @param[in] maxWrites Finite progress budget; zero does no work.
     */
    DrainResult drain(std::size_t maxWrites = 64) noexcept;
    /** @brief Stops admission; drain remains explicit and
     * nonblocking. */
    void close() noexcept;
    /** @brief Copies consistent counters under the logger mutex.
     * seen = emitted + suppressed + dropped + pending unless
     * overflow.
     */
    Stats stats() const noexcept;

private:
    struct State;
    /// Fixed allocation and synchronization live behind one deep
    /// module.
    std::unique_ptr<State> m_state;
};
} // namespace arena::logging
