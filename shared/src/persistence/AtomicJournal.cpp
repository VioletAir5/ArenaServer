/** @file
 * @brief Writes checksummed authority batches on one disk owner and
 * recovers CAS state.
 */
#include "persistence/AtomicJournal.h"

#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <limits>
#include <mutex>
#include <set>
#include <span>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <type_traits>
#include <utility>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/strand.hpp>
#include <boost/crc.hpp>

#ifdef ARENA_ENABLE_JOURNAL_LZ4
#include <lz4.h>
#endif

#include "os/FileDescriptor.h"

namespace arena::persistence
{
using service::FileDescriptor;
namespace
{
using TimingClock = std::chrono::steady_clock;

constexpr std::size_t fileHeaderBytes = 16;
constexpr std::size_t frameHeaderBytes = 24;
constexpr std::size_t checkpointHeaderBytes = 28;
constexpr std::string_view checkpointMagic = "ARLOBBY2";
constexpr std::string_view fileMagic = "ARLOBBY1";
constexpr std::string_view frameMagic = "KVTX";
constexpr std::string_view spliceFrameMagic = "KVSP";
constexpr std::string_view dualSpliceFrameMagic = "KVDS";
constexpr std::string_view multiSpliceFrameMagic = "KVMS";
constexpr std::string_view compressedFrameMagic = "KVLC";
#ifdef ARENA_ENABLE_JOURNAL_LZ4
constexpr std::size_t compressionHeaderBytes = 8;
constexpr std::size_t minimumCompressionBytes = 16 * 1024;
constexpr std::size_t minimumCompressionSavings = 256;
#endif
constexpr std::size_t spliceHeaderBytes = 12;
constexpr std::size_t minimumSpliceSavings = 256;

/** @brief Uses explicit big-endian integers, independent of host ABI.
 */
void put32(std::string& data, std::uint32_t value)
{
    for (int shift = 24; shift >= 0; shift -= 8)
        data.push_back(static_cast<char>((value >> shift) & 255));
}

void put64(std::string& data, std::uint64_t value)
{
    put32(data, static_cast<std::uint32_t>(value >> 32));
    put32(data, static_cast<std::uint32_t>(value));
}

std::uint32_t get32(std::string_view data)
{
    std::uint32_t result = 0;
    for (const unsigned char value : data.substr(0, 4))
        result = (result << 8) | value;
    return result;
}

std::uint64_t get64(std::string_view data)
{
    return (std::uint64_t(get32(data)) << 32) | get32(data.substr(4));
}

std::uint32_t checksum(std::string_view data)
{
    boost::crc_32_type crc;
    crc.process_bytes(data.data(), data.size());
    return crc.checksum();
}

/** @brief Retries interrupted syscalls without treating a partial
 * write as rollback. */
bool writeAll(
    int descriptor, std::string_view data, std::size_t offset
)
{
    while (!data.empty())
    {
        const auto count = ::pwrite(
            descriptor,
            data.data(),
            data.size(),
            static_cast<off_t>(offset)
        );
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return false;
        offset += static_cast<std::size_t>(count);
        data.remove_prefix(static_cast<std::size_t>(count));
    }
    return true;
}

bool readAll(int descriptor, std::string& data, std::size_t offset)
{
    std::size_t read = 0;
    while (read < data.size())
    {
        const auto count = ::pread(
            descriptor,
            data.data() + read,
            data.size() - read,
            static_cast<off_t>(offset + read)
        );
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return false;
        read += static_cast<std::size_t>(count);
    }
    return true;
}

bool syncFile(int descriptor)
{
    for (;;)
    {
        if (::fdatasync(descriptor) == 0)
            return true;
        if (errno != EINTR)
            return false;
    }
}

bool syncDirectory(int descriptor)
{
    for (;;)
    {
        if (::fsync(descriptor) == 0)
            return true;
        if (errno != EINTR)
            return false;
    }
}

[[noreturn]] void invalidJournal()
{
    throw std::runtime_error("invalid or unavailable atomic journal");
}

/** @brief Rejects special, linked or externally writable files before
 * touching bytes. */
struct stat inspect(int descriptor)
{
    struct stat result
    {
    };
    if (descriptor < 0 || ::fstat(descriptor, &result) != 0 ||
        !S_ISREG(result.st_mode) || result.st_nlink != 1 ||
        result.st_uid != ::geteuid() || (result.st_mode & 0077))
        invalidJournal();
    return result;
}

std::string header()
{
    std::string result(fileMagic);
    put32(result, 1);
    put32(result, checksum(result));
    return result;
}

/** @brief Records the revision and mandatory checkpoint frame count.
 * A partial checkpoint is corruption; only later append tails may be
 * cut.
 */
std::string
checkpointHeader(std::uint64_t revision, std::uint32_t frames)
{
    std::string result(checkpointMagic);
    put32(result, 2);
    put64(result, revision);
    put32(result, frames);
    put32(result, checksum(result));
    return result;
}

/** @brief Canonical payloads reject duplicate keys, ambiguous tags
 * and trailing data. */
std::optional<std::vector<AtomicJournal::Mutation>> decode(
    std::string_view payload,
    const AtomicJournal::Snapshot& predecessor,
    std::size_t maxRecordBytes,
    std::size_t expectedSplices
)
{
    if (payload.size() < 4)
        return std::nullopt;
    const auto count = get32(payload);
    payload.remove_prefix(4);
    if (!count || count > 65536 || count > payload.size() / 10 ||
        expectedSplices > count)
        return std::nullopt;
    std::vector<AtomicJournal::Mutation> result;
    result.reserve(count);
    std::set<std::string> seen;
    auto remaining = maxRecordBytes - 4;
    auto remainingSplices = expectedSplices;
    for (std::uint32_t index = 0; index < count; ++index)
    {
        if (payload.size() < 9)
            return std::nullopt;
        const auto tag = static_cast<unsigned char>(payload[0]);
        const auto keyBytes = get32(payload.substr(1));
        const auto valueBytes = get32(payload.substr(5));
        payload.remove_prefix(9);
        if (tag > (expectedSplices ? 2 : 1) || !keyBytes ||
            keyBytes > 256 || 9 + keyBytes > remaining ||
            (tag == 0 && valueBytes) || keyBytes > payload.size() ||
            valueBytes > payload.size() - keyBytes)
            return std::nullopt;
        std::string key(payload.substr(0, keyBytes));
        payload.remove_prefix(keyBytes);
        if (!seen.insert(key).second)
            return std::nullopt;
        remaining -= 9 + keyBytes;
        const auto encoded = payload.substr(0, valueBytes);
        std::optional<std::string> value;
        if (tag == 2)
        {
            if (!remainingSplices ||
                encoded.size() < spliceHeaderBytes)
                return std::nullopt;
            const auto before = predecessor.values.find(key);
            const auto baseBytes = get32(encoded);
            const auto prefix = get32(encoded.substr(4));
            const auto suffix = get32(encoded.substr(8));
            const auto middle = encoded.substr(spliceHeaderBytes);
            if (before == predecessor.values.end() ||
                before->second.size() != baseBytes ||
                prefix > baseBytes || suffix > baseBytes - prefix ||
                prefix > remaining || suffix > remaining - prefix ||
                middle.size() > remaining - prefix - suffix)
                return std::nullopt;
            const auto reconstructed = prefix + suffix +
                                       middle.size();
            if (reconstructed <= valueBytes)
                return std::nullopt;
            value.emplace();
            value->reserve(reconstructed);
            value->append(before->second, 0, prefix);
            value->append(middle);
            value->append(before->second, baseBytes - suffix);
            --remainingSplices;
        }
        else if (tag)
        {
            if (valueBytes > remaining)
                return std::nullopt;
            value.emplace(encoded);
        }
        if (value)
            remaining -= value->size();
        payload.remove_prefix(valueBytes);
        result.push_back({std::move(key), std::move(value)});
    }
    if (!payload.empty() || remainingSplices)
        return std::nullopt;
    return result;
}

std::size_t
payloadSize(const std::vector<AtomicJournal::Mutation>& mutations
) noexcept
{
    std::size_t result = 4;
    for (const auto& mutation : mutations)
    {
        result += 9 + mutation.key.size();
        if (mutation.value)
            result += mutation.value->size();
    }
    return result;
}

struct ValueSplice
{
    std::uint32_t baseBytes, prefix, suffix;
    std::string_view middle;
};

/** @brief Builds at most one replacement range against the actual
 * serial predecessor. Views borrow from the admitted mutation set. */
std::optional<ValueSplice> chooseSplice(
    const AtomicJournal::Mutation& mutation,
    const AtomicJournal::Snapshot& predecessor
)
{
    if (!mutation.value ||
        mutation.value->size() <
            spliceHeaderBytes + minimumSpliceSavings)
        return std::nullopt;
    const auto before = predecessor.values.find(mutation.key);
    if (before == predecessor.values.end())
        return std::nullopt;

    const std::string_view oldValue = before->second;
    const std::string_view newValue = *mutation.value;
    auto [prefixEnd, ignored] = std::mismatch(
        oldValue.begin(),
        oldValue.end(),
        newValue.begin(),
        newValue.end()
    );
    const auto prefix = static_cast<std::size_t>(
        prefixEnd - oldValue.begin()
    );
    const auto oldTail = oldValue.substr(prefix);
    const auto newTail = newValue.substr(prefix);
    auto [suffixEnd, ignoredTail] = std::mismatch(
        oldTail.rbegin(),
        oldTail.rend(),
        newTail.rbegin(),
        newTail.rend()
    );
    const auto suffix = static_cast<std::size_t>(
        suffixEnd - oldTail.rbegin()
    );
    if (prefix + suffix < spliceHeaderBytes + minimumSpliceSavings)
        return std::nullopt;
    return ValueSplice{
        static_cast<std::uint32_t>(oldValue.size()),
        static_cast<std::uint32_t>(prefix),
        static_cast<std::uint32_t>(suffix),
        newTail.substr(0, newTail.size() - suffix)};
}

struct SpliceSource
{
    const AtomicJournal::Snapshot& predecessor;
    const AtomicJournal::Config& config;
};

struct EncodedMutations
{
    std::string bytes;
    std::size_t spliceCount{0};
};

EncodedMutations encode(
    const std::vector<AtomicJournal::Mutation>& mutations,
    std::size_t bytes,
    std::optional<SpliceSource> source = std::nullopt
)
{
    EncodedMutations encoded;
    auto& result = encoded.bytes;
    result.reserve(bytes);
    put32(result, static_cast<std::uint32_t>(mutations.size()));
    for (const auto& mutation : mutations)
    {
        std::optional<ValueSplice> splice;
        if (source)
        {
            const auto& keys = source->config.splicePutKeys;
            const auto& prefix = source->config.splicePutPrefix;
            if ((!prefix.empty() && mutation.key.starts_with(prefix)
                ) ||
                std::find(keys.begin(), keys.end(), mutation.key) !=
                    keys.end())
                splice = chooseSplice(mutation, source->predecessor);
        }
        if (splice)
        {
            ++encoded.spliceCount;
            result.push_back(2);
            put32(
                result,
                static_cast<std::uint32_t>(mutation.key.size())
            );
            put32(
                result,
                static_cast<std::uint32_t>(
                    spliceHeaderBytes + splice->middle.size()
                )
            );
            result += mutation.key;
            put32(result, splice->baseBytes);
            put32(result, splice->prefix);
            put32(result, splice->suffix);
            result += splice->middle;
            continue;
        }
        result.push_back(mutation.value ? 1 : 0);
        put32(
            result,
            static_cast<std::uint32_t>(mutation.key.size())
        );
        put32(
            result,
            mutation.value
                ? static_cast<std::uint32_t>(mutation.value->size())
                : 0
        );
        result += mutation.key;
        if (mutation.value)
            result += *mutation.value;
    }
    if (encoded.spliceCount > 2)
    {
        // Each splice saved at least 256 bytes. The count fits within
        // the original logical frame allowance.
        put32(
            result,
            static_cast<std::uint32_t>(encoded.spliceCount)
        );
    }
    return encoded;
}

void store32(char* output, std::uint32_t value) noexcept
{
    for (int shift = 24; shift >= 0; shift -= 8)
        *output++ = static_cast<char>((value >> shift) & 255);
}

/** @brief Wraps the same mutation payload in a checksummed record.
 * Compression uses the existing output allocation and only wins
 * when the physical payload is meaningfully smaller.
 */
std::string frame(
    std::uint64_t revision,
    const EncodedMutations& encoded,
    [[maybe_unused]] bool compress = false
)
{
    constexpr std::array magic{
        frameMagic,
        spliceFrameMagic,
        dualSpliceFrameMagic,
        multiSpliceFrameMagic};
    const auto kind = std::min(encoded.spliceCount, magic.size() - 1);
    const auto& payload = encoded.bytes;
    auto marker = magic[kind];
    std::string result;
    result.resize_and_overwrite(
        frameHeaderBytes + payload.size(),
        [&](char* output, std::size_t) noexcept
        {
            auto* body = output + frameHeaderBytes;
#ifdef ARENA_ENABLE_JOURNAL_LZ4
            if (compress && payload.size() >= minimumCompressionBytes)
            {
                const auto available = payload.size() -
                                       compressionHeaderBytes -
                                       minimumCompressionSavings;
                const auto written = LZ4_compress_default(
                    payload.data(),
                    body + compressionHeaderBytes,
                    static_cast<int>(payload.size()),
                    static_cast<int>(available)
                );
                if (written > 0)
                {
                    store32(
                        body,
                        static_cast<std::uint32_t>(payload.size())
                    );
                    store32(
                        body + 4,
                        static_cast<std::uint32_t>(kind)
                    );
                    marker = compressedFrameMagic;
                    return frameHeaderBytes + compressionHeaderBytes +
                           static_cast<std::size_t>(written);
                }
            }
#endif
            std::memcpy(body, payload.data(), payload.size());
            return frameHeaderBytes + payload.size();
        }
    );
    auto* header = result.data();
    std::memcpy(header, marker.data(), marker.size());
    const std::string_view bytes(result);
    store32(
        header + 4,
        static_cast<std::uint32_t>(result.size() - frameHeaderBytes)
    );
    store32(header + 8, static_cast<std::uint32_t>(revision >> 32));
    store32(header + 12, static_cast<std::uint32_t>(revision));
    store32(header + 16, checksum(bytes.substr(frameHeaderBytes)));
    store32(header + 20, checksum(bytes.substr(0, 20)));
    return result;
}

#ifdef ARENA_ENABLE_JOURNAL_LZ4
/** @brief Validates both length bounds before allocating the decoded
 * mutation payload. Kind identifies the original splice encoding.
 */
bool decompressPayload(
    std::string& bytes,
    std::size_t maxRecordBytes,
    std::uint32_t& kind
)
{
    if (bytes.size() <= compressionHeaderBytes)
        return false;
    const auto length = get32(bytes);
    kind = get32(std::string_view(bytes).substr(4));
    if (kind > 3 || length <= bytes.size() || length > maxRecordBytes)
        return false;
    std::string decoded(length, '\0');
    const auto recovered = LZ4_decompress_safe(
        bytes.data() + compressionHeaderBytes,
        decoded.data(),
        static_cast<int>(bytes.size() - compressionHeaderBytes),
        static_cast<int>(length)
    );
    if (recovered != static_cast<int>(length))
        return false;
    bytes = std::move(decoded);
    return true;
}
#endif

/** @brief Bounds each checkpoint frame by the same admission limit as
 * normal mutations. The immutable image is prepared before touching
 * disk.
 */
std::optional<std::string> checkpoint(
    const AtomicJournal::Snapshot& snapshot,
    const AtomicJournal::Config& config,
    std::size_t appendBytes
)
{
    std::vector<AtomicJournal::Mutation> chunk;
    std::vector<std::string> frames;
    std::size_t encoded = 4, total = checkpointHeaderBytes;
    const auto flush = [&]() -> bool
    {
        if (chunk.empty())
            return true;
        auto bytes = frame(snapshot.revision, encode(chunk, encoded));
        if (bytes.size() > config.maxBytes - total)
            return false;
        total += bytes.size();
        frames.push_back(std::move(bytes));
        chunk.clear();
        encoded = 4;
        return true;
    };
    for (const auto& [key, value] : snapshot.values)
    {
        const auto charge = 9 + key.size() + value.size();
        if (charge > config.maxRecordBytes - 4)
            return std::nullopt;
        if ((charge > config.maxRecordBytes - encoded ||
             chunk.size() == 65536) &&
            !flush())
            return std::nullopt;
        chunk.push_back({key, value});
        encoded += charge;
    }
    if (!flush() || appendBytes > config.maxBytes - total)
        return std::nullopt;
    auto result = checkpointHeader(
        snapshot.revision,
        static_cast<std::uint32_t>(frames.size())
    );
    result.reserve(total);
    for (const auto& bytes : frames)
        result += bytes;
    return result;
}

/** @brief Charges the complete resulting state, including shared rows
 * and any unused storage retained by the detached index.
 */
bool apply(
    AtomicJournal::Snapshot& snapshot,
    const AtomicJournal::Values& predecessor,
    const std::vector<AtomicJournal::Mutation>& mutations,
    const AtomicJournal::Config& config,
    std::size_t& stateBytes
)
{
    auto values = predecessor.withMutations(mutations);
    if (values.size() > config.maxKeys)
        return false;
    using Row = std::shared_ptr<
        const AtomicJournal::Values::value_type>;
    const auto unused = values.capacity() - values.size();
    if (unused > config.maxStateBytes / sizeof(Row))
        return false;
    auto bytes = unused * sizeof(Row);
    // Per-entry overhead includes the row allocation, its shared
    // ownership record and one index pointer.
    constexpr std::size_t rowOverhead = 128;
    static_assert(
        sizeof(AtomicJournal::Values::value_type) + sizeof(Row) <
        rowOverhead
    );
    for (const auto& [key, value] : values)
    {
        const auto remaining = config.maxStateBytes - bytes;
        if (rowOverhead > remaining ||
            key.capacity() > remaining - rowOverhead ||
            value.capacity() >
                remaining - rowOverhead - key.capacity())
            return false;
        bytes += rowOverhead + key.capacity() + value.capacity();
    }
    snapshot.values = std::move(values);
    stateBytes = bytes;
    return true;
}
} // namespace

AtomicJournal::Values::Values(
    std::map<std::string, std::string> entries
)
{
    m_rows.reserve(entries.size());
    for (auto& [key, value] : entries)
        m_rows.push_back(
            std::make_shared<const value_type>(key, std::move(value))
        );
}

AtomicJournal::Values::const_iterator
AtomicJournal::Values::begin() const noexcept
{
    return const_iterator(m_rows.begin());
}

AtomicJournal::Values::const_iterator
AtomicJournal::Values::end() const noexcept
{
    return const_iterator(m_rows.end());
}

AtomicJournal::Values::Rows::const_iterator
AtomicJournal::Values::lower(std::string_view key) const noexcept
{
    return std::lower_bound(
        m_rows.cbegin(),
        m_rows.cend(),
        key,
        [](const Row& row, std::string_view name)
        { return row->first < name; }
    );
}

AtomicJournal::Values::const_iterator
AtomicJournal::Values::lower_bound(std::string_view key
) const noexcept
{
    return const_iterator(lower(key));
}

AtomicJournal::Values::const_iterator
AtomicJournal::Values::find(std::string_view key) const noexcept
{
    const auto found = lower(key);
    return found != m_rows.end() && (*found)->first == key
               ? const_iterator(found)
               : end();
}

bool AtomicJournal::Values::contains(std::string_view key
) const noexcept
{
    return find(key) != end();
}

const std::string& AtomicJournal::Values::at(std::string_view key
) const
{
    const auto found = find(key);
    if (found == end())
        throw std::out_of_range("journal key missing");
    return found->second;
}

std::size_t AtomicJournal::Values::size() const noexcept
{
    return m_rows.size();
}

std::size_t AtomicJournal::Values::capacity() const noexcept
{
    return m_rows.capacity();
}

bool AtomicJournal::Values::empty() const noexcept
{
    return m_rows.empty();
}

bool AtomicJournal::Values::operator==(const Values& other
) const noexcept
{
    return std::equal(begin(), end(), other.begin(), other.end());
}

void AtomicJournal::Values::insert_or_assign(
    std::string key, std::string value
)
{
    const auto found = lower(key);
    const bool exists = found != m_rows.end() &&
                        (*found)->first == key;
    auto row = std::make_shared<const value_type>(
        std::move(key),
        std::move(value)
    );
    if (exists)
        m_rows[found - m_rows.cbegin()] = std::move(row);
    else
        m_rows.insert(found, std::move(row));
}

std::pair<AtomicJournal::Values::const_iterator, bool>
AtomicJournal::Values::emplace(std::string key, std::string value)
{
    const auto found = lower(key);
    if (found != m_rows.end() && (*found)->first == key)
        return {const_iterator(found), false};
    auto entry = std::make_shared<const value_type>(
        std::move(key),
        std::move(value)
    );
    return {
        const_iterator(m_rows.insert(found, std::move(entry))),
        true};
}

std::size_t AtomicJournal::Values::erase(std::string_view key)
{
    const auto found = lower(key);
    if (found == m_rows.end() || (*found)->first != key)
        return 0;
    m_rows.erase(found);
    return 1;
}

AtomicJournal::Values AtomicJournal::Values::withMutations(
    std::span<const Mutation> mutations
) const
{
    std::vector<const Mutation*> sorted;
    sorted.reserve(mutations.size());
    for (const auto& mutation : mutations)
        sorted.push_back(&mutation);
    std::sort(
        sorted.begin(),
        sorted.end(),
        [](const auto* a, const auto* b) { return a->key < b->key; }
    );
    if (std::adjacent_find(
            sorted.begin(),
            sorted.end(),
            [](const auto* a, const auto* b)
            { return a->key == b->key; }
        ) != sorted.end())
        throw std::invalid_argument("duplicate journal key");

    auto count = m_rows.size();
    for (const auto* mutation : sorted)
    {
        const bool exists = contains(mutation->key);
        if (!exists && mutation->value)
            ++count;
        else if (exists && !mutation->value)
            --count;
    }
    Values next;
    next.m_rows.reserve(count);
    auto prior = m_rows.begin();
    for (const auto* mutation : sorted)
    {
        while (prior != m_rows.end() &&
               (*prior)->first < mutation->key)
            next.m_rows.push_back(*prior++);
        if (prior != m_rows.end() && (*prior)->first == mutation->key)
            ++prior;
        if (mutation->value)
            next.m_rows.push_back(std::make_shared<const value_type>(
                mutation->key,
                *mutation->value
            ));
    }
    next.m_rows.insert(next.m_rows.end(), prior, m_rows.end());
    return next;
}

struct AtomicJournal::State : std::enable_shared_from_this<State>
{
    /** @brief Shares only a bounded last-reader deletion queue.
     * The writer and journal use this gate, but snapshots keep only a
     * weak reference. No file, State or reader lifetime is extended.
     */
    struct Reclamation
    {
        explicit Reclamation(std::size_t count, std::size_t bytes)
            : maxCount(count)
            , maxBytes(bytes)
        {
        }
        /** @brief Cleans construction/thread-start failure without
         * requiring an executor or another thread. */
        ~Reclamation()
        {
            while (first)
            {
                auto* current = first;
                first = current->m_reclaimNext;
                delete current;
            }
        }
        /** @brief Enqueues without allocating, or destroys outside
         * the gate when the bounded handoff is unavailable. */
        void dispose(Snapshot* snapshot) noexcept
        {
            bool queued = false;
            {
                std::lock_guard gate(mutex);
                const bool onWriter = writer ==
                                      std::this_thread::get_id();
                const auto charge = snapshot->m_reclaimCharge;
                if (!onWriter && accepting && charge &&
                    pending < maxCount &&
                    charge <= maxBytes - pendingBytes)
                {
                    snapshot->m_reclaimNext = nullptr;
                    if (last)
                        last->m_reclaimNext = snapshot;
                    else
                        first = snapshot;
                    last = snapshot;
                    ++pending;
                    pendingBytes += charge;
                    peakPending = std::max(peakPending, pending);
                    peakBytes = std::max(peakBytes, pendingBytes);
                    queued = true;
                }
                else if (!onWriter)
                    ++fallbacks;
            }
            if (queued)
                wake.notify_one();
            else
                delete snapshot;
        }

