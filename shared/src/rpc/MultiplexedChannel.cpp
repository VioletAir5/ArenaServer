#include "rpc/MultiplexedChannel.h"
#include "runtime/TimerCancellation.h"

#include <algorithm>
#include <array>
#include <cstring>
#include <mutex>
#include <new>
#include <optional>
#include <span>
#include <stdexcept>
#include <utility>
#include <vector>

#include <boost/asio/bind_executor.hpp>
#include <boost/asio/error.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>

#include "MultiplexFrame.h"
#include "security/SecureErase.h"

namespace arena::internal_rpc
{
namespace
{
using Tcp = boost::asio::ip::tcp;
using Error = boost::system::error_code;
using Clock = std::chrono::steady_clock;
constexpr auto noDeadline = Clock::time_point::max();
constexpr std::size_t maxWriteBuffers = 16, maxWriteBytes = 64 * 1024;
constexpr std::size_t maxReadBytes = 16 * 1024, maxReadFrames = 16;
using arena::security::eraseSecret;
using boost::system::errc::make_error_code;
using detail::multiplexHeaderBytes;

void releaseBytes(std::string& value) noexcept
{
    eraseSecret(value);
    std::string{}.swap(value);
}
} // namespace

struct MultiplexedChannel::State : std::enable_shared_from_this<State>
{
    State(
        Tcp::socket peer,
        std::optional<Owner> owner,
        MultiplexSide role,
        Limits caps,
        Receive frame,
        Closed done
    )
        : socket(std::move(peer))
        , strand(
              owner ? std::move(*owner)
                    : boost::asio::make_strand(socket.get_executor())
          )
        , watchdog(strand)
        , side(role)
        , limits(caps)
        , receive(std::move(frame))
        , closed(std::move(done))
    {
        if ((side != MultiplexSide::Client &&
             side != MultiplexSide::Server) ||
            !receive || !closed || !limits.maxPayloadBytes ||
            limits.maxPayloadBytes > 256 * 1024 ||
            !limits.maxQueuedFrames ||
            limits.maxQueuedFrames >
                MultiplexedChannel::maximumQueuedFrames ||
            limits.maxQueuedBytes < multiplexHeaderBytes ||
            limits.maxQueuedBytes > 64 * 1024 * 1024 ||
            limits.readTimeout.count() < 0 ||
            limits.readTimeout.count() > 1000 ||
            limits.writeTimeout.count() < 0 ||
            limits.writeTimeout.count() > 1000 || !socket.is_open() ||
            !socket.local_endpoint().address().is_loopback() ||
            !socket.remote_endpoint().address().is_loopback())
            throw std::invalid_argument(
                "invalid multiplexed RPC channel"
            );
        socket.set_option(Tcp::no_delay(true));
        outbox.resize(limits.maxQueuedFrames);
    }

    ~State()
    {
        releaseBytes(body);
        eraseSecret(std::span(readScratch));
        for (auto& frame : outbox)
            frame.release();
    }

    void start()
    {
        std::lock_guard lock(mutex);
        if (started || closing)
            return;
        postPumpLocked();
        started = true;
    }

