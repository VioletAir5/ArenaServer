#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/strand.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

#include "rpc/Client.h"

namespace arena::internal_rpc
{
namespace
{
using namespace std::chrono_literals;
using namespace std::string_literals;
using Tcp = boost::asio::ip::tcp;
using Clock = std::chrono::steady_clock;

enum class Mode
{
    Echo,
    Fragmented,
    Silent,
    ShortHeader,
    CloseAfterRead,
    ZeroLength,
    Oversize,
    Malformed,
    WrongId,
    WrongCorrelation,
    UnknownStatus,
    RemoteError,
    AckThenClose,
    AckExtra,
    ReusableEcho,
    ReusableThenLoseSecond
};

struct Peer : std::enable_shared_from_this<Peer>
{
    struct Session : std::enable_shared_from_this<Session>
    {
        Session(
            boost::asio::any_io_executor executor,
            std::weak_ptr<Peer> owner
        )
            : socket(std::move(executor))
            , owner(std::move(owner))
        {
            ++live;
        }
        ~Session()
        {
            --live;
        }
        static inline std::atomic<int> live{0};
        Tcp::socket socket;
        std::weak_ptr<Peer> owner;
        std::array<unsigned char, 4> header{};
        std::string input, output;
        std::size_t offset{0};

        void read()
        {
            boost::asio::async_read(
                socket,
                boost::asio::buffer(header),
                [self = shared_from_this()](auto error, std::size_t)
                {
                    if (error)
                        return;
                    std::uint32_t size = 0;
                    for (const auto byte : self->header)
                        size = (size << 8) | byte;
                    if (!size || size > Client::maxFrame)
                        return;
                    self->input.resize(size);
                    boost::asio::async_read(
                        self->socket,
                        boost::asio::buffer(self->input),
                        [self](auto error, std::size_t)
                        {
                            if (error)
                                return;
                            const auto owner = self->owner.lock();
                            arena::rpc::Request request;
                            if (!owner ||
                                !request.ParseFromString(self->input))
                                return;
                            owner->requests.push_back(request);
                            self->reply(request, owner->mode);
                        }
                    );
                }
            );
        }
        void reply(const arena::rpc::Request& request, Mode mode)
        {
            if (mode == Mode::Silent)
                return;
            const auto peer = owner.lock();
            if (mode == Mode::CloseAfterRead ||
                (mode == Mode::ReusableThenLoseSecond && peer &&
                 peer->requests.size() == 2))
            {
                boost::system::error_code ignored;
                socket.close(ignored);
                return;
            }
            arena::rpc::Response response;
            response.set_request_id(request.request_id());
            response.set_correlation_id(request.correlation_id());
            response.set_payload(request.payload());
            response.set_keep_alive(
                mode == Mode::AckThenClose ||
                mode == Mode::AckExtra ||
                mode == Mode::ReusableEcho ||
                mode == Mode::ReusableThenLoseSecond
            );
            if (mode == Mode::WrongId)
                response.set_request_id(request.request_id() + 1);
            if (mode == Mode::WrongCorrelation)
                response.set_correlation_id("other");
            if (mode == Mode::RemoteError)
            {
                response.set_status(arena::rpc::OVERLOADED);
                response.set_retryable(true);
                response.clear_payload();
            }
            auto body = response.SerializeAsString();
            if (mode == Mode::Malformed)
                body.assign(1, static_cast<char>(0x80));
            if (mode == Mode::UnknownStatus)
            {
                body.push_back(static_cast<char>(0x18));
                body.push_back(static_cast<char>(99));
            }
            auto size = static_cast<std::uint32_t>(body.size());
            if (mode == Mode::ZeroLength)
                size = 0;
            if (mode == Mode::Oversize)
                size = Client::maxFrame + 1;
            output.resize(4);
            for (unsigned i = 0; i != 4; ++i)
                output[i] = static_cast<char>(size >> (24 - 8 * i));
            if (mode == Mode::ShortHeader)
                output.resize(2);
            else
                output += body;
            if (mode == Mode::AckExtra)
                output.push_back('x');
            if (mode == Mode::Fragmented)
                writeFragment();
            else
                boost::asio::async_write(
                    socket,
                    boost::asio::buffer(output),
                    [self = shared_from_this(),
                     mode](auto error, std::size_t)
                    {
                        if (!error &&
                            (mode == Mode::ReusableEcho ||
                             mode == Mode::ReusableThenLoseSecond))
                            self->read();
                        else if (mode != Mode::ShortHeader)
                        {
                            boost::system::error_code ignored;
                            self->socket.close(ignored);
                        }
                    }
                );
        }
        void writeFragment()
        {
            if (offset == output.size())
            {
                boost::system::error_code ignored;
                socket.close(ignored);
                return;
            }
            const auto size = std::min<std::size_t>(
                7,
                output.size() - offset
            );
            boost::asio::async_write(
                socket,
                boost::asio::buffer(output.data() + offset, size),
                [self = shared_from_this(
                 )](auto error, std::size_t size)
                {
                    if (!error)
                    {
                        self->offset += size;
                        self->writeFragment();
                    }
                }
            );
        }
    };