        /// The same gate covers job admission, shutdown and handoff.
        std::mutex mutex;
        /// Either a new journal job or a final reader wakes the
        /// writer.
        std::condition_variable wake;
        /// Independent hard bounds never change commit admission.
        const std::size_t maxCount, maxBytes;
        /// Raw links exist only after the last strong reader expires.
        Snapshot* first{nullptr};
        Snapshot* last{nullptr};
        /// Includes the detached snapshot currently being destroyed.
        std::size_t pending{0}, pendingBytes{0};
        /// Observable high-water marks and completed/fallback totals.
        std::size_t peakPending{0}, peakBytes{0};
        std::uint64_t completed{0}, fallbacks{0};
        /// Closed until the real writer starts, and forever after
        /// stop.
        bool accepting{false};
        /// Only this thread bypasses its own handoff queue.
        std::thread::id writer;
    };

    /** @brief Allocates one independently proven snapshot.
     * Control-block failure invokes the same safe inline fallback.
     */
    std::shared_ptr<Snapshot> makeSnapshot()
    {
        return std::shared_ptr<Snapshot>(
            new Snapshot(),
            [weak = std::weak_ptr<Reclamation>(reclamation
             )](Snapshot* snapshot) noexcept
            {
                if (const auto owner = weak.lock())
                    owner->dispose(snapshot);
                else
                    delete snapshot;
            }
        );
    }
    /** @brief Freezes the retained charge before physical admission.
     * apply() already counted the map; no last-reader scan is needed.
     */
    static std::size_t reclaimCharge(
        const Snapshot& snapshot, std::size_t stateBytes
    ) noexcept
    {
        std::size_t charge = sizeof(Snapshot) + 128;
        const auto add = [&charge](std::size_t amount)
        {
            if (amount >
                std::numeric_limits<std::size_t>::max() - charge)
                return false;
            charge += amount;
            return true;
        };
        if (!add(stateBytes) ||
            snapshot.m_writes.capacity() >
                std::numeric_limits<std::size_t>::max() /
                    sizeof(Mutation) ||
            !add(snapshot.m_writes.capacity() * sizeof(Mutation)))
            return 0;
        for (const auto& mutation : snapshot.m_writes)
            if (!add(mutation.key.capacity()) ||
                (mutation.value && !add(mutation.value->capacity())
                ) ||
                !add(128))
                return 0;
        return charge;
    }
    struct Job
    {
        /// Caller revision checked on the unique writer before any
        /// write.
        std::uint64_t expected;
        /// Owning bounded values; never contains an actor or
        /// transport object.
        std::vector<Mutation> mutations;
        /// Serialized owner delivery retained through real
        /// completion.
        Completion completion;
        /// Queue and callback-retention accounting reserved at
        /// admission.
        std::size_t charge;
        /// Set after successful enqueue while the queue gate is held.
        TimingClock::time_point queuedAt{};
    };
    static_assert(std::is_nothrow_move_constructible_v<Job>);