    std::expected<void, MultiplexSendError> send(
        MultiplexFrameKind kind,
        std::uint64_t callId,
        std::string_view payload,
        std::shared_ptr<const void> physicalLifetime
    )
    {
        std::lock_guard lock(mutex);
        if (!started || closing)
            return std::unexpected(MultiplexSendError::Unavailable);
        if (!detail::validMultiplexSend(
                side,
                kind,
                callId,
                payload.size(),
                limits.maxPayloadBytes,
                limits.admissionNotices
            ))
            return std::unexpected(MultiplexSendError::Invalid);
        const auto bytes = multiplexHeaderBytes + payload.size();
        if (frameCount == outbox.size() ||
            bytes > limits.maxQueuedBytes - frameBytes)
            return std::unexpected(MultiplexSendError::Capacity);
        // The pump already posted here cannot enter until admission
        // releases the mutex. On an allocation failure it finds no
        // extra frame.
        try
        {
            if (!writing)
                postPumpLocked();
            auto& frame = outbox
                [(firstFrame + frameCount) % outbox.size()];
            frame.storage = std::make_unique_for_overwrite<char[]>(
                bytes
            );
            frame.bytes = bytes;
            detail::encodeMultiplexHeader(
                std::span<char, multiplexHeaderBytes>(
                    frame.storage.get(),
                    multiplexHeaderBytes
                ),
                kind,
                callId,
                payload.size()
            );
            if (!payload.empty())
                std::memcpy(
                    frame.storage.get() + multiplexHeaderBytes,
                    payload.data(),
                    payload.size()
                );
            frame.loan = std::move(physicalLifetime);
            ++frameCount;
            frameBytes += bytes;
        }
        catch (const std::bad_alloc&)
        {
            return std::unexpected(MultiplexSendError::Capacity);
        }
        return {};
    }

    void stop() noexcept
    {
        std::lock_guard lock(mutex);
        closeLocked(boost::asio::error::operation_aborted);
    }

    Stats stats() const noexcept
    {
        std::lock_guard lock(mutex);
        return {frameCount, frameBytes, started && !closing, stopped};
    }

private:
    void postPumpLocked()
    {
        if (pumpPosted)
            return;
        boost::asio::post(
            strand,
            [self = shared_from_this()] { self->pump(); }
        );
        pumpPosted = true;
    }

    void pump()
    {
        {
            std::lock_guard lock(mutex);
            pumpPosted = false;
            if (!closing && !readStarted)
            {
                readStarted = true;
                readLocked();
            }
            if (!closing && !writing && frameCount)
                writeLocked();
        }
        drainRead();
    }

    void readLocked()
    {
        if (closing || reading || readBegin != readEnd)
            return;
        readBegin = readEnd = 0;
        try
        {
            socket.async_read_some(
                boost::asio::buffer(readScratch),
                boost::asio::bind_executor(
                    strand,
                    [self = shared_from_this(
                     )](Error error, std::size_t count)
                    { self->readDone(error, count); }
                )
            );
            reading = true;
        }
        catch (...)
        {
            closeLocked(
                make_error_code(boost::system::errc::no_buffer_space)
            );
        }
    }

    void readDone(Error error, std::size_t count)
    {
        {
            std::lock_guard lock(mutex);
            reading = false;
            if (!closing)
            {
                if (error || !count)
                    closeLocked(
                        error ? error : Error(boost::asio::error::eof)
                    );
                else if (count > readScratch.size())
                    closeLocked(
                        make_error_code(boost::system::errc::io_error)
                    );
                else
                {
                    readObserved = Clock::now();
                    if (readDue != noDeadline &&
                        readObserved >= readDue)
                        closeLocked(boost::asio::error::timed_out);
                    else
                    {
                        readBegin = 0;
                        readEnd = count;
                    }
                }
            }
        }
        drainRead();
    }

    void drainRead()
    {
        {
            std::lock_guard lock(mutex);
            if (readDraining)
                return;
            readDraining = true;
        }
        for (std::size_t delivered = 0; delivered < maxReadFrames;
             ++delivered)
        {
            std::optional<MultiplexFrame> next;
            {
                std::lock_guard lock(mutex);
                if (closing || readBegin == readEnd)
                    break;
                consumeLocked(next);
            }
            if (!next)
                break;
            try
            {
                receive(std::move(*next));
            }
            catch (...)
            {
                std::lock_guard lock(mutex);
                closeLocked(
                    make_error_code(boost::system::errc::io_error)
                );
            }
        }
        {
            std::lock_guard lock(mutex);
            readDraining = false;
            if (!closing)
            {
                if (readBegin != readEnd)
                {
                    try
                    {
                        // One shared pump bounds buffered receive
                        // continuations and gives timers/writers a
                        // turn.
                        postPumpLocked();
                    }
                    catch (...)
                    {
                        closeLocked(make_error_code(
                            boost::system::errc::no_buffer_space
                        ));
                    }
                }
                else if (readDue != noDeadline && Clock::now() >= readDue)
                    closeLocked(boost::asio::error::timed_out);
                else
                    readLocked();
                watchLocked();
            }
        }
        finishClose();
    }