    explicit Peer(boost::asio::io_context& context, Mode mode)
        : executor(boost::asio::make_strand(context))
        , listener(executor)
        , mode(mode)
    {
        listener.open(Tcp::v4());
        listener.bind(
            Tcp::endpoint(boost::asio::ip::address_v4::loopback(), 0)
        );
        listener.listen();
    }
    void accept()
    {
        auto session = std::make_shared<Session>(
            executor,
            weak_from_this()
        );
        listener.async_accept(
            session->socket,
            [weak = weak_from_this(), session](auto error)
            {
                if (const auto self = weak.lock(); self && !error)
                {
                    self->sessions.push_back(session);
                    session->read();
                    self->accept();
                }
            }
        );
    }
    Tcp::endpoint endpoint() const
    {
        return listener.local_endpoint();
    }
    void stop()
    {
        boost::system::error_code ignored;
        listener.close(ignored);
        for (const auto& session : sessions)
            session->socket.close(ignored);
        sessions.clear();
    }
    boost::asio::strand<boost::asio::io_context::executor_type>
        executor;
    Tcp::acceptor listener;
    Mode mode;
    std::vector<std::shared_ptr<Session>> sessions;
    std::vector<arena::rpc::Request> requests;
};

arena::rpc::Request request(std::string payload = "binary\0payload"s)
{
    arena::rpc::Request result;
    result.set_method("storage.echo");
    result.set_payload(std::move(payload));
    result.set_idempotency_key("stable-key");
    result.set_service_token(std::string(32, 's'));
    return result;
}

class RpcClientTest : public testing::Test
{
protected:
    boost::asio::io_context context;
    std::shared_ptr<Peer> peer;
    std::unique_ptr<Client> client;

    void open(
        Mode mode = Mode::Echo,
        std::size_t limit = 128,
        Client::Config configured = {}
    )
    {
        peer = std::make_shared<Peer>(context, mode);
        peer->accept();
        client = std::make_unique<Client>(
            context.get_executor(),
            peer->endpoint(),
            limit,
            nullptr,
            configured
        );
    }
    void pump(std::chrono::milliseconds duration = 15ms)
    {
        context.restart();
        context.run_for(duration);
    }
    template <class Condition> bool until(Condition condition)
    {
        const auto deadline = Clock::now() + 2s;
        while (!condition() && Clock::now() < deadline)
            pump(5ms);
        return condition();
    }
    void TearDown() override
    {
        if (client)
        {
            client->stop();
            client.reset();
        }
        context.restart();
        context.poll();
        if (peer)
        {
            peer->stop();
            peer.reset();
        }
        context.restart();
        context.poll();
        EXPECT_EQ(Peer::Session::live.load(), 0);
    }
};

TEST_F(
    RpcClientTest,
    FragmentedWirePreservesPayloadMetadataAndParentBudget
)
{
    open(Mode::Fragmented);
    std::vector<arena::rpc::Response> replies;
    const std::string binary(8192, '\0');
    Options options;
    options.timeout = 2s;
    options.context = Context{Clock::now() + 500ms, "parent-trace"};
    const auto before =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()
        )
            .count();
    const auto admitted = client->call(
        request(binary),
        options,
        [&](auto response) { replies.push_back(std::move(response)); }
    );
    ASSERT_TRUE(admitted);
    ASSERT_TRUE(until([&] { return replies.size() == 1; }));
    EXPECT_EQ(replies[0].status(), arena::rpc::OK);
    EXPECT_EQ(replies[0].payload(), binary);
    EXPECT_EQ(replies[0].correlation_id(), "parent-trace");
    EXPECT_FALSE(replies[0].retryable());
    ASSERT_EQ(peer->requests.size(), 1);
    const auto& observed = peer->requests[0];
    EXPECT_NE(observed.request_id(), 0);
    EXPECT_EQ(observed.request_id(), replies[0].request_id());
    EXPECT_EQ(observed.idempotency_key(), "stable-key");
    EXPECT_EQ(observed.service_token(), std::string(32, 's'));
    EXPECT_GE(
        observed.deadline_unix_ms(),
        static_cast<std::uint64_t>(before)
    );
    EXPECT_LE(
        observed.deadline_unix_ms(),
        static_cast<std::uint64_t>(before + 550)
    );
    EXPECT_EQ(client->inflight(), 0);
    admitted->cancel();
    pump();
    EXPECT_EQ(replies.size(), 1);
}

TEST_F(
    RpcClientTest, AdmissionRejectsOverloadWithoutPostingCallbackQueue
)
{
    open(Mode::Silent, 1);
    int callbacks = 0;
    const auto first = client->call(
        request(),
        Options{},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(response.status(), arena::rpc::CANCELLED);
        }
    );
    ASSERT_TRUE(first);
    for (int i = 0; i != 1000; ++i)
    {
        const auto rejected = client->call(
            request(),
            Options{},
            [&](auto) { ++callbacks; }
        );
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), arena::rpc::OVERLOADED);
    }
    EXPECT_EQ(client->inflight(), 1);
    EXPECT_EQ(callbacks, 0);
    first->cancel();
    ASSERT_TRUE(until([&] { return callbacks == 1; }));
    EXPECT_EQ(peer->requests.size(), 0);
    EXPECT_EQ(client->inflight(), 0);
}