    State(boost::asio::any_io_executor executor, Config value)
        : config(std::move(value))
        , reclamation(std::make_shared<Reclamation>(
              config.maxReclaimSnapshots, config.maxReclaimBytes
          ))
        , mutex(reclamation->mutex)
        , wake(reclamation->wake)
        , strand(boost::asio::make_strand(executor))
        , work(boost::asio::make_work_guard(strand.get_inner_executor(
          )))
    {
        if (!executor || config.directory.empty() ||
            config.maxBytes < 128 ||
            config.maxBytes > 1024ULL * 1024 * 1024 ||
            config.maxRecordBytes < 32 ||
            config.maxRecordBytes > 4 * 1024 * 1024 ||
            config.maxRecordBytes > config.maxBytes - 40 ||
            !config.maxPending || config.maxPending > 4096 ||
            config.maxPendingBytes < 256 ||
            config.maxPendingBytes > 256 * 1024 * 1024 ||
            config.maxStateBytes < 128 ||
            config.maxStateBytes > 256 * 1024 * 1024 ||
            !config.maxKeys || config.maxKeys > 1000000 ||
            !config.maxReclaimSnapshots ||
            config.maxReclaimSnapshots > 4096 ||
            config.maxReclaimBytes < 256 ||
            config.maxReclaimBytes > 256 * 1024 * 1024)
            throw std::invalid_argument(
                "invalid atomic journal limits"
            );
#ifndef ARENA_ENABLE_JOURNAL_LZ4
        if (config.compressAppendRecords)
            throw std::invalid_argument(
                "journal LZ4 codec was not built"
            );
#endif
        for (const auto& key : config.splicePutKeys)
            if (key.size() > 256 || key.capacity() > 256)
                throw std::invalid_argument("invalid splice Put key");
        if (config.splicePutPrefix.size() > 256 ||
            config.splicePutPrefix.capacity() > 256)
            throw std::invalid_argument("invalid splice Put prefix");
        if (!config.splicePutKeys[0].empty() &&
            config.splicePutKeys[0] == config.splicePutKeys[1])
            throw std::invalid_argument("duplicate splice Put key");
        for (const auto& key : config.unchangedPutKeys)
            if (key.size() > 256 || key.capacity() > 256)
                throw std::invalid_argument(
                    "invalid unchanged Put key"
                );
        if (!config.unchangedPutKeys[0].empty() &&
            config.unchangedPutKeys[0] == config.unchangedPutKeys[1])
            throw std::invalid_argument("duplicate unchanged Put key"
            );
        std::filesystem::create_directories(config.directory);
        directory = FileDescriptor(::open(
            config.directory.c_str(),
            O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW
        ));
        struct stat directoryInfo
        {
        };
        if (!directory.valid() ||
            ::fstat(directory.get(), &directoryInfo) != 0 ||
            directoryInfo.st_uid != ::geteuid() ||
            (directoryInfo.st_mode & 0022))
            invalidJournal();
        lock = FileDescriptor(::openat(
            directory.get(),
            ".authority.lock",
            O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK,
            0600
        ));
        inspect(lock.get());
        if (::flock(lock.get(), LOCK_EX | LOCK_NB) != 0)
            invalidJournal();
        journal = FileDescriptor(::openat(
            directory.get(),
            "authority.wal",
            O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK,
            0600
        ));
        auto before = inspect(journal.get());
        if (before.st_size < 0 ||
            static_cast<std::uintmax_t>(before.st_size) >
                config.maxBytes)
            invalidJournal();
        if (!before.st_size)
        {
            if (!writeAll(journal.get(), header(), 0) ||
                !syncFile(journal.get()))
                invalidJournal();
            before = inspect(journal.get());
        }
        if (!syncDirectory(directory.get()))
            invalidJournal();
        recover(before);
    }