    bool checkReadDeadlineLocked() noexcept
    {
        if (!limits.readTimeout.count())
            return true;
        // A buffered suffix keeps the time when its bytes arrived,
        // including when a fair receive continuation runs later.
        if (readDue == noDeadline)
            readDue = readObserved + limits.readTimeout;
        else if (readObserved >= readDue)
        {
            closeLocked(boost::asio::error::timed_out);
            return false;
        }
        return true;
    }

    void consumeLocked(std::optional<MultiplexFrame>& next)
    {
        while (readBegin != readEnd)
        {
            if (!checkReadDeadlineLocked())
                return;
            const auto expected = currentHeader ? body.size()
                                                : prefix.size();
            const auto count = std::min(
                expected - readOffset,
                readEnd - readBegin
            );
            auto* target = currentHeader ? body.data()
                                         : prefix.data();
            std::memcpy(
                target + readOffset,
                readScratch.data() + readBegin,
                count
            );
            eraseSecret(
                std::span(readScratch.data() + readBegin, count)
            );
            readBegin += count;
            readOffset += count;
            if (readOffset != expected)
                return;
            readOffset = 0;
            if (!currentHeader)
            {
                currentHeader = detail::decodeMultiplexHeader(
                    prefix,
                    side,
                    limits.maxPayloadBytes,
                    limits.admissionNotices
                );
                if (!currentHeader)
                    return closeLocked(make_error_code(
                        boost::system::errc::protocol_error
                    ));
                if (currentHeader->payloadBytes)
                {
                    try
                    {
                        body = std::string(
                            currentHeader->payloadBytes,
                            '\0'
                        );
                    }
                    catch (const std::bad_alloc&)
                    {
                        return closeLocked(make_error_code(
                            boost::system::errc::no_buffer_space
                        ));
                    }
                    continue;
                }
            }
            next.emplace(MultiplexFrame{
                currentHeader->kind,
                currentHeader->callId,
                std::move(body)});
            body = {};
            currentHeader.reset();
            readDue = noDeadline;
            return;
        }
    }

    void writeLocked()
    {
        const auto now = Clock::now();
        std::size_t buffers = 0;
        writeBytes = 0;
        for (std::size_t i = 0;
             i < frameCount && buffers < writeBuffers.size();
             ++i)
        {
            auto& frame = outbox[(firstFrame + i) % outbox.size()];
            const auto offset = i ? 0 : writeOffset;
            const auto remaining = frame.bytes - offset;
            const auto available = maxWriteBytes - writeBytes;
            // Only an oversized head is split. Later frames remain
            // FIFO and enter a batch only when their remainder fits.
            if (i && remaining > available)
                break;
            const auto bytes = std::min(remaining, available);
            writeBuffers[buffers++] = boost::asio::buffer(
                frame.storage.get() + offset,
                bytes
            );
            writeBytes += bytes;
            // Every selected buffer is active in this operation,
            // even if a partial completion stops in an earlier one.
            // Its first-active deadline must survive later batches.
            if (limits.writeTimeout.count() &&
                frame.writeDue == noDeadline)
                frame.writeDue = now + limits.writeTimeout;
            if (bytes != remaining || writeBytes == maxWriteBytes)
                break;
        }
        writeDue = outbox[firstFrame].writeDue;
        try
        {
            socket.async_write_some(
                std::span<const boost::asio::const_buffer>(
                    writeBuffers.data(),
                    buffers
                ),
                boost::asio::bind_executor(
                    strand,
                    [self = shared_from_this(
                     )](Error error, std::size_t count)
                    { self->writeDone(error, count); }
                )
            );
            writing = true;
            watchLocked();
        }
        catch (...)
        {
            closeLocked(
                make_error_code(boost::system::errc::no_buffer_space)
            );
        }
    }