TEST_F(
    RpcClientTest,
    ThousandExpiredParentsNeverOpenSocketOrRetainCallback
)
{
    open();
    int callbacks = 0;
    Options options;
    options.context = Context{Clock::now() - 1ms, "expired"};
    for (int i = 0; i != 1000; ++i)
    {
        const auto rejected = client->call(
            request(),
            options,
            [&](auto) { ++callbacks; }
        );
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), arena::rpc::DEADLINE_EXCEEDED);
    }
    pump();
    EXPECT_EQ(client->inflight(), 0);
    EXPECT_EQ(peer->requests.size(), 0);
    EXPECT_EQ(callbacks, 0);
}

TEST_F(
    RpcClientTest, DeadlineIncludesExecutorQueueAndPartialResponseRead
)
{
    open(Mode::ShortHeader);
    int callbacks = 0;
    auto queued = client->call(
        request(),
        Options{1ms, {}},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(
                response.status(),
                arena::rpc::DEADLINE_EXCEEDED
            );
        }
    );
    ASSERT_TRUE(queued);
    std::this_thread::sleep_for(5ms);
    ASSERT_TRUE(until([&] { return callbacks == 1; }));
    EXPECT_TRUE(peer->requests.empty());
    auto reading = client->call(
        request(),
        Options{50ms, {}},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(
                response.status(),
                arena::rpc::DEADLINE_EXCEEDED
            );
            EXPECT_FALSE(response.retryable());
        }
    );
    ASSERT_TRUE(reading);
    ASSERT_TRUE(until([&] { return callbacks == 2; }));
    EXPECT_EQ(peer->requests.size(), 1);
    EXPECT_EQ(client->inflight(), 0);
}

TEST_F(RpcClientTest, ConcurrentCancellationCoalescesAndCompletesOnce)
{
    open(Mode::Silent);
    int callbacks = 0;
    auto accepted = client->call(
        request(),
        Options{},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(response.status(), arena::rpc::CANCELLED);
        }
    );
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(until([&] { return peer->requests.size() == 1; }));
    std::vector<std::thread> threads;
    for (int i = 0; i != 8; ++i)
        threads.emplace_back(
            [handle = *accepted]
            {
                for (int n = 0; n != 1000; ++n)
                    handle.cancel();
            }
        );
    for (auto& thread : threads)
        thread.join();
    ASSERT_TRUE(until([&] { return callbacks == 1; }));
    pump(60ms);
    EXPECT_EQ(callbacks, 1);
    EXPECT_EQ(client->inflight(), 0);
}

TEST_F(
    RpcClientTest,
    StopAndDestructionCancelAcceptedCallsWithSafeRetainedHandles
)
{
    open(Mode::Silent, 16);
    std::vector<Call> handles;
    int callbacks = 0;
    for (int i = 0; i != 16; ++i)
    {
        auto accepted = client->call(
            request(),
            Options{},
            [&](auto response)
            {
                ++callbacks;
                EXPECT_EQ(response.status(), arena::rpc::CANCELLED);
            }
        );
        ASSERT_TRUE(accepted);
        handles.push_back(*accepted);
    }
    client->stop();
    auto rejected = client->call(
        request(),
        Options{},
        [](auto) { FAIL(); }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), arena::rpc::UNAVAILABLE);
    client.reset();
    ASSERT_TRUE(until([&] { return callbacks == 16; }));
    for (const auto& handle : handles)
        handle.cancel();
    pump();
    EXPECT_EQ(callbacks, 16);
}