    /** @brief Accepts only an incomplete final frame as a recoverable
     * crash tail. */
    void recover(const struct stat& before)
    {
        const auto size = static_cast<std::size_t>(before.st_size);
        if (size < fileHeaderBytes)
            invalidJournal();
        std::string bytes(fileHeaderBytes, '\0');
        if (!readAll(journal.get(), bytes, 0))
            invalidJournal();
        auto current = makeSnapshot();
        std::size_t stateBytes = 0;
        std::size_t offset = fileHeaderBytes;
        std::uint32_t checkpointFrames = 0;
        std::set<std::string> checkpointKeys;
        if (bytes != header())
        {
            if (bytes.substr(0, 8) != checkpointMagic ||
                size < checkpointHeaderBytes)
                invalidJournal();
            bytes.assign(checkpointHeaderBytes, '\0');
            if (!readAll(journal.get(), bytes, 0) ||
                get32(std::string_view(bytes).substr(8)) != 2 ||
                checksum(std::string_view(bytes).substr(0, 24)) !=
                    get32(std::string_view(bytes).substr(24)))
                invalidJournal();
            current->revision = get64(
                std::string_view(bytes).substr(12)
            );
            checkpointFrames = get32(std::string_view(bytes).substr(20
            ));
            if (!current->revision ||
                checkpointFrames > config.maxKeys)
                invalidJournal();
            offset = checkpointHeaderBytes;
        }
        bool tail = false;
        while (offset < size)
        {
            const auto remaining = size - offset;
            bytes.assign(std::min(frameHeaderBytes, remaining), '\0');
            if (!readAll(journal.get(), bytes, offset))
                invalidJournal();
            const auto magic = std::string_view(bytes).substr(
                0,
                frameMagic.size()
            );
            const bool append = !checkpointFrames;
            const bool appendFormat =
                append && (spliceFrameMagic.starts_with(magic) ||
                           dualSpliceFrameMagic.starts_with(magic) ||
                           multiSpliceFrameMagic.starts_with(magic) ||
                           compressedFrameMagic.starts_with(magic));
            if (!frameMagic.starts_with(magic) && !appendFormat)
                invalidJournal();
            const bool compressed = magic == compressedFrameMagic;
#ifndef ARENA_ENABLE_JOURNAL_LZ4
            if (compressed)
                throw std::runtime_error(
                    "journal LZ4 codec was not built"
                );
#endif
            auto kind = magic == multiSpliceFrameMagic  ? 3U
                        : magic == dualSpliceFrameMagic ? 2U
                        : magic == spliceFrameMagic     ? 1U
                                                        : 0U;
            if (remaining < frameHeaderBytes)
            {
                if (checkpointFrames)
                    invalidJournal();
                tail = true;
                break;
            }
            if (checksum(std::string_view(bytes).substr(0, 20)) !=
                get32(std::string_view(bytes).substr(20)))
                invalidJournal();
            const auto length = get32(std::string_view(bytes).substr(4
            ));
            const auto revision = get64(
                std::string_view(bytes).substr(8)
            );
            const auto crc = get32(std::string_view(bytes).substr(16)
            );
            if (!length || length > config.maxRecordBytes ||
                (checkpointFrames
                     ? revision != current->revision
                     : (current->revision ==
                            std::numeric_limits<std::uint64_t>::max(
                            ) ||
                        revision != current->revision + 1)))
                invalidJournal();
            if (length > remaining - frameHeaderBytes)
            {
                if (checkpointFrames)
                    invalidJournal();
                tail = true;
                break;
            }
            bytes.assign(length, '\0');
            if (!readAll(
                    journal.get(),
                    bytes,
                    offset + frameHeaderBytes
                ) ||
                checksum(bytes) != crc)
                invalidJournal();
#ifdef ARENA_ENABLE_JOURNAL_LZ4
            if (compressed && !decompressPayload(
                                  bytes,
                                  config.maxRecordBytes,
                                  kind
                              ))
                invalidJournal();
#endif
            std::string_view payload(bytes);
            std::size_t expectedSplices = kind;
            if (kind == 3)
            {
                if (payload.size() < 8)
                    invalidJournal();
                expectedSplices = get32(
                    payload.substr(payload.size() - 4)
                );
                if (expectedSplices < 3)
                    invalidJournal();
                payload.remove_suffix(4);
            }
            const auto mutations = decode(
                payload,
                *current,
                config.maxRecordBytes,
                expectedSplices
            );
            if (!mutations)
                invalidJournal();
            if (checkpointFrames)
            {
                for (const auto& mutation : *mutations)
                    if (!mutation.value ||
                        !checkpointKeys.insert(mutation.key).second)
                        invalidJournal();
                --checkpointFrames;
            }
            if (!apply(
                    *current,
                    current->values,
                    *mutations,
                    config,
                    stateBytes
                ))
                invalidJournal();
            current->revision = revision;
            offset += frameHeaderBytes + length;
        }
        if (checkpointFrames)
            invalidJournal();
        const auto after = inspect(journal.get());
        if (before.st_size != after.st_size ||
            before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
            before.st_mtim.tv_nsec != after.st_mtim.tv_nsec ||
            before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
            before.st_ctim.tv_nsec != after.st_ctim.tv_nsec)
            invalidJournal();
        if (tail &&
            ::ftruncate(journal.get(), static_cast<off_t>(offset)) !=
                0)
            invalidJournal();
        // A complete recovered frame may have preceded a lost sync
        // acknowledgement.
        if (!syncFile(journal.get()))
            invalidJournal();
        counts.fileBytes = offset;
        current->m_reclaimCharge = reclaimCharge(
            *current,
            stateBytes
        );
        published.store(
            std::move(current),
            std::memory_order_release
        );
    }

