#include "PhaseTiming.hpp"
extern "C" std::uint64_t day35_store_owner_groups_variant_marker() noexcept
{
    return 0xd350a2d000000001ULL;
}
#include "lobby/ReplayArchiveStore.h"

#include <dirent.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <condition_variable>
#include <cstdio>
#include <deque>
#include <limits>
#include <mutex>
#include <set>
#include <stdexcept>
#include <string_view>
#include <thread>

#include <boost/asio/bind_executor.hpp>
#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>
#include <openssl/sha.h>

namespace service::lobby
{
namespace
{
using Store = ReplayArchiveStore;
constexpr std::size_t maxPackBytes = 1024 * 1024;
constexpr std::size_t maxRecords = 4096;
constexpr std::size_t maxGroups = 64;
struct Fd
{
    /// Unique descriptor ownership; never shared with the caller.
    int value{-1};
    Fd() = default;
    explicit Fd(int descriptor)
        : value(descriptor)
    {
    }
    ~Fd()
    {
        if (value >= 0)
            ::close(value);
    }
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    void reset() noexcept
    {
        if (value >= 0)
            ::close(value);
        value = -1;
    }
};
[[noreturn]] void invalidStore()
{
    throw std::runtime_error(
        "invalid or unavailable replay archive store"
    );
}
/** @brief Prevents stale temporary names colliding after reopen or
 * PID reuse. */
std::string temporaryPrefix()
{
    std::array<unsigned char, 16> random{};
    std::size_t done = 0;
    while (done < random.size())
    {
        const auto count = ::getrandom(
            random.data() + done,
            random.size() - done,
            0
        );
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            invalidStore();
        done += static_cast<std::size_t>(count);
    }
    constexpr char digits[] = "0123456789abcdef";
    std::string prefix(".tmp-");
    for (auto byte : random)
    {
        prefix.push_back(digits[byte >> 4]);
        prefix.push_back(digits[byte & 15]);
    }
    return prefix + "-";
}
bool digestValid(std::string_view digest)
{
    return digest.size() == 64 &&
           std::all_of(
               digest.begin(),
               digest.end(),
               [](char c)
               {
                   return (c >= '0' && c <= '9') ||
                          (c >= 'a' && c <= 'f');
               }
           );
}
std::array<unsigned char, SHA256_DIGEST_LENGTH>
sha(std::string_view bytes)
{
    std::array<unsigned char, SHA256_DIGEST_LENGTH> hash{};
    if (!::SHA256(
            reinterpret_cast<const unsigned char*>(bytes.data()),
            bytes.size(),
            hash.data()
        ))
        throw std::runtime_error("archive digest unavailable");
    return hash;
}
std::string
hex(const std::array<unsigned char, SHA256_DIGEST_LENGTH>& hash)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string text;
    text.reserve(64);
    for (auto byte : hash)
    {
        text.push_back(digits[byte >> 4]);
        text.push_back(digits[byte & 15]);
    }
    return text;
}
void put32(std::string& data, std::uint32_t value)
{
    for (int shift = 24; shift >= 0; shift -= 8)
        data.push_back(static_cast<char>(value >> shift));
}
void put64(std::string& data, std::uint64_t value)
{
    put32(data, static_cast<std::uint32_t>(value >> 32));
    put32(data, static_cast<std::uint32_t>(value));
}
struct Decoder
{
    /// Unconsumed bounded canonical wire bytes.
    std::string_view bytes;
    std::uint32_t u32()
    {
        if (bytes.size() < 4)
            invalidStore();
        std::uint32_t value = 0;
        for (unsigned char byte : bytes.substr(0, 4))
            value = (value << 8) | byte;
        bytes.remove_prefix(4);
        return value;
    }
    std::uint64_t u64()
    {
        auto high = u32();
        return (std::uint64_t(high) << 32) | u32();
    }
    std::string text(std::size_t length)
    {
        if (length > bytes.size())
            invalidStore();
        std::string value(bytes.substr(0, length));
        bytes.remove_prefix(length);
        return value;
    }
};
bool add(std::size_t& value, std::size_t amount, std::size_t bound)
{
    if (value > bound || amount > bound - value)
        return false;
    value += amount;
    return true;
}
/** @brief Bounds all allocations before canonical encoding or disk
 * admission. */
bool measure(
    const std::vector<Store::Group>& groups,
    std::size_t& wire,
    std::size_t& memory
)
{
    if (groups.empty() || groups.size() > maxGroups ||
        groups.capacity() > 1024 * 1024 / sizeof(Store::Group))
        return false;
    wire = 16 + SHA256_DIGEST_LENGTH;
    memory = sizeof(Store::Pack) +
             groups.capacity() * sizeof(Store::Group);
    std::size_t records = 0;
    std::set<std::pair<std::uint64_t, std::uint64_t>> identities;
    std::set<std::string_view> keys;
    for (const auto& group : groups)
    {
        if (!group.room || !group.incarnation || !group.firstTick ||
            group.lastTick < group.firstTick ||
            group.lastTick - group.firstTick >= maxRecords ||
            group.records.size() !=
                group.lastTick - group.firstTick + 1 ||
            !identities.emplace(group.room, group.incarnation)
                 .second ||
            !add(records, group.records.size(), maxRecords) ||
            group.records.capacity() >
                1024 * 1024 / sizeof(Store::Record) ||
            !add(
                memory,
                group.records.capacity() * sizeof(Store::Record),
                256 * maxPackBytes
            ) ||
            !add(wire, 40, maxPackBytes))
            return false;
        if (group.previous)
        {
            if (!digestValid(group.previous->digest) ||
                group.previous->group >= maxGroups ||
                !add(wire, 68, maxPackBytes) ||
                !add(
                    memory,
                    group.previous->digest.capacity(),
                    256 * maxPackBytes
                ))
                return false;
        }
        for (std::size_t index = 0; index < group.records.size();
             ++index)
        {
            const auto& record = group.records[index];
            if (record.tick != group.firstTick + index ||
                record.key.empty() || record.key.size() > 256 ||
                !keys.insert(record.key).second ||
                !add(wire, 16, maxPackBytes) ||
                !add(wire, record.key.size(), maxPackBytes) ||
                !add(wire, record.value.size(), maxPackBytes) ||
                !add(
                    memory,
                    record.key.capacity(),
                    256 * maxPackBytes
                ) ||
                !add(
                    memory,
                    record.value.capacity(),
                    256 * maxPackBytes
                ))
                return false;
        }
    }
    return true;
}
std::string encode(Store::Pack& pack, std::size_t size)
{
    std::string bytes("ARRPACK1");
    bytes.reserve(size);
    put32(bytes, 1);
    put32(bytes, static_cast<std::uint32_t>(pack.groups.size()));
    for (const auto& group : pack.groups)
    {
        put64(bytes, group.room);
        put64(bytes, group.incarnation);
        put64(bytes, group.firstTick);
        put64(bytes, group.lastTick);
        put32(bytes, group.previous ? 1 : 0);
        if (group.previous)
        {
            bytes += group.previous->digest;
            put32(bytes, group.previous->group);
        }
        put32(
            bytes,
            static_cast<std::uint32_t>(group.records.size())
        );
        for (const auto& record : group.records)
        {
            put64(bytes, record.tick);
            put32(
                bytes,
                static_cast<std::uint32_t>(record.key.size())
            );
            put32(
                bytes,
                static_cast<std::uint32_t>(record.value.size())
            );
            bytes += record.key;
            bytes += record.value;
        }
    }
    const auto hash = sha(bytes);
    pack.digest = hex(hash);
    bytes.append(
        reinterpret_cast<const char*>(hash.data()),
        hash.size()
    );
    return bytes;
}
std::shared_ptr<const Store::Pack>
decode(std::string_view bytes, std::string_view digest)
{
    if (bytes.size() < 48 || bytes.size() > maxPackBytes ||
        bytes.substr(0, 8) != "ARRPACK1")
        invalidStore();
    const auto body = bytes.substr(
        0,
        bytes.size() - SHA256_DIGEST_LENGTH
    );
    const auto hash = sha(body);
    if (hex(hash) != digest ||
        bytes.substr(body.size()) !=
            std::string_view(
                reinterpret_cast<const char*>(hash.data()),
                hash.size()
            ))
        invalidStore();
    Decoder input{body.substr(8)};
    if (input.u32() != 1)
        invalidStore();
    const auto count = input.u32();
    if (!count || count > maxGroups)
        invalidStore();
    auto pack = std::make_shared<Store::Pack>();
    pack->digest = digest;
    pack->groups.reserve(count);
    std::size_t total = 0;
    for (std::uint32_t n = 0; n < count; ++n)
    {
        Store::Group group;
        group.room = input.u64();
        group.incarnation = input.u64();
        group.firstTick = input.u64();
        group.lastTick = input.u64();
        const auto tag = input.u32();
        if (tag > 1)
            invalidStore();
        if (tag)
            group.previous = Store::Reference{
                input.text(64),
                input.u32()
            };
        const auto records = input.u32();
        if (!records || !add(total, records, maxRecords) ||
            records > input.bytes.size() / 17)
            invalidStore();
        group.records.reserve(records);
        for (std::uint32_t r = 0; r < records; ++r)
        {
            Store::Record record;
            record.tick = input.u64();
            const auto keyBytes = input.u32(),
                       valueBytes = input.u32();
            if (!keyBytes || keyBytes > 256 ||
                valueBytes > maxPackBytes)
                invalidStore();
            record.key = input.text(keyBytes);
            record.value = input.text(valueBytes);
            group.records.push_back(std::move(record));
        }
        pack->groups.push_back(std::move(group));
    }
    std::size_t wire = 0, memory = 0;
    if (!input.bytes.empty() ||
        !measure(pack->groups, wire, memory) || wire != bytes.size())
        invalidStore();
    return pack;
}
struct stat inspect(int descriptor)
{
    struct stat info{};
    if (descriptor < 0 || ::fstat(descriptor, &info) ||
        !S_ISREG(info.st_mode) || info.st_nlink != 1 ||
        info.st_uid != ::geteuid() || (info.st_mode & 0077) ||
        info.st_size < 0)
        invalidStore();
    return info;
}
bool syncFile(int descriptor)
{
    while (::fdatasync(descriptor))
        if (errno != EINTR)
            return false;
    return true;
}
bool syncDirectory(int descriptor)
{
    while (::fsync(descriptor))
        if (errno != EINTR)
            return false;
    return true;
}
bool writeAll(int descriptor, std::string_view bytes)
{
    while (!bytes.empty())
    {
        const auto count = ::write(
            descriptor,
            bytes.data(),
            bytes.size()
        );
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            return false;
        bytes.remove_prefix(static_cast<std::size_t>(count));
    }
    return true;
}
std::string readAll(int descriptor)
{
    const auto before = inspect(descriptor);
    if (before.st_size > static_cast<off_t>(maxPackBytes))
        invalidStore();
    std::string bytes(static_cast<std::size_t>(before.st_size), '\0');
    std::size_t offset = 0;
    while (offset < bytes.size())
    {
        const auto count = ::pread(
            descriptor,
            bytes.data() + offset,
            bytes.size() - offset,
            static_cast<off_t>(offset)
        );
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            invalidStore();
        offset += static_cast<std::size_t>(count);
    }
    const auto after = inspect(descriptor);
    if (before.st_size != after.st_size ||
        before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
        before.st_mtim.tv_nsec != after.st_mtim.tv_nsec ||
        before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
        before.st_ctim.tv_nsec != after.st_ctim.tv_nsec)
        invalidStore();
    return bytes;
}
} // namespace
struct ReplayArchiveStore::Identity
{
};
struct ReplayArchiveStore::State : std::enable_shared_from_this<State>
{
    struct Job
    {
        /// Registered before disk admission; only the disk owner
        /// cancels it.
        boost::asio::steady_timer notification;
        /// Immutable raw write input, or validated read output.
        std::shared_ptr<const Pack> pack;
        /// Exact wire bytes, retained until owner delivery.
        std::string bytes, digest;
        /// Only a fully synced write exposes this privately minted
        /// receipt.
        std::shared_ptr<const Receipt> receipt;
        /// Exactly one public completion is supplied for this job.
        WriteCompletion writeCompletion;
        ReadCompletion readCompletion;
        /// Published after all disk payload mutations have finished.
        std::atomic<bool> ready{false};
        /// Submission and owner handling synchronize through the
        /// state mutex.
        bool accepted{false};
        /// Physical retained memory and worst-case storage
        /// reservation.
        std::size_t charge{0}, reserved{0};
        /// Missing error denotes successful physical completion.
        std::optional<Error> error;
        explicit Job(boost::asio::any_io_executor executor)
            : notification(executor)
        {
        }
    };
    State(boost::asio::any_io_executor executor, Config value)
        : config(std::move(value))
        , strand(boost::asio::make_strand(executor))
        , work(
              boost::asio::make_work_guard(
                  strand.get_inner_executor()
              )
          )
        , identity(std::make_shared<Identity>())
    {
        if (!executor || config.directory.empty() ||
            !config.maxBytes ||
            config.maxBytes > 16ULL * 1024 * 1024 * 1024 ||
            !config.maxFiles || config.maxFiles > 65536 ||
            !config.maxPending || config.maxPending > 64 ||
            config.maxPendingBytes < 256 ||
            config.maxPendingBytes > 256 * maxPackBytes)
            throw std::invalid_argument(
                "invalid replay archive limits"
            );
        const auto path = std::filesystem::absolute(config.directory)
                              .lexically_normal();
        const auto leaf = path.filename();
        if (leaf.empty() || leaf == "." || leaf == "..")
            invalidStore();
        Fd parent(
            ::open(
                path.parent_path().c_str(),
                O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW
            )
        );
        if (parent.value < 0)
            invalidStore();
        if (::mkdirat(parent.value, leaf.c_str(), 0700) &&
            errno != EEXIST)
            invalidStore();
        directory.value = ::openat(
            parent.value,
            leaf.c_str(),
            O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW
        );
        if (!syncDirectory(parent.value))
            invalidStore();
        struct stat info{};
        if (directory.value < 0 || ::fstat(directory.value, &info) ||
            info.st_uid != ::geteuid() || (info.st_mode & 0077))
            invalidStore();
        lock.value = ::openat(
            directory.value,
            ".archive.lock",
            O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK,
            0600
        );
        inspect(lock.value);
        if (::flock(lock.value, LOCK_EX | LOCK_NB))
            invalidStore();
        Fd scan(
            ::openat(
                directory.value,
                ".",
                O_RDONLY | O_DIRECTORY | O_CLOEXEC
            )
        );
        DIR* entries = ::fdopendir(scan.value);
        if (!entries)
            invalidStore();
        scan.value = -1;
        try
        {
            errno = 0;
            while (const auto* entry = ::readdir(entries))
            {
                const std::string_view name(entry->d_name);
                if (name == "." || name == ".." ||
                    name == ".archive.lock")
                    continue;
                const bool pack = name.size() == 69 &&
                                  name.ends_with(".pack") &&
                                  digestValid(name.substr(0, 64));
                const bool temporary = name.starts_with(".tmp-") &&
                                       name.size() <= 96;
                if (!pack && !temporary)
                    invalidStore();
                Fd file(
                    ::openat(
                        directory.value,
                        entry->d_name,
                        O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK
                    )
                );
                const auto item = inspect(file.value);
                if (item.st_size > static_cast<off_t>(maxPackBytes) ||
                    !add(
                        counts.fileBytes,
                        static_cast<std::size_t>(item.st_size),
                        config.maxBytes
                    ) ||
                    !add(counts.files, 1, config.maxFiles))
                    invalidStore();
                errno = 0;
            }
            if (errno)
                invalidStore();
        }
        catch (...)
        {
            ::closedir(entries);
            throw;
        }
        ::closedir(entries);
        if (!syncDirectory(directory.value))
            invalidStore();
    }
    /** @brief Cancels only an existing wait; no disk thread posts new
     * handlers. */
    static void wakeOwner(const std::shared_ptr<Job>& job) noexcept
    {
        job->ready.store(true, std::memory_order_release);
        boost::system::error_code error;
        job->notification.cancel(error);
    }
    std::expected<void, Error> admit(const std::shared_ptr<Job>& job)
    {
        std::lock_guard gate(mutex);
        if (!counts.accepting || stopping)
        {
            ++counts.rejected;
            return std::unexpected(Error::Unavailable);
        }
        if (counts.pending >= config.maxPending ||
            job->charge >
                config.maxPendingBytes - counts.pendingBytes ||
            counts.fileBytes > config.maxBytes ||
            counts.reservedBytes >
                config.maxBytes - counts.fileBytes ||
            job->reserved > config.maxBytes - counts.fileBytes -
                                counts.reservedBytes ||
            (job->reserved &&
             counts.files + counts.reservedFiles >= config.maxFiles))
        {
            ++counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        // Queue storage is acquired before a wait can retain this
        // job. The disk thread cannot observe the provisional entry
        // under this mutex.
        try
        {
            queue.push_back(job);
        }
        catch (...)
        {
            ++counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        try
        {
            job->notification.expires_at(
                std::chrono::steady_clock::time_point::max()
            );
            job->notification.async_wait(
                boost::asio::bind_executor(
                    strand,
                    [self = shared_from_this(),
                     job](const boost::system::error_code&)
                    { self->deliver(job); }
                )
            );
        }
        catch (...)
        {
            queue.pop_back();
            ++counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        // Registration succeeded: all remaining admission operations
        // are nonallocating, and every physical job has its owner
        // notification.
        ++notifications;
        job->accepted = true;
        ++counts.pending;
        counts.pendingBytes += job->charge;
        if (job->reserved)
        {
            counts.reservedBytes += job->reserved;
            ++counts.reservedFiles;
        }
        wake.notify_one();
        return {};
    }
    void deliver(const std::shared_ptr<Job>& job) noexcept
    {
        ::arena::day35_phase::OwnerScope day35OwnerScope{
            ::arena::day35_phase::OwnerGroup::StoreDelivery};
        if (!job->ready.load(std::memory_order_acquire))
        {
            std::lock_guard gate(mutex);
            ++counts.deliveryFailures;
            return;
        }
        bool accepted;
        {
            std::lock_guard gate(mutex);
            accepted = job->accepted;
        }
        if (accepted)
        {
            try
            {
                if (job->writeCompletion)
                    job->writeCompletion(
                        job->error ? WriteResult(
                                         std::unexpected(*job->error)
                                     )
                                   : WriteResult(job->receipt)
                    );
                else
                    job->readCompletion(
                        job->error
                            ? ReadResult(std::unexpected(*job->error))
                            : ReadResult(job->pack)
                    );
            }
            catch (...)
            {
                std::lock_guard gate(mutex);
                ++counts.callbackFailures;
            }
        }
        // Release retained payload before returning its physical
        // memory credit.
        job->writeCompletion = {};
        job->readCompletion = {};
        job->pack.reset();
        job->receipt.reset();
        std::string{}.swap(job->bytes);
        std::string{}.swap(job->digest);
        std::lock_guard gate(mutex);
        if (accepted)
        {
            --counts.pending;
            counts.pendingBytes -= job->charge;
        }
        --notifications;
    }
    void poison() noexcept
    {
        std::lock_guard gate(mutex);
        ++counts.ioFailures;
        counts.poisoned = true;
        counts.accepting = false;
        stopping = true;
    }
    void processRead(Job& job)
    {
        const auto name = job.digest + ".pack";
        Fd file(
            ::openat(
                directory.value,
                name.c_str(),
                O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK
            )
        );
        if (file.value < 0)
        {
            job.error = errno == ENOENT ? Error::NotFound : Error::Io;
            return;
        }
        try
        {
            job.pack = decode(readAll(file.value), job.digest);
        }
        catch (const std::bad_alloc&)
        {
            job.error = Error::Capacity;
            return;
        }
        catch (...)
        {
            job.error = Error::Corrupt;
            poison();
            return;
        }
        std::lock_guard gate(mutex);
        ++counts.read;
    }
    void processWrite(Job& job)
    {
        const auto name = job.pack->digest + ".pack";
        Fd existing(
            ::openat(
                directory.value,
                name.c_str(),
                O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK
            )
        );
        if (existing.value >= 0)
        {
            try
            {
                if (readAll(existing.value) != job.bytes)
                {
                    job.error = Error::Corrupt;
                    poison();
                    return;
                }
            }
            catch (const std::bad_alloc&)
            {
                job.error = Error::Capacity;
                return;
            }
            catch (...)
            {
                job.error = Error::Corrupt;
                poison();
                return;
            }
            if (!syncFile(existing.value) ||
                !syncDirectory(directory.value))
            {
                job.error = Error::OutcomeUnknown;
                poison();
                return;
            }
            job.receipt = std::shared_ptr<const Receipt>(
                new Receipt(identity, job.pack)
            );
            std::lock_guard gate(mutex);
            ++counts.written;
            return;
        }
        if (errno != ENOENT)
        {
            job.error = Error::Io;
            return;
        }
        // Allocate names and receipt before the first mutating
        // syscall.
        const auto temporary = temporaryPrefix() +
                               std::to_string(++sequence);
        auto receipt = std::shared_ptr<const Receipt>(
            new Receipt(identity, job.pack)
        );
        Fd file(
            ::openat(
                directory.value,
                temporary.c_str(),
                O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW |
                    O_NONBLOCK,
                0600
            )
        );
        if (file.value < 0)
        {
            job.error = Error::Io;
            return;
        }
        bool okay = false;
        try
        {
            inspect(file.value);
            okay = writeAll(file.value, job.bytes) &&
                   syncFile(file.value) &&
                   ::renameat2(
                       directory.value,
                       temporary.c_str(),
                       directory.value,
                       name.c_str(),
                       RENAME_NOREPLACE
                   ) == 0 &&
                   syncDirectory(directory.value);
        }
        catch (...)
        {
            okay = false;
        }
        // Keep even partial or uncertain files charged; only a later
        // reconciler may prove them unreachable. Never infer rollback
        // from a failed sync.
        struct stat info{};
        const bool known = ::fstat(file.value, &info) == 0 &&
                           info.st_size >= 0;
        {
            std::lock_guard gate(mutex);
            counts.fileBytes += known ? static_cast<std::size_t>(
                                            info.st_size
                                        )
                                      : job.reserved;
            ++counts.files;
            counts.reservedBytes -= job.reserved;
            --counts.reservedFiles;
            job.reserved = 0;
        }
        if (!okay)
        {
            job.error = Error::OutcomeUnknown;
            poison();
            return;
        }
        job.receipt = std::move(receipt);
        std::lock_guard gate(mutex);
        ++counts.written;
    }
    void run() noexcept
    {
        for (;;)
        {
            std::shared_ptr<Job> job;
            {
                std::unique_lock gate(mutex);
                wake.wait(
                    gate,
                    [&] { return stopping || !queue.empty(); }
                );
                if (queue.empty())
                {
                    if (stopping)
                        break;
                    continue;
                }
                job = std::move(queue.front());
                queue.pop_front();
                if (counts.poisoned)
                    job->error = Error::Unavailable;
            }
            if (!job->error)
            {
                try
                {
                    if (job->writeCompletion)
                        processWrite(*job);
                    else
                        processRead(*job);
                }
                catch (const std::bad_alloc&)
                {
                    job->error = Error::Capacity;
                }
                catch (...)
                {
                    job->error = Error::Io;
                }
            }
            {
                std::lock_guard gate(mutex);
                if (job->reserved)
                {
                    counts.reservedBytes -= job->reserved;
                    --counts.reservedFiles;
                }
            }
            wakeOwner(job);
            job.reset();
        }
        lock.reset();
        directory.reset();
        {
            std::lock_guard gate(mutex);
            counts.writerStopped = true;
        }
        work.reset();
    }
    /// Limits are immutable after the directory inventory is
    /// validated.
    const Config config;
    /// Serial user deliveries, independent of the single disk
    /// mutation thread.
    boost::asio::strand<boost::asio::any_io_executor> strand;
    /// Keep external completion service alive through physical writer
    /// shutdown.
    boost::asio::executor_work_guard<boost::asio::any_io_executor>
        work;
    /// Receipt provenance is unique even after reopening the same
    /// directory.
    const std::shared_ptr<const Identity> identity;
    /// Only the writer uses descriptors after construction; it closes
    /// them last.
    Fd directory, lock;
    /// Admission, accounting, notification loans and stop are
    /// synchronized here.
    mutable std::mutex mutex;
    /// Queue arrival or stop wakes the sole disk thread.
    std::condition_variable wake;
    /// Physical jobs stay charged while on disk or awaiting owner
    /// completion.
    std::deque<std::shared_ptr<Job>> queue;
    /// Every field is read and written under mutex.
    Stats counts;
    /// Includes rare registered-but-rejected notifications through
    /// delivery.
    std::size_t notifications{0};
    /// Unique local temporary names; stale same-PID names fail
    /// safely.
    std::uint64_t sequence{0};
    /// Terminal admission fence, draining rather than cancelling
    /// physical work.
    bool stopping{false};
    /// The wrapper always joins, preventing last State destruction on
    /// the writer.
    std::thread writer;
};
ReplayArchiveStore::Receipt::Receipt(
    std::shared_ptr<const Identity> identity,
    std::shared_ptr<const Pack> pack
)
    : m_identity(std::move(identity))
    , m_pack(std::move(pack))
{
}
const ReplayArchiveStore::Pack&
ReplayArchiveStore::Receipt::pack() const noexcept
{
    return *m_pack;
}
ReplayArchiveStore::ReplayArchiveStore(
    boost::asio::any_io_executor executor, Config config
)
    : m_state(
          std::make_shared<State>(
              std::move(executor), std::move(config)
          )
      )
{
    m_state->writer = std::thread([state = m_state]
                                  { state->run(); });
}
ReplayArchiveStore::~ReplayArchiveStore() noexcept
{
    stop();
    if (m_state->writer.joinable())
        m_state->writer.join();
}
std::expected<void, ReplayArchiveStore::Error>
ReplayArchiveStore::write(
    std::vector<Group> groups, WriteCompletion completion
)
{
    try
    {
        std::size_t wire = 0, memory = 0;
        if (!completion || !measure(groups, wire, memory))
        {
            std::lock_guard gate(m_state->mutex);
            ++m_state->counts.rejected;
            return std::unexpected(Error::Invalid);
        }
        auto job = std::make_shared<State::Job>(m_state->strand);
        auto pack = std::make_shared<Pack>();
        pack->groups = std::move(groups);
        job->bytes = encode(*pack, wire);
        job->pack = std::move(pack);
        job->writeCompletion = std::move(completion);
        job->reserved = wire;
        job->charge = sizeof(State::Job) + sizeof(Receipt) + memory +
                      job->bytes.capacity() + 2048;
        return m_state->admit(job);
    }
    catch (...)
    {
        std::lock_guard gate(m_state->mutex);
        ++m_state->counts.rejected;
        return std::unexpected(Error::Capacity);
    }
}
std::expected<void, ReplayArchiveStore::Error>
ReplayArchiveStore::read(
    std::string digest, ReadCompletion completion
)
{
    try
    {
        if (!completion || !digestValid(digest))
        {
            std::lock_guard gate(m_state->mutex);
            ++m_state->counts.rejected;
            return std::unexpected(Error::Invalid);
        }
        auto job = std::make_shared<State::Job>(m_state->strand);
        job->digest = std::move(digest);
        job->readCompletion = std::move(completion);
        // The raw file, decoded strings and bounded record metadata
        // may coexist.
        job->charge = sizeof(State::Job) + 4 * maxPackBytes +
                      job->digest.capacity() + 2048;
        return m_state->admit(job);
    }
    catch (...)
    {
        std::lock_guard gate(m_state->mutex);
        ++m_state->counts.rejected;
        return std::unexpected(Error::Capacity);
    }
}
bool ReplayArchiveStore::owns(const Receipt& receipt) const noexcept
{
    std::lock_guard gate(m_state->mutex);
    return receipt.m_identity == m_state->identity &&
           m_state->counts.accepting && !m_state->stopping &&
           !m_state->counts.poisoned &&
           !m_state->counts.writerStopped;
}
void ReplayArchiveStore::stop() noexcept
{
    std::lock_guard gate(m_state->mutex);
    m_state->counts.accepting = false;
    m_state->stopping = true;
    m_state->wake.notify_one();
}
ReplayArchiveStore::Stats ReplayArchiveStore::stats() const noexcept
{
    std::lock_guard gate(m_state->mutex);
    auto result = m_state->counts;
    result.closed = result.writerStopped && !result.pending &&
                    !m_state->notifications &&
                    !result.deliveryFailures;
    return result;
}
} // namespace service::lobby