TEST_F(
    RpcClientTest,
    PreconnectFailureIsUnavailableAndPostsendLossIsUnknown
)
{
    open(Mode::CloseAfterRead);
    std::vector<arena::rpc::Response> replies;
    ASSERT_TRUE(client->call(
        request(),
        Options{},
        [&](auto r) { replies.push_back(std::move(r)); }
    ));
    ASSERT_TRUE(until([&] { return replies.size() == 1; }));
    EXPECT_EQ(replies[0].status(), arena::rpc::OUTCOME_UNKNOWN);
    EXPECT_FALSE(replies[0].retryable());
    EXPECT_EQ(peer->requests.size(), 1);
    boost::asio::io_context unused;
    Tcp::acceptor temporary(
        unused,
        Tcp::endpoint(boost::asio::ip::address_v4::loopback(), 0)
    );
    const auto closedEndpoint = temporary.local_endpoint();
    temporary.close();
    Client unavailable(context.get_executor(), closedEndpoint);
    ASSERT_TRUE(unavailable.call(
        request(),
        Options{},
        [&](auto r) { replies.push_back(std::move(r)); }
    ));
    ASSERT_TRUE(until([&] { return replies.size() == 2; }));
    EXPECT_EQ(replies[1].status(), arena::rpc::UNAVAILABLE);
    EXPECT_TRUE(replies[1].retryable());
    EXPECT_EQ(unavailable.inflight(), 0);
}

TEST_F(
    RpcClientTest,
    BoundsProtocolIdentityAndStatusBeforeAcceptingResponse
)
{
    for (const auto mode :
         {Mode::ZeroLength,
          Mode::Oversize,
          Mode::Malformed,
          Mode::WrongId,
          Mode::WrongCorrelation,
          Mode::UnknownStatus})
    {
        open(mode);
        int callbacks = 0;
        auto accepted = client->call(
            request(),
            Options{},
            [&](auto response)
            {
                ++callbacks;
                EXPECT_EQ(response.status(), arena::rpc::INTERNAL);
                EXPECT_FALSE(response.retryable());
            }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(until([&] { return callbacks == 1; }));
        EXPECT_EQ(client->inflight(), 0);
        client->stop();
        client.reset();
        peer->stop();
        peer.reset();
        pump();
    }
}

TEST_F(RpcClientTest, InvalidMetadataAndFramesRejectBeforeAdmission)
{
    open();
    auto check =
        [&](arena::rpc::Request value, Options options = Options{})
    {
        auto result = client->call(
            std::move(value),
            options,
            [](auto) { FAIL(); }
        );
        EXPECT_FALSE(result);
        if (!result)
        {
            EXPECT_EQ(result.error(), arena::rpc::INVALID_ARGUMENT);
        }
    };
    auto bad = request();
    bad.set_method("SQL");
    check(bad);
    bad = request();
    bad.set_correlation_id("line\nbreak");
    check(bad);
    bad = request();
    bad.set_idempotency_key(std::string(129, 'k'));
    check(bad);
    bad = request();
    bad.set_service_token(std::string(257, 's'));
    check(bad);
    check(request(std::string(Client::maxFrame, 'x')));
    check(request(), Options{0ms, {}});
    check(request(), Options{31s, {}});
    EXPECT_EQ(client->inflight(), 0);
    pump();
    EXPECT_TRUE(peer->requests.empty());
    EXPECT_THROW(
        (Client(
            context.get_executor(),
            Tcp::endpoint(
                boost::asio::ip::make_address("127.0.0.2"),
                12
            )
        )),
        std::invalid_argument
    );
    EXPECT_THROW(
        (Client(context.get_executor(), peer->endpoint(), 0)),
        std::invalid_argument
    );
}

TEST_F(
    RpcClientTest,
    RemoteTypedFailuresAndThrowingCallbackLeaveCapacityUsable
)
{
    open(Mode::RemoteError, 1);
    int callbacks = 0;
    ASSERT_TRUE(client->call(
        request(),
        Options{},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(response.status(), arena::rpc::OVERLOADED);
            EXPECT_TRUE(response.retryable());
            throw 1;
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 1; }));
    EXPECT_EQ(client->inflight(), 0);
    ASSERT_TRUE(
        client->call(request(), Options{}, [&](auto) { ++callbacks; })
    );
    ASSERT_TRUE(until([&] { return callbacks == 2; }));
    EXPECT_EQ(client->inflight(), 0);
}