    /** @brief Replaces only an acknowledged prefix on the disk owner.
     * The separate lock file fences both inodes. Sync-before-rename
     * and directory sync make recovery choose a complete old or new
     * prefix.
     */
    bool replaceJournal(
        std::string_view bytes, TimingClock::duration constructionTime
    )
    {
        const auto started = config.observeTimings
                                 ? TimingClock::now()
                                 : TimingClock::time_point{};
        FileDescriptor replacement(::openat(
            directory.get(),
            ".authority.compact",
            O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK,
            0600
        ));
        try
        {
            inspect(replacement.get());
        }
        catch (...)
        {
            return false;
        }
        if (::ftruncate(replacement.get(), 0) != 0 ||
            !writeAll(replacement.get(), bytes, 0) ||
            !syncFile(replacement.get()) ||
            ::renameat(
                directory.get(),
                ".authority.compact",
                directory.get(),
                "authority.wal"
            ) != 0 ||
            !syncDirectory(directory.get()))
            return false;
        journal = std::move(replacement);
        const auto elapsed = config.observeTimings
                                 ? TimingClock::now() - started
                                 : TimingClock::duration{};
        std::lock_guard gate(mutex);
        counts.fileBytes = bytes.size();
        ++counts.compactions;
        if (config.observeTimings)
            counts.timing.checkpoint.record(
                constructionTime + elapsed
            );
        return true;
    }