    void writeDone(Error error, std::size_t count)
    {
        std::array<std::shared_ptr<const void>, maxWriteBuffers>
            retired;
        std::size_t retiredCount = 0;
        {
            std::lock_guard lock(mutex);
            writing = false;
            const auto activeBytes = std::exchange(writeBytes, 0);
            writeBuffers.fill({});
            if (closing || error || !count || count > activeBytes)
            {
                if (!closing)
                    closeLocked(
                        error ? error
                              : make_error_code(
                                    boost::system::errc::io_error
                                )
                    );
            }
            else if (writeDue != noDeadline && Clock::now() >= writeDue)
                closeLocked(boost::asio::error::timed_out);
            else
            {
                while (count)
                {
                    const auto remaining = outbox[firstFrame].bytes -
                                           writeOffset;
                    if (count < remaining)
                    {
                        writeOffset += count;
                        break;
                    }
                    count -= remaining;
                    retired[retiredCount++] = popLocked();
                }
                if (frameCount)
                    writeLocked();
            }
        }
        // Loan destructors can reenter admission and stats. The
        // socket operation and its buffer descriptors are retired
        // before any physical credit is released outside the lock.
        for (auto& loan : retired)
            loan.reset();
        finishClose();
    }

    std::shared_ptr<const void> popLocked() noexcept
    {
        auto& frame = outbox[firstFrame];
        frameBytes -= frame.bytes;
        frame.release();
        firstFrame = (firstFrame + 1) % outbox.size();
        --frameCount;
        writeOffset = 0;
        writeDue = noDeadline;
        return std::move(frame.loan);
    }

    /** @brief Maintains one watchdog even when many short frames
     * complete before its first deadline.
     */
    void watchLocked() noexcept
    {
        const auto due = std::min(readDue, writeDue);
        if (closing || due == noDeadline)
            return;
        if (watchPending)
        {
            // The canceled callback re-arms on its own strand.
            // Later deadlines can reuse the earlier wake.
            if (due < watchDue)
            {
                Error ignored;
                arena::runtime::cancelTimer(watchdog, ignored);
            }
            return;
        }
        try
        {
            watchdog.expires_at(due);
            watchdog.async_wait([self = shared_from_this()](
                                    Error error
                                ) { self->watchDone(error); });
            watchDue = due;
            watchPending = true;
        }
        catch (...)
        {
            closeLocked(
                make_error_code(boost::system::errc::no_buffer_space)
            );
        }
    }

    void watchDone(Error error)
    {
        {
            std::lock_guard lock(mutex);
            watchPending = false;
            if (!closing)
            {
                const auto due = std::min(readDue, writeDue);
                if (due != noDeadline && Clock::now() >= due)
                    closeLocked(boost::asio::error::timed_out);
                else if (error && error != boost::asio::error::operation_aborted)
                    closeLocked(error);
                else
                    watchLocked();
            }
        }
        finishClose();
    }

    void closeLocked(Error error) noexcept
    {
        if (closing)
            return;
        closing = true;
        closeReason = error;
        // The mutex serializes raw member calls. Composed async_read
        // or async_write would issue further member calls outside
        // this lock.
        Error ignored;
        socket.close(ignored);
        if (watchPending)
            arena::runtime::cancelTimer(watchdog, ignored);
        // finishClose releases discarded buffers and loans outside
        // the mutex, after the active write has physically retired.
        if (!started)
            stopped = true;
    }