TEST_F(
    RpcClientTest,
    MultithreadAdmissionAndExecutorWorkersSerializeCompletions
)
{
    open(Mode::Echo, 128);
    std::atomic<int> callbacks{0}, inside{0}, maximum{0}, rejected{0};
    std::vector<std::thread> callers;
    for (int i = 0; i != 8; ++i)
        callers.emplace_back(
            [&]
            {
                for (int n = 0; n != 16; ++n)
                {
                    auto result = client->call(
                        request(),
                        Options{2s, {}},
                        [&](auto response)
                        {
                            const auto current = ++inside;
                            int previous = maximum.load();
                            while (previous < current &&
                                   !maximum.compare_exchange_weak(
                                       previous,
                                       current
                                   ))
                            {
                            }
                            EXPECT_EQ(
                                response.status(),
                                arena::rpc::OK
                            );
                            std::this_thread::yield();
                            --inside;
                            ++callbacks;
                        }
                    );
                    if (!result)
                        ++rejected;
                }
            }
        );
    for (auto& caller : callers)
        caller.join();
    EXPECT_EQ(rejected.load(), 0);
    std::vector<std::thread> workers;
    for (int i = 0; i != 4; ++i)
        workers.emplace_back([&] { context.run_for(250ms); });
    for (auto& worker : workers)
        worker.join();
    EXPECT_EQ(callbacks.load(), 128);
    EXPECT_EQ(maximum.load(), 1);
    EXPECT_EQ(client->inflight(), 0);
    EXPECT_EQ(peer->requests.size(), 128);
}

TEST_F(
    RpcClientTest,
    RepeatedSuccessAndCancellationRecoverPhysicalDescriptors
)
{
    open(Mode::Echo, 16);
    int callbacks = 0;
    ASSERT_TRUE(client->call(
        request(),
        Options{},
        [&](auto response)
        {
            ++callbacks;
            EXPECT_EQ(response.status(), arena::rpc::OK);
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 1; }));
    context.restart();
    context.poll();
    const auto descriptors = []
    {
        std::size_t count = 0;
        for (const auto& entry :
             std::filesystem::directory_iterator("/proc/self/fd"))
        {
            (void)entry;
            ++count;
        }
        return count;
    };
    const auto baseline = descriptors();
    for (int round = 0; round != 16; ++round)
    {
        for (int i = 0; i != 16; ++i)
        {
            const bool cancelled = i % 2 == 0;
            auto accepted = client->call(
                request(),
                Options{},
                [&, cancelled](auto response)
                {
                    ++callbacks;
                    EXPECT_EQ(
                        response.status(),
                        cancelled ? arena::rpc::CANCELLED
                                  : arena::rpc::OK
                    );
                }
            );
            ASSERT_TRUE(accepted);
            if (cancelled)
                accepted->cancel();
        }
        ASSERT_TRUE(
            until([&] { return callbacks == 1 + (round + 1) * 16; })
        );
        context.restart();
        context.poll();
        EXPECT_EQ(client->inflight(), 0);
        EXPECT_EQ(descriptors(), baseline);
    }
}

TEST_F(
    RpcClientTest, ParentDeadlineErrorStaysWithinTwentyMilliseconds
)
{
    open(Mode::ShortHeader);
    for (int sample = 0; sample != 20; ++sample)
    {
        const auto deadline = Clock::now() + 30ms;
        Options options;
        options.timeout = 2s;
        options.context = Context{deadline, "measured-parent"};
        int callbacks = 0;
        Clock::time_point completed;
        const auto accepted = client->call(
            request(),
            options,
            [&](auto response)
            {
                completed = Clock::now();
                ++callbacks;
                EXPECT_EQ(
                    response.status(),
                    arena::rpc::DEADLINE_EXCEEDED
                );
                EXPECT_FALSE(response.retryable());
            }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(until([&] { return callbacks == 1; }));
        EXPECT_GE(completed, deadline);
        EXPECT_LE(completed - deadline, 20ms);
        EXPECT_EQ(client->inflight(), 0);
        EXPECT_EQ(
            peer->requests.size(),
            static_cast<std::size_t>(sample + 1)
        );
        accepted->cancel();
        context.restart();
        context.poll();
        EXPECT_EQ(callbacks, 1);
    }
}

TEST_F(RpcClientTest, RetryableStormNeverReplaysNonIdempotentRequests)
{
    open(Mode::RemoteError);
    for (int index = 0; index != 100; ++index)
    {
        auto command = request();
        command.set_method("match.allocate_ids");
        command.set_idempotency_key(
            "allocation-" + std::to_string(index)
        );
        int callbacks = 0;
        const auto admitted = client->call(
            std::move(command),
            Options{},
            [&](auto response)
            {
                ++callbacks;
                EXPECT_EQ(response.status(), arena::rpc::OVERLOADED);
                EXPECT_TRUE(response.retryable());
            }
        );
        ASSERT_TRUE(admitted);
        ASSERT_TRUE(until([&] { return callbacks == 1; }));
        EXPECT_EQ(client->inflight(), 0);
        ASSERT_EQ(
            peer->requests.size(),
            static_cast<std::size_t>(index + 1)
        );
        EXPECT_EQ(
            peer->requests.back().idempotency_key(),
            "allocation-" + std::to_string(index)
        );
    }
    pump();
    EXPECT_EQ(peer->requests.size(), 100);
}

TEST_F(
    RpcClientTest,
    RouteIsCapturedPerAdmissionWithoutRetargetingDefault
)
{
    open();
    auto other = std::make_shared<Peer>(context, Mode::Echo);
    other->accept();
    struct Cleanup
    {
        std::shared_ptr<Peer> peer;
        ~Cleanup()
        {
            peer->stop();
        }
    } cleanup{other};
    Options options;
    options.endpoint = peer->endpoint();
    int callbacks = 0;
    ASSERT_TRUE(client->call(
        request("first-A"),
        options,
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
        }
    ));
    options.endpoint = other->endpoint();
    ASSERT_TRUE(client->call(
        request("second-B"),
        options,
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
        }
    ));
    ASSERT_TRUE(client->call(
        request("default-A"),
        Options{},
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 3; }));
    ASSERT_EQ(peer->requests.size(), 2);
    ASSERT_EQ(other->requests.size(), 1);
    EXPECT_EQ(other->requests.front().payload(), "second-B");
    EXPECT_TRUE(std::any_of(
        peer->requests.begin(),
        peer->requests.end(),
        [](const auto& value) { return value.payload() == "first-A"; }
    ));
    EXPECT_TRUE(std::any_of(
        peer->requests.begin(),
        peer->requests.end(),
        [](const auto& value)
        { return value.payload() == "default-A"; }
    ));
    EXPECT_EQ(client->inflight(), 0);
}