    Result uncertain()
    {
        std::lock_guard gate(mutex);
        ++counts.ioFailures;
        counts.poisoned = true;
        counts.accepting = false;
        stopping = true;
        reclamation->accepting = false;
        return std::unexpected(Error::OutcomeUnknown);
    }

    /** @brief Compares only on the serial writer, including earlier
     * queued commits whose owner completion has not run yet. Erases
     * never qualify. The anchor is an existing, already charged Put;
     * no empty frame or extra mutation is introduced.
     */
    bool suppressUnchangedPuts(
        std::vector<Mutation>& mutations, const Snapshot& current
    ) const
    {
        if (config.unchangedPutKeys[0].empty() &&
            config.unchangedPutKeys[1].empty())
            return false;
        const auto unchanged = [&](const Mutation& mutation)
        {
            if (!mutation.value ||
                std::none_of(
                    config.unchangedPutKeys.begin(),
                    config.unchangedPutKeys.end(),
                    [&](const auto& key)
                    { return !key.empty() && key == mutation.key; }
                ))
                return false;
            const auto before = current.values.find(mutation.key);
            return before != current.values.end() &&
                   before->second == *mutation.value;
        };
        std::string_view anchor;
        if (std::all_of(
                mutations.begin(),
                mutations.end(),
                unchanged
            ))
            for (const auto& key : config.unchangedPutKeys)
                if (std::any_of(
                        mutations.begin(),
                        mutations.end(),
                        [&](const auto& mutation)
                        { return mutation.key == key; }
                    ))
                {
                    anchor = key;
                    break;
                }
        return std::erase_if(
                   mutations,
                   [&](const auto& mutation) {
                       return mutation.key != anchor &&
                              unchanged(mutation);
                   }
               ) != 0;
    }