    void finishClose() noexcept
    {
        std::vector<Outbound> discarded;
        Closed callback;
        Receive releasedReceive;
        Error error;
        {
            std::lock_guard lock(mutex);
            if (!closing || !closed || reading || writing ||
                readDraining || pumpPosted || watchPending)
                return;
            releaseBytes(body);
            eraseSecret(std::span(readScratch));
            readBegin = readEnd = 0;
            discarded.swap(outbox);
            callback = std::move(closed);
            releasedReceive = std::move(receive);
            error = closeReason;
        }
        for (auto& frame : discarded)
            frame.release();
        {
            std::lock_guard lock(mutex);
            frameBytes = 0;
            frameCount = 0;
        }
        discarded.clear();
        releasedReceive = {};
        try
        {
            callback(error);
        }
        catch (...)
        {
            // Closure is terminal. A handler cannot restart the
            // channel.
        }
        callback = {};
        std::lock_guard lock(mutex);
        stopped = true;
    }

    Tcp::socket socket;
    Owner strand;
    boost::asio::steady_timer watchdog;
    const MultiplexSide side;
    const Limits limits;
    Receive receive;
    Closed closed;
    /// Protects output credits and serializes all socket member
    /// calls, including foreign-thread admission and shutdown.
    mutable std::mutex mutex;
    struct Outbound
    {
        /// The allocation's exact byte count is charged until
        /// release.
        std::unique_ptr<char[]> storage;
        std::shared_ptr<const void> loan;
        std::size_t bytes{0};
        Clock::time_point writeDue{noDeadline};

        void release() noexcept
        {
            if (storage)
                eraseSecret(std::span(storage.get(), bytes));
            storage.reset();
            bytes = 0;
            writeDue = noDeadline;
        }
    };
    std::vector<Outbound> outbox;
    std::size_t firstFrame{0}, frameCount{0}, frameBytes{0},
        writeOffset{0}, writeBytes{0};
    std::array<boost::asio::const_buffer, maxWriteBuffers>
        writeBuffers{};
    std::array<char, maxReadBytes> readScratch{};
    std::size_t readBegin{0}, readEnd{0};
    Clock::time_point readObserved{};
    std::array<char, multiplexHeaderBytes> prefix{};
    std::optional<detail::MultiplexHeader> currentHeader;
    std::string body;
    std::size_t readOffset{0};
    Error closeReason;
    Clock::time_point readDue{noDeadline}, writeDue{noDeadline},
        watchDue{noDeadline};
    bool watchPending{false};
    bool started{false}, pumpPosted{false}, readStarted{false},
        reading{false}, readDraining{false}, writing{false},
        closing{false}, stopped{false};
};

MultiplexedChannel::MultiplexedChannel(
    Tcp::socket socket,
    MultiplexSide side,
    Limits limits,
    Receive receive,
    Closed closed
)
    : m_state(std::make_shared<State>(
          std::move(socket),
          std::nullopt,
          side,
          limits,
          std::move(receive),
          std::move(closed)
      ))
{
}
MultiplexedChannel::MultiplexedChannel(
    Owner owner,
    Tcp::socket socket,
    MultiplexSide side,
    Limits limits,
    Receive receive,
    Closed closed
)
    : m_state(std::make_shared<State>(
          std::move(socket),
          std::move(owner),
          side,
          limits,
          std::move(receive),
          std::move(closed)
      ))
{
}
MultiplexedChannel::~MultiplexedChannel() noexcept
{
    stop();
}
void MultiplexedChannel::start()
{
    m_state->start();
}
std::expected<void, MultiplexSendError> MultiplexedChannel::trySend(
    MultiplexFrameKind kind,
    std::uint64_t callId,
    std::string_view payload,
    std::shared_ptr<const void> physicalLifetime
)
{
    return m_state
        ->send(kind, callId, payload, std::move(physicalLifetime));
}
void MultiplexedChannel::stop() noexcept
{
    m_state->stop();
}
MultiplexedChannel::Stats MultiplexedChannel::stats() const noexcept
{
    return m_state->stats();
}
} // namespace arena::internal_rpc