TEST_F(RpcClientTest, InvalidRouteOverridesRejectBeforeOpeningSocket)
{
    open();
    int callbacks = 0;
    Options options;
    options.endpoint = Tcp::endpoint(
        boost::asio::ip::make_address("192.0.2.1"),
        7105
    );
    auto result = client->call(
        request(),
        options,
        [&](auto) { ++callbacks; }
    );
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), arena::rpc::INVALID_ARGUMENT);
    options.endpoint = Tcp::endpoint(
        boost::asio::ip::address_v4::loopback(),
        0
    );
    result = client->call(
        request(),
        options,
        [&](auto) { ++callbacks; }
    );
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), arena::rpc::INVALID_ARGUMENT);
    pump();
    EXPECT_EQ(callbacks, 0);
    EXPECT_EQ(client->inflight(), 0);
    EXPECT_TRUE(peer->requests.empty());
}

TEST_F(
    RpcClientTest,
    ReuseRequiresExplicitAckAndRetiresEofOrUnexpectedIdleBytes
)
{
    for (const auto mode :
         {Mode::Echo, Mode::AckThenClose, Mode::AckExtra})
    {
        open(mode, 2, Client::Config{1, 100ms});
        for (int index = 0; index != 2; ++index)
        {
            int callbacks = 0;
            auto accepted = client->call(
                request(),
                {},
                [&](auto reply)
                {
                    ++callbacks;
                    EXPECT_EQ(reply.status(), arena::rpc::OK);
                }
            );
            ASSERT_TRUE(accepted);
            ASSERT_TRUE(until(
                [&] {
                    return callbacks == 1 &&
                           client->stats().physicalConnections == 0;
                }
            ));
            accepted->cancel();
            pump(1ms);
            EXPECT_EQ(callbacks, 1);
        }
        EXPECT_EQ(client->stats().opened, 2);
        EXPECT_EQ(client->stats().reused, 0);
        EXPECT_EQ(peer->requests.size(), 2);
        client->stop();
        ASSERT_TRUE(until([&] { return client->stats().stopped; }));
        client.reset();
        peer->stop();
        peer.reset();
        pump(1ms);
    }
}

TEST_F(
    RpcClientTest,
    ReuseConfigHasFiniteOptInBoundsAndPreservesLegacyDefaults
)
{
    open();
    const auto target = peer->endpoint();
    for (const auto configured :
         {Client::Config{3, 10ms},
          Client::Config{1, 0ms},
          Client::Config{1, 1001ms}})
        EXPECT_THROW(
            (Client(
                context.get_executor(),
                target,
                2,
                nullptr,
                configured
            )),
            std::invalid_argument
        );
    EXPECT_NO_THROW((Client(
        context.get_executor(),
        target,
        2,
        nullptr,
        Client::Config{0, 0ms}
    )));
    EXPECT_NO_THROW((Client(
        context.get_executor(),
        target,
        2,
        nullptr,
        Client::Config{2, 1000ms}
    )));
}