    Result process(Job& job)
    {
        const auto started = config.observeTimings
                                 ? TimingClock::now()
                                 : TimingClock::time_point{};
        {
            std::lock_guard gate(mutex);
            if (counts.poisoned)
                return std::unexpected(Error::Unavailable);
        }
        const auto current = published.load(std::memory_order_acquire
        );
        if (current->revision != job.expected)
        {
            std::lock_guard gate(mutex);
            ++counts.conflicts;
            return std::unexpected(Error::Conflict);
        }
        if (current->revision ==
            std::numeric_limits<std::uint64_t>::max())
            return std::unexpected(Error::Capacity);
        // The candidate has its own index and shares only unchanged
        // rows with the predecessor. No proof or mutable state is
        // shared.
        auto next = makeSnapshot();
        std::size_t stateBytes = 0;
        if (!apply(
                *next,
                current->values,
                job.mutations,
                config,
                stateBytes
            ))
            return std::unexpected(Error::Capacity);
        next->revision = current->revision + 1;
        const auto originalPayloadSize = payloadSize(job.mutations);
        const auto originalFrameSize = frameHeaderBytes +
                                       originalPayloadSize;
        // Own the original admitted write set before preflight.
        // Publication after fdatasync performs no allocation and
        // creates no strong history.
        next->m_predecessor = current;
        next->m_identity = next;
        next->m_writes = std::move(job.mutations);
        next->m_reclaimCharge = reclaimCharge(*next, stateBytes);
        if (!next->m_reclaimCharge)
            return std::unexpected(Error::Capacity);
        std::size_t offset;
        {
            std::lock_guard gate(mutex);
            offset = counts.fileBytes;
        }
        std::optional<std::string> image;
        TimingClock::duration checkpointConstruction{};
        if (originalFrameSize > config.maxBytes - offset)
        {
            const auto
                checkpointStarted = config.observeTimings
                                        ? TimingClock::now()
                                        : TimingClock::time_point{};
            image = checkpoint(*current, config, originalFrameSize);
            if (config.observeTimings)
                checkpointConstruction = TimingClock::now() -
                                         checkpointStarted;
            if (!image)
                return std::unexpected(Error::Capacity);
        }
        // Original admission, state, frame and checkpoint bounds
        // precede filtering. Preserve this job's rollover decision
        // against the actual current prefix, even if fewer wire
        // bytes would fit without it. Job::charge stays unchanged.
        auto encoded = originalPayloadSize;
        if (suppressUnchangedPuts(next->m_writes, *current))
        {
            encoded = payloadSize(next->m_writes);
            next->m_reclaimCharge = reclaimCharge(*next, stateBytes);
            if (!next->m_reclaimCharge)
                return std::unexpected(Error::Capacity);
        }
        // Serialize and checksum only the mutations that reach disk.
        // Complete all allocations before replacing or appending.
        const auto bytes = frame(
            next->revision,
            encode(
                next->m_writes,
                encoded,
                SpliceSource{*current, config}
            ),
            config.compressAppendRecords
        );
        const auto preparation = config.observeTimings
                                     ? TimingClock::now() - started -
                                           checkpointConstruction
                                     : TimingClock::duration{};
        if (image)
        {
            if (!replaceJournal(*image, checkpointConstruction))
                return uncertain();
            offset = image->size();
        }
        const auto writeStarted = config.observeTimings
                                      ? TimingClock::now()
                                      : TimingClock::time_point{};
        if (!writeAll(journal.get(), bytes, offset))
            return uncertain();
        const auto syncStarted = config.observeTimings
                                     ? TimingClock::now()
                                     : TimingClock::time_point{};
        if (!syncFile(journal.get()))
            return uncertain();
        const auto syncElapsed = config.observeTimings
                                     ? TimingClock::now() -
                                           syncStarted
                                     : TimingClock::duration{};
        published.store(std::move(next), std::memory_order_release);
        {
            std::lock_guard gate(mutex);
            counts.fileBytes += bytes.size();
            ++counts.committed;
            if (config.observeTimings)
            {
                counts.timing.writerPreparation.record(preparation);
                counts.timing.appendWrite.record(
                    syncStarted - writeStarted
                );
                counts.timing.appendSync.record(syncElapsed);
            }
        }
        return current->revision + 1;
    }

    /** @brief Pending accounting survives disk completion until owner
     * delivery. */
    void deliver(Job job, Result result) noexcept
    {
        const auto charge = job.charge;
        try
        {
            const auto postedAt = config.observeTimings
                                      ? TimingClock::now()
                                      : TimingClock::time_point{};
            boost::asio::post(
                strand,
                [self = shared_from_this(),
                 completion = std::move(job.completion),
                 result,
                 charge,
                 postedAt]() mutable
                {
                    const auto deliveryElapsed =
                        self->config.observeTimings
                            ? TimingClock::now() - postedAt
                            : TimingClock::duration{};
                    try
                    {
                        completion(result);
                    }
                    catch (...)
                    {
                        std::lock_guard gate(self->mutex);
                        ++self->counts.callbackFailures;
                    }
                    {
                        std::lock_guard gate(self->mutex);
                        --self->counts.pending;
                        self->counts.pendingBytes -= charge;
                        if (self->config.observeTimings)
                            self->counts.timing.ownerDelivery.record(
                                deliveryElapsed
                            );
                    }
                }
            );
        }
        catch (...)
        {
            std::lock_guard gate(mutex);
            --counts.pending;
            counts.pendingBytes -= charge;
            ++counts.deliveryFailures;
            counts.poisoned = true;
            counts.accepting = false;
            stopping = true;
            reclamation->accepting = false;
        }
    }

    /** @brief Fairly drains jobs and bounded final-reader handoffs.
     * Deletion runs outside the gate and retains its credit until the
     * actual destructor returns. Stop fences new handoffs, not
     * readers.
     */
    void run() noexcept
    {
        {
            std::lock_guard gate(mutex);
            reclamation->writer = std::this_thread::get_id();
            reclamation->accepting = !stopping;
        }
        bool preferReclaim = true;
        for (;;)
        {
            Job job;
            Snapshot* retired = nullptr;
            {
                std::unique_lock gate(mutex);
                wake.wait(
                    gate,
                    [&] {
                        return stopping || !queue.empty() ||
                               reclamation->first;
                    }
                );
                if (stopping)
                    reclamation->accepting = false;
                if (reclamation->first &&
                    (preferReclaim || queue.empty()))
                {
                    retired = reclamation->first;
                    reclamation->first = retired->m_reclaimNext;
                    if (!reclamation->first)
                        reclamation->last = nullptr;
                    preferReclaim = false;
                }
                else if (!queue.empty())
                {
                    job = std::move(queue.front());
                    queue.pop_front();
                    if (config.observeTimings)
                        counts.timing.workerQueue.record(
                            TimingClock::now() - job.queuedAt
                        );
                    preferReclaim = true;
                }
                else
                    break;
            }
            if (retired)
            {
                const auto charge = retired->m_reclaimCharge;
                delete retired;
                {
                    std::lock_guard gate(mutex);
                    --reclamation->pending;
                    reclamation->pendingBytes -= charge;
                    ++reclamation->completed;
                }
                continue;
            }
            Result result = std::unexpected(Error::Capacity);
            try
            {
                result = process(job);
            }
            catch (...)
            {
                // All potentially allocating preparation precedes
                // write admission.
            }
            deliver(std::move(job), result);
        }
        journal = FileDescriptor{};
        lock = FileDescriptor{};
        directory = FileDescriptor{};
        {
            std::lock_guard gate(mutex);
            // Thread ids may be reused after exit; later readers are
            // always off-writer releases, including after close.
            reclamation->writer = {};
            counts.writerStopped = true;
        }
        work.reset();
    }