TEST_F(
    RpcClientTest,
    StopObservationWaitsForOwnerEvenWithoutAcceptedCalls
)
{
    open(Mode::Echo, 2, Client::Config{1, 100ms});
    client->stop();
    EXPECT_TRUE(client->stats().stopping);
    EXPECT_FALSE(client->stats().stopped);
    pump(1ms);
    EXPECT_TRUE(client->stats().stopped);
    EXPECT_EQ(client->stats().physicalCalls, 0);
    EXPECT_EQ(client->stats().physicalConnections, 0);
    EXPECT_EQ(client->stats().pendingIdleHandlers, 0);
}

TEST_F(
    RpcClientTest,
    QueuedCallPastIdleExpiryOpensFreshWithoutPoisoningTheNewOperation
)
{
    open(Mode::ReusableEcho, 2, Client::Config{1, 10ms});
    int callbacks = 0;
    ASSERT_TRUE(client->call(
        request("first"),
        Options{1s, {}},
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
            ASSERT_EQ(client->stats().idleConnections, 1u);
            // This callback owns the Client strand. Queue the next
            // start BEFORE expiry, then keep the owner occupied until
            // after expiry. Neither canceled-handler scheduling nor
            // observing a transient physical tail is an oracle.
            const auto cached = Clock::now();
            ASSERT_TRUE(client->call(
                request("second"),
                Options{1s, {}},
                [&](auto next)
                {
                    EXPECT_EQ(next.status(), arena::rpc::OK);
                    EXPECT_EQ(next.payload(), "second");
                    ++callbacks;
                }
            ));
            std::this_thread::sleep_until(cached + 30ms);
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 2; }));
    ASSERT_EQ(peer->requests.size(), 2u);
    EXPECT_EQ(peer->requests[0].payload(), "first");
    EXPECT_EQ(peer->requests[1].payload(), "second");
    EXPECT_NE(
        peer->requests[0].request_id(),
        peer->requests[1].request_id()
    );
    // Old code either fails the second callback on queued expiry or
    // writes on the expired lease. Both violate this real-wire
    // oracle.
    EXPECT_EQ(client->stats().opened, 2u);
    EXPECT_EQ(client->stats().reused, 0u);
    EXPECT_LE(client->stats().physicalConnections, 3u); // N + I.
    client->stop();
    ASSERT_TRUE(until([&] { return client->stats().stopped; }));
    EXPECT_EQ(client->stats().physicalCalls, 0u);
    EXPECT_EQ(client->stats().physicalConnections, 0u);
    EXPECT_EQ(client->stats().pendingIdleHandlers, 0u);
    EXPECT_EQ(callbacks, 2);
}

TEST_F(
    RpcClientTest,
    ExpiredParentWhileQueuedNeverOpensAnIdleReplacementOrRefreshesDeadline
)
{
    open(Mode::ReusableEcho, 2, Client::Config{1, 10ms});
    int callbacks = 0;
    Clock::time_point parent, completed;
    ASSERT_TRUE(client->call(
        request("first"),
        Options{1s, {}},
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
            const auto cached = Clock::now();
            parent = cached + 20ms;
            Options options{
                1s,
                Context{parent, "queued-original-parent"}};
            ASSERT_TRUE(client->call(
                request("must-not-be-written"),
                options,
                [&](auto next)
                {
                    completed = Clock::now();
                    EXPECT_EQ(
                        next.status(),
                        arena::rpc::DEADLINE_EXCEEDED
                    );
                    EXPECT_FALSE(next.retryable());
                    ++callbacks;
                }
            ));
            std::this_thread::sleep_until(cached + 40ms);
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 2; }));
    EXPECT_GE(completed, parent);
    ASSERT_EQ(peer->requests.size(), 1u);
    EXPECT_EQ(client->stats().opened, 1u);
    EXPECT_EQ(client->stats().reused, 0u);
    client->stop();
    ASSERT_TRUE(until([&] { return client->stats().stopped; }));
    EXPECT_EQ(client->stats().physicalConnections, 0u);
    EXPECT_EQ(client->stats().pendingIdleHandlers, 0u);
    EXPECT_EQ(callbacks, 2);
}