    /// Construction fixes every file, state and admission limit.
    const Config config;
    /// Snapshot deleters borrow this gate without retaining State or
    /// its file descriptors; it outlives the published snapshot
    /// field.
    std::shared_ptr<Reclamation> reclamation;
    /// One shared gate avoids a lost wake or nested lock on handoff.
    std::mutex& mutex;
    std::condition_variable& wake;
    /// User completions share one external-executor strand.
    boost::asio::strand<boost::asio::any_io_executor> strand;
    /// Keeps the external executor alive until all writer deliveries
    /// are posted.
    boost::asio::executor_work_guard<boost::asio::any_io_executor>
        work;
    /// The writer closes all three descriptors before publishing
    /// writerStopped.
    FileDescriptor directory, lock, journal;
    /// Only the disk owner publishes complete immutable state copies.
    std::atomic<std::shared_ptr<const Snapshot>> published;
    /// Pending counts additionally include active and undelivered
    /// jobs.
    std::deque<Job> queue;
    /// All counters are protected by mutex.
    Stats counts;
    /// Disk failure and explicit shutdown both retire admission
    /// permanently.
    bool stopping{false};
    /// Destructor joins only after requesting stop, never from user
    /// callbacks.
    std::mutex joinMutex;
    /// Exactly one thread mutates the journal and working state.
    std::thread writer;
};

bool AtomicJournal::Snapshot::verifiesTransition(
    const Snapshot& base, std::span<const Mutation> expected
) const noexcept
{
    if (this == &base)
        return expected.empty();
    if (base.revision == std::numeric_limits<std::uint64_t>::max() ||
        revision != base.revision + 1 ||
        m_predecessor.lock().get() != &base ||
        m_identity.lock().get() != this)
        return false;
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        const auto& mutation = expected[i];
        if (mutation.key.empty() ||
            (i && !(expected[i - 1].key < mutation.key)))
            return false;
        const auto value = values.find(mutation.key);
        if (mutation.value ? value == values.end() ||
                                 value->second != *mutation.value
                           : value != values.end())
            return false;
    }
    for (const auto& actual : m_writes)
    {
        const auto planned = std::lower_bound(
            expected.begin(),
            expected.end(),
            actual.key,
            [](const auto& mutation, const auto& key)
            { return mutation.key < key; }
        );
        if (planned != expected.end() && planned->key == actual.key)
        {
            if (actual.value != planned->value)
                return false;
        }
        else
        {
            const auto before = base.values.find(actual.key);
            if (actual.value ? before == base.values.end() ||
                                   before->second != *actual.value
                             : before != base.values.end())
                return false;
        }
    }
    return true;
}

bool AtomicJournal::Snapshot::verifiesNamespaceTransition(
    const Snapshot& base,
    std::string_view prefix,
    std::span<const Mutation> expected
) const noexcept
{
    if (prefix.empty())
        return false;
    if (this == &base)
        return expected.empty();
    if (base.revision == std::numeric_limits<std::uint64_t>::max() ||
        revision != base.revision + 1 ||
        m_predecessor.lock().get() != &base ||
        m_identity.lock().get() != this)
        return false;
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        const auto& mutation = expected[i];
        if (!mutation.key.starts_with(prefix) ||
            (i && !(expected[i - 1].key < mutation.key)))
            return false;
        const auto value = values.find(mutation.key);
        if (mutation.value ? value == values.end() ||
                                 value->second != *mutation.value
                           : value != values.end())
            return false;
    }
    for (const auto& actual : m_writes)
    {
        if (!actual.key.starts_with(prefix))
            continue;
        const auto planned = std::lower_bound(
            expected.begin(),
            expected.end(),
            actual.key,
            [](const auto& mutation, const auto& key)
            { return mutation.key < key; }
        );
        if (planned != expected.end() && planned->key == actual.key)
        {
            if (actual.value != planned->value)
                return false;
        }
        else
        {
            const auto before = base.values.find(actual.key);
            if (actual.value ? before == base.values.end() ||
                                   before->second != *actual.value
                             : before != base.values.end())
                return false;
        }
    }
    return true;
}

AtomicJournal::AtomicJournal(
    boost::asio::any_io_executor executor, Config config
)
    : m_state(std::make_shared<State>(
          std::move(executor), std::move(config)
      ))
{
    m_state->writer = std::thread([state = m_state] { state->run(); }
    );
}

AtomicJournal::~AtomicJournal() noexcept
{
    stop();
    std::lock_guard gate(m_state->joinMutex);
    if (m_state->writer.joinable())
        m_state->writer.join();
}

std::shared_ptr<const AtomicJournal::Snapshot>
AtomicJournal::snapshot() const noexcept
{
    return m_state->published.load(std::memory_order_acquire);
}

bool AtomicJournal::commit(
    std::uint64_t expectedRevision,
    std::vector<Mutation> mutations,
    Completion completion
)
{
    const auto state = m_state;
    std::size_t charge = sizeof(State::Job), encoded = 4;
    bool valid = completion && !mutations.empty() &&
                 mutations.size() <= 65536;
    const auto add = [](std::size_t& count,
                        std::size_t amount,
                        std::size_t maximum)
    {
        if (count > maximum || amount > maximum - count)
            return false;
        count += amount;
        return true;
    };
    valid = valid &&
            mutations.capacity() <=
                state->config.maxPendingBytes / sizeof(Mutation) &&
            add(charge,
                mutations.capacity() * sizeof(Mutation),
                state->config.maxPendingBytes);
    std::set<std::string_view> seen;
    try
    {
        for (const auto& mutation : mutations)
        {
            if (!valid)
                break;
            valid = !mutation.key.empty() &&
                    mutation.key.size() <= 256 &&
                    seen.insert(mutation.key).second &&
                    add(encoded,
                        9 + mutation.key.size(),
                        state->config.maxRecordBytes) &&
                    (!mutation.value ||
                     add(encoded,
                         mutation.value->size(),
                         state->config.maxRecordBytes)) &&
                    add(charge,
                        mutation.key.capacity(),
                        state->config.maxPendingBytes) &&
                    (!mutation.value ||
                     add(charge,
                         mutation.value->capacity(),
                         state->config.maxPendingBytes));
        }
        valid = valid && add(charge,
                             encoded + frameHeaderBytes,
                             state->config.maxPendingBytes);
    }
    catch (...)
    {
        valid = false;
    }
    // An allocation failure must release callback captures only after
    // the gate: their last snapshot reader may reenter reclamation.
    State::Job job{
        expectedRevision,
        std::move(mutations),
        std::move(completion),
        charge};
    std::lock_guard gate(state->mutex);
    if (!valid || !state->counts.accepting || state->stopping ||
        state->counts.pending >= state->config.maxPending ||
        charge > state->config.maxPendingBytes -
                     state->counts.pendingBytes)
    {
        ++state->counts.rejected;
        return false;
    }
    try
    {
        state->queue.push_back(std::move(job));
        if (state->config.observeTimings)
            state->queue.back().queuedAt = TimingClock::now();
    }
    catch (...)
    {
        ++state->counts.rejected;
        return false;
    }
    ++state->counts.pending;
    state->counts.pendingBytes += charge;
    state->wake.notify_one();
    return true;
}

void AtomicJournal::stop() noexcept
{
    const auto state = m_state;
    std::lock_guard gate(state->mutex);
    state->counts.accepting = false;
    state->stopping = true;
    state->reclamation->accepting = false;
    state->wake.notify_one();
}

AtomicJournal::Stats AtomicJournal::stats() const noexcept
{
    std::lock_guard gate(m_state->mutex);
    auto result = m_state->counts;
    const auto& reclaim = *m_state->reclamation;
    result.reclaimPending = reclaim.pending;
    result.reclaimBytes = reclaim.pendingBytes;
    result.reclaimPeakPending = reclaim.peakPending;
    result.reclaimPeakBytes = reclaim.peakBytes;
    result.reclaimedSnapshots = reclaim.completed;
    result.reclaimFallbacks = reclaim.fallbacks;
    result.closed = result.writerStopped && !result.pending &&
                    !result.deliveryFailures &&
                    !result.reclaimPending;
    return result;
}
} // namespace arena::persistence