TEST_F(
    RpcClientTest,
    ReusedRequestLostAfterWriteIsUnknownAndNeverReplayedOnAnotherSocket
)
{
    open(Mode::ReusableThenLoseSecond, 2, Client::Config{1, 1000ms});
    int callbacks = 0;
    ASSERT_TRUE(client->call(
        request("first"),
        Options{1s, {}},
        [&](auto response)
        {
            EXPECT_EQ(response.status(), arena::rpc::OK);
            ++callbacks;
            ASSERT_TRUE(client->call(
                request("non-idempotent-second"),
                Options{1s, {}},
                [&](auto next)
                {
                    EXPECT_EQ(
                        next.status(),
                        arena::rpc::OUTCOME_UNKNOWN
                    );
                    EXPECT_FALSE(next.retryable());
                    ++callbacks;
                }
            ));
        }
    ));
    ASSERT_TRUE(until([&] { return callbacks == 2; }));
    ASSERT_EQ(peer->requests.size(), 2u);
    EXPECT_EQ(peer->requests[1].payload(), "non-idempotent-second");
    EXPECT_EQ(client->stats().opened, 1u);
    EXPECT_EQ(client->stats().reused, 1u);
    pump(2ms);
    EXPECT_EQ(peer->requests.size(), 2u);
    client->stop();
    ASSERT_TRUE(until([&] { return client->stats().stopped; }));
    EXPECT_EQ(client->stats().physicalCalls, 0u);
    EXPECT_EQ(client->stats().physicalConnections, 0u);
    EXPECT_EQ(client->stats().pendingIdleHandlers, 0u);
    EXPECT_EQ(callbacks, 2);
}

TEST_F(
    RpcClientTest,
    PhysicalLifetimeRetiresAfterHealthyUnaryAndReuseCallbacks
)
{
    struct Observation
    {
        unsigned callbacks{0};
        bool captureDestroyed{false};
        bool released{false};
        bool releasedAfterCapture{false};
    };
    struct CompletionCapture
    {
        explicit CompletionCapture(std::shared_ptr<Observation> value)
            : observed(std::move(value))
        {
        }
        ~CompletionCapture()
        {
            observed->captureDestroyed = true;
        }
        std::shared_ptr<Observation> observed;
    };
    struct PhysicalLifetime
    {
        explicit PhysicalLifetime(std::shared_ptr<Observation> value)
            : observed(std::move(value))
        {
        }
        ~PhysicalLifetime()
        {
            observed->releasedAfterCapture = observed
                                                 ->captureDestroyed;
            observed->released = true;
        }
        std::shared_ptr<Observation> observed;
    };
    const std::string payload(64 * 1024, 'p');
    for (const bool reuse : {false, true})
    {
        open(
            reuse ? Mode::ReusableEcho : Mode::Echo,
            2,
            reuse ? Client::Config{1, 1000ms} : Client::Config{}
        );
        for (unsigned index = 0; index < 2; ++index)
        {
            auto observed = std::make_shared<Observation>();
            auto capture = std::make_shared<CompletionCapture>(
                observed
            );
            auto
                physicalLifetime = std::make_shared<PhysicalLifetime>(
                    observed
                );
            const std::weak_ptr<const void>
                lifetime = physicalLifetime;
            const auto accepted = client->call(
                request(payload),
                {},
                [capture = std::move(capture),
                 observed,
                 lifetime,
                 expected = payload](auto reply)
                {
                    ++observed->callbacks;
                    EXPECT_EQ(reply.status(), arena::rpc::OK);
                    EXPECT_EQ(reply.payload(), expected);
                    EXPECT_FALSE(lifetime.expired());
                    EXPECT_FALSE(observed->released);
                    EXPECT_FALSE(capture->observed->captureDestroyed);
                },
                std::move(physicalLifetime)
            );
            ASSERT_TRUE(accepted);
            EXPECT_FALSE(lifetime.expired());
            EXPECT_FALSE(observed->released);
            ASSERT_TRUE(until([&] { return observed->released; }));
            EXPECT_EQ(observed->callbacks, 1U);
            EXPECT_TRUE(observed->captureDestroyed);
            EXPECT_TRUE(observed->releasedAfterCapture);
            EXPECT_TRUE(lifetime.expired());
            EXPECT_EQ(client->stats().physicalCalls, 0U);
            ASSERT_TRUE(until(
                [&] {
                    return client->stats().physicalConnections ==
                           (reuse ? 1U : 0U);
                }
            ));
            // Idle reuse is a separate bounded owner, not a reason to
            // keep a retired operation's payload credit alive.
            EXPECT_EQ(
                client->stats().idleConnections,
                reuse ? 1U : 0U
            );
        }
        EXPECT_EQ(client->stats().opened, reuse ? 1U : 2U);
        EXPECT_EQ(client->stats().reused, reuse ? 1U : 0U);
        EXPECT_EQ(peer->requests.size(), 2U);
        client->stop();
        ASSERT_TRUE(until([&] { return client->stats().stopped; }));
        client.reset();
        peer->stop();
        peer.reset();
        pump(1ms);
        EXPECT_EQ(Peer::Session::live.load(), 0);
    }
}

} // namespace
} // namespace arena::internal_rpc
