#include <arpa/inet.h>
#include <sys/socket.h>
#include <sys/stat.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <future>
#include <limits>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>
#include <vector>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>
#include <google/protobuf/struct.pb.h>
#include <google/protobuf/util/json_util.h>
#include <gtest/gtest.h>

#include "rpc/Server.h"
#include "tracing/Tracer.h"

namespace arena::internal_rpc
{
namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;

bool until(
    const std::function<bool()>& ready,
    std::chrono::milliseconds timeout = 2000ms
)
{
    const auto end = Clock::now() + timeout;
    do
    {
        if (ready())
            return true;
        std::this_thread::sleep_for(1ms);
    } while (Clock::now() < end);
    return ready();
}

std::size_t descriptors()
{
    return std::distance(
        std::filesystem::directory_iterator("/proc/self/fd"),
        std::filesystem::directory_iterator{}
    );
}

Server::Config config()
{
    Server::Config result;
    result.service = "auth";
    result.callerTokens = {{"lobby", std::string(32, 's')}};
    return result;
}

arena::rpc::Request request(std::chrono::milliseconds budget = 1000ms)
{
    arena::rpc::Request result;
    result.set_request_id(71);
    result.set_correlation_id("server-contract");
    result.set_method("auth.echo");
    result.set_service_token(std::string(32, 's'));
    result.set_protocol_version(protocolVersion);
    result.set_caller_service("lobby");
    result.set_target_service("auth");
    result.add_service_path("lobby");
    result.set_deadline_unix_ms(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()
        )
            .count() +
        budget.count()
    );
    return result;
}

arena::rpc::Response
response(arena::rpc::Status status = arena::rpc::OK)
{
    arena::rpc::Response result;
    result.set_status(status);
    return result;
}

Server::Handlers echo(std::atomic<int>* calls = nullptr)
{
    return {
        {"auth.echo",
         [calls](auto input, auto, auto complete)
             -> Server::Cancellation
         {
             if (calls)
                 ++*calls;
             auto result = response();
             result.set_request_id(999);
             result.set_correlation_id("must-not-escape");
             result.set_protocol_version(99);
             result.set_payload(input.payload());
             complete(result);
             complete(result);
             return {};
         }}};
}

struct RunningServer
{
    explicit RunningServer(
        Server::Config configured,
        Server::Handlers handlers,
        int threads = 1
    )
        : work(boost::asio::make_work_guard(io))
        , server(std::make_unique<Server>(
              io.get_executor(),
              std::move(configured),
              std::move(handlers)
          ))
    {
        for (int index = 0; index < threads; ++index)
            workers.emplace_back([this] { io.run(); });
    }
    ~RunningServer()
    {
        if (release)
            release();
        if (server)
        {
            server->stop();
            EXPECT_TRUE(until([&] { return server->stats().stopped; })
            );
            server.reset();
        }
        work.reset();
        io.stop();
        for (auto& worker : workers)
            worker.join();
        io.restart();
        io.poll();
    }
    std::uint16_t port() const
    {
        return server->port();
    }
    boost::asio::io_context io;
    boost::asio::executor_work_guard<
        boost::asio::io_context::executor_type>
        work;
    std::unique_ptr<Server> server;
    std::vector<std::thread> workers;
    std::function<void()> release;
};

struct RawPeer
{
    explicit RawPeer(std::uint16_t port, bool smallWindow = false)
        : socket(io)
    {
        socket.open(Tcp::v4());
        if (smallWindow)
            socket.set_option(
                boost::asio::socket_base::receive_buffer_size(1024)
            );
        socket.connect({boost::asio::ip::address_v4::loopback(), port}
        );
    }
    void send(const arena::rpc::Request& value, bool fragment = false)
    {
        sendBody(value.SerializeAsString(), fragment);
    }
    void sendBody(const std::string& body, bool fragment = false)
    {
        std::string bytes(4, '\0');
        const auto size = static_cast<std::uint32_t>(body.size());
        for (unsigned index = 0; index != 4; ++index)
            bytes[index] = static_cast<char>(
                size >> (24 - 8 * index)
            );
        bytes += body;
        if (!fragment)
            boost::asio::write(socket, boost::asio::buffer(bytes));
        else
            for (std::size_t index = 0; index < bytes.size();
                 index += 7)
                boost::asio::write(
                    socket,
                    boost::asio::buffer(
                        bytes.data() + index,
                        std::min<std::size_t>(7, bytes.size() - index)
                    )
                );
    }
    bool readBytes(char* target, std::size_t length)
    {
        socket.non_blocking(true);
        std::size_t used = 0;
        bool failed = false;
        const bool done = until(
            [&]
            {
                boost::system::error_code error;
                used += socket.read_some(
                    boost::asio::buffer(target + used, length - used),
                    error
                );
                if (error &&
                    error != boost::asio::error::would_block &&
                    error != boost::asio::error::try_again)
                    failed = true;
                return used == length || failed;
            }
        );
        return done && !failed && used == length;
    }
    std::optional<arena::rpc::Response> receive()
    {
        std::array<unsigned char, 4> header{};
        if (!readBytes(
                reinterpret_cast<char*>(header.data()),
                header.size()
            ))
            return {};
        std::uint32_t size = 0;
        for (const auto byte : header)
            size = (size << 8) | byte;
        if (!size || size > Client::maxFrame)
            return {};
        std::string body(size, '\0');
        arena::rpc::Response result;
        if (!readBytes(body.data(), body.size()) ||
            !result.ParseFromString(body))
            return {};
        return result;
    }
    bool eof()
    {
        socket.non_blocking(true);
        return until(
            [&]
            {
                char byte;
                boost::system::error_code error;
                socket.read_some(
                    boost::asio::buffer(&byte, 1),
                    error
                );
                return error &&
                       error != boost::asio::error::would_block &&
                       error != boost::asio::error::try_again;
            }
        );
    }
    void close()
    {
        boost::system::error_code ignored;
        socket.close(ignored);
    }
    boost::asio::io_context io;
    Tcp::socket socket;
};

/** @brief Finds only this test connection's accepted descriptor,
 * never an ambient socket. */
int acceptedDescriptor(std::uint16_t serverPort, const RawPeer& peer)
{
    const auto clientPort = peer.socket.local_endpoint().port();
    for (const auto& entry :
         std::filesystem::directory_iterator("/proc/self/fd"))
    {
        const auto name = entry.path().filename().string();
        if (name.empty() ||
            !std::all_of(
                name.begin(),
                name.end(),
                [](char c) { return c >= '0' && c <= '9'; }
            ))
            continue;
        const int descriptor = std::stoi(name);
        sockaddr_in local{}, remote{};
        socklen_t localSize = sizeof(local),
                  remoteSize = sizeof(remote);
        if (::getsockname(
                descriptor,
                reinterpret_cast<sockaddr*>(&local),
                &localSize
            ) ||
            ::getpeername(
                descriptor,
                reinterpret_cast<sockaddr*>(&remote),
                &remoteSize
            ))
            continue;
        if (local.sin_family == AF_INET &&
            remote.sin_family == AF_INET &&
            ntohs(local.sin_port) == serverPort &&
            ntohs(remote.sin_port) == clientPort &&
            local.sin_addr.s_addr == htonl(INADDR_LOOPBACK) &&
            remote.sin_addr.s_addr == htonl(INADDR_LOOPBACK))
            return descriptor;
    }
    return -1;
}

arena::rpc::Response nativeCall(
    RunningServer& server,
    arena::rpc::Request input,
    std::chrono::milliseconds timeout = 1000ms
)
{
    Client client(
        server.io.get_executor(),
        {boost::asio::ip::address_v4::loopback(), server.port()}
    );
    auto promise = std::make_shared<
        std::promise<arena::rpc::Response>>();
    auto future = promise->get_future();
    Options options;
    options.timeout = timeout;
    auto accepted = client.call(
        std::move(input),
        options,
        [promise](auto output)
        { promise->set_value(std::move(output)); }
    );
    if (!accepted)
        return response(accepted.error());
    if (future.wait_for(2s) != std::future_status::ready)
    {
        ADD_FAILURE() << "native callback did not complete";
        return response(arena::rpc::INTERNAL);
    }
    return future.get();
}

TEST(
    RpcServerTest,
    InvalidConfigurationAndBindFailureReleaseDescriptors
)
{
    const auto baseline = descriptors();
    {
        boost::asio::io_context io;
        auto invalid = config();
        invalid.service = "Auth";
        EXPECT_THROW(
            Server(io.get_executor(), invalid, echo()),
            std::invalid_argument
        );
        invalid = config();
        invalid.callerTokens.clear();
        EXPECT_THROW(
            Server(io.get_executor(), invalid, echo()),
            std::invalid_argument
        );
        invalid = config();
        invalid.maxActive = 0;
        EXPECT_THROW(
            Server(io.get_executor(), invalid, echo()),
            std::invalid_argument
        );
        Tcp::acceptor occupied(
            io,
            {boost::asio::ip::address_v4::loopback(), 0}
        );
        invalid = config();
        invalid.endpoint = occupied.local_endpoint();
        EXPECT_THROW(
            Server(io.get_executor(), invalid, echo()),
            boost::system::system_error
        );
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RpcServerTest,
    FragmentedWireAndNativeClientPreserveFrameworkMetadata
)
{
    std::atomic<int> calls{0};
    auto handlers = echo(&calls);
    handlers["auth.context"] =
        [](auto input, Context context, auto complete
        ) -> Server::Cancellation
    {
        EXPECT_TRUE(input.service_token().empty());
        EXPECT_EQ(
            context.servicePath,
            (std::vector<std::string>{"gateway", "lobby", "auth"})
        );
        EXPECT_EQ(context.correlationId, input.correlation_id());
        EXPECT_LE(context.deadline - Clock::now(), 1000ms);
        complete(response());
        return {};
    };
    RunningServer server(config(), std::move(handlers));
    RawPeer peer(server.port());
    auto input = request();
    input.set_payload(std::string(12000, 'p'));
    peer.send(input, true);
    const auto output = peer.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::OK);
    EXPECT_EQ(output->request_id(), input.request_id());
    EXPECT_EQ(output->correlation_id(), input.correlation_id());
    EXPECT_EQ(output->protocol_version(), protocolVersion);
    EXPECT_EQ(output->payload(), input.payload());
    EXPECT_EQ(nativeCall(server, input).payload(), input.payload());
    input = request();
    input.set_method("auth.context");
    input.clear_service_path();
    input.add_service_path("gateway");
    input.add_service_path("lobby");
    EXPECT_EQ(nativeCall(server, input).status(), arena::rpc::OK);
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 0; })
    );
    EXPECT_EQ(calls, 2);
    EXPECT_EQ(server.server->stats().completed, 3);
}

TEST(
    RpcServerTest,
    StrictVersionRolePathAndMethodErrorsNeverEnterBusiness
)
{
    std::atomic<int> calls{0};
    RunningServer server(config(), echo(&calls));
    std::vector<std::pair<arena::rpc::Request, arena::rpc::Status>>
        cases;
    auto add = [&](auto mutate, arena::rpc::Status status)
    {
        auto value = request();
        mutate(value);
        cases.emplace_back(std::move(value), status);
    };
    add([](auto& value) { value.set_protocol_version(0); },
        arena::rpc::INCOMPATIBLE_VERSION);
    add([](auto& value) { value.set_protocol_version(2); },
        arena::rpc::INCOMPATIBLE_VERSION);
    add([](auto& value)
        { value.set_service_token(std::string(32, 'z')); },
        arena::rpc::UNAUTHENTICATED);
    add([](auto& value) { value.set_caller_service("gateway"); },
        arena::rpc::UNAUTHENTICATED);
    add([](auto& value) { value.set_target_service("lobby"); },
        arena::rpc::INVALID_ARGUMENT);
    add([](auto& value) { value.add_service_path("lobby"); },
        arena::rpc::CALL_CYCLE);
    add(
        [](auto& value)
        {
            value.add_service_path("auth");
            value.add_service_path("lobby");
        },
        arena::rpc::CALL_CYCLE
    );
    add([](auto& value) { value.clear_service_path(); },
        arena::rpc::INVALID_ARGUMENT);
    add([](auto& value) { value.add_service_path("gateway"); },
        arena::rpc::INVALID_ARGUMENT);
    add(
        [](auto& value)
        {
            value.clear_service_path();
            value.add_service_path("invalid node");
            value.add_service_path("lobby");
        },
        arena::rpc::INVALID_ARGUMENT
    );
    add(
        [](auto& value)
        {
            value.clear_service_path();
            for (int index = 0; index != 7; ++index)
                value.add_service_path(
                    "node-" + std::to_string(index)
                );
            value.add_service_path("lobby");
        },
        arena::rpc::CALL_CYCLE
    );
    add([](auto& value)
        { value.set_correlation_id(std::string(3000, 'z')); },
        arena::rpc::INVALID_ARGUMENT);
    add([](auto& value) { value.set_method("auth.missing"); },
        arena::rpc::NOT_FOUND);
    add([](auto& value)
        { value.set_idempotency_key(std::string(1, '\0')); },
        arena::rpc::INVALID_ARGUMENT);
    add([](auto& value) { value.set_deadline_unix_ms(1); },
        arena::rpc::DEADLINE_EXCEEDED);
    for (const auto& [input, expected] : cases)
    {
        RawPeer peer(server.port());
        peer.send(input);
        const auto output = peer.receive();
        ASSERT_TRUE(output) << expected;
        EXPECT_EQ(output->status(), expected);
        EXPECT_EQ(output->protocol_version(), protocolVersion);
        EXPECT_TRUE(output->payload().empty());
    }
    EXPECT_EQ(calls, 0);
    EXPECT_EQ(server.server->stats().active, 0);
    EXPECT_EQ(server.server->stats().rejected, cases.size());
}

TEST(RpcServerTest, DeadlineRetainsPhysicalLoanUntilForeignCompletion)
{
    Server::Completion pending;
    std::mutex mutex;
    std::atomic<int> calls{0}, cancellations{0};
    auto configured = config();
    configured.maxActive = 1;
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              if (calls++ == 0)
              {
                  std::lock_guard lock(mutex);
                  pending = std::move(complete);
                  return [&] { ++cancellations; };
              }
              complete(response());
              return {};
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (pending)
            pending(response(arena::rpc::CANCELLED));
    };
    EXPECT_EQ(
        nativeCall(server, request(30ms), 30ms).status(),
        arena::rpc::DEADLINE_EXCEEDED
    );
    ASSERT_TRUE(until([&] { return cancellations.load() == 1; }));
    EXPECT_EQ(server.server->stats().active, 1);
    EXPECT_EQ(
        nativeCall(server, request()).status(),
        arena::rpc::OVERLOADED
    );
    EXPECT_EQ(calls, 1);
    std::thread finished(
        [&]
        {
            std::lock_guard lock(mutex);
            pending(response());
            pending(response());
        }
    );
    finished.join();
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 0; })
    );
    EXPECT_EQ(nativeCall(server, request()).status(), arena::rpc::OK);
    EXPECT_EQ(server.server->stats().accepted, 2);
    EXPECT_EQ(server.server->stats().completed, 2);
    EXPECT_EQ(server.server->stats().cancelled, 1);
}

TEST(
    RpcServerTest,
    SynchronousCompletionAndThrowingCancellationRemainSingleOwner
)
{
    std::atomic<int> cancellations{0};
    auto routes = echo();
    routes["auth.immediate"] = [&](auto, auto, auto complete
                               ) -> Server::Cancellation
    {
        complete(response());
        return [&] { ++cancellations; };
    };
    routes["auth.throw"] = [](auto, auto, auto
                           ) -> Server::Cancellation {
        throw std::runtime_error("private diagnostic must not escape"
        );
    };
    routes["auth.cancel"] = [&](auto, auto, auto complete
                            ) -> Server::Cancellation
    {
        return [&, complete]
        {
            ++cancellations;
            complete(response(arena::rpc::CANCELLED));
            throw std::runtime_error("cancel cleanup diagnostic");
        };
    };
    RunningServer server(config(), std::move(routes));
    auto input = request();
    input.set_method("auth.immediate");
    EXPECT_EQ(nativeCall(server, input).status(), arena::rpc::OK);
    EXPECT_EQ(cancellations, 0);
    input.set_method("auth.throw");
    EXPECT_EQ(
        nativeCall(server, input).status(),
        arena::rpc::INTERNAL
    );
    input.set_method("auth.cancel");
    EXPECT_EQ(
        nativeCall(server, input, 25ms).status(),
        arena::rpc::DEADLINE_EXCEEDED
    );
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 0; })
    );
    EXPECT_EQ(cancellations, 1);
}

TEST(RpcServerTest, DisconnectAndRepeatedStopWaitForActualCleanup)
{
    Server::Completion pending;
    std::mutex mutex;
    std::atomic<int> cancellations{0};
    RunningServer server(
        config(),
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              std::lock_guard lock(mutex);
              pending = std::move(complete);
              return [&] { ++cancellations; };
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (pending)
            pending(response());
    };
    RawPeer peer(server.port());
    peer.send(request());
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 1; })
    );
    peer.close();
    ASSERT_TRUE(until([&] { return cancellations.load() == 1; }));
    std::vector<std::thread> stoppers;
    for (int index = 0; index != 8; ++index)
        stoppers.emplace_back([&] { server.server->stop(0ms); });
    for (auto& stopper : stoppers)
        stopper.join();
    EXPECT_TRUE(server.server->stats().stopping);
    EXPECT_FALSE(server.server->stats().stopped);
    EXPECT_EQ(server.server->stats().active, 1);
    {
        std::lock_guard lock(mutex);
        pending(response());
        pending(response());
    }
    ASSERT_TRUE(until([&] { return server.server->stats().stopped; })
    );
    EXPECT_EQ(cancellations, 1);
    EXPECT_EQ(server.server->stats().completed, 1);
}

TEST(RpcServerTest, StopGraceAllowsAdmittedResponseAndClosesIdlePeers)
{
    Server::Completion pending;
    std::mutex mutex;
    std::atomic<int> cancellations{0};
    RunningServer server(
        config(),
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              std::lock_guard lock(mutex);
              pending = std::move(complete);
              return [&] { ++cancellations; };
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (pending)
            pending(response());
    };
    RawPeer idle(server.port());
    RawPeer peer(server.port());
    peer.send(request());
    ASSERT_TRUE(until(
        [&]
        {
            return server.server->stats().active == 1 &&
                   server.server->stats().peers == 2;
        }
    ));
    server.server->stop(500ms);
    ASSERT_TRUE(idle.eof());
    {
        std::lock_guard lock(mutex);
        pending(response());
    }
    const auto output = peer.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::OK);
    ASSERT_TRUE(until([&] { return server.server->stats().stopped; })
    );
    EXPECT_EQ(cancellations, 0);
}

TEST(
    RpcServerTest, SlowAndMalformedPeersAreBoundedAndCapacityRecovers
)
{
    auto configured = config();
    configured.maxPeers = 2;
    configured.readTimeout = 40ms;
    RunningServer server(configured, echo());
    RawPeer first(server.port()), second(server.port());
    const std::string partial(2, '\0');
    boost::asio::write(first.socket, boost::asio::buffer(partial));
    boost::asio::write(second.socket, boost::asio::buffer(partial));
    ASSERT_TRUE(until([&]
                      { return server.server->stats().peers == 2; }));
    RawPeer overflow(server.port());
    EXPECT_TRUE(overflow.eof());
    EXPECT_TRUE(first.eof());
    EXPECT_TRUE(second.eof());
    ASSERT_TRUE(until([&]
                      { return server.server->stats().peers == 0; }));
    {
        RawPeer oversized(server.port());
        const std::array<unsigned char, 4> header{0, 4, 0, 1};
        boost::asio::write(
            oversized.socket,
            boost::asio::buffer(header)
        );
        EXPECT_TRUE(oversized.eof());
    }
    {
        RawPeer malformed(server.port());
        malformed.sendBody(std::string(1, static_cast<char>(0x80)));
        EXPECT_TRUE(malformed.eof());
    }
    EXPECT_EQ(nativeCall(server, request()).status(), arena::rpc::OK);
    EXPECT_EQ(server.server->stats().active, 0);
}

TEST(
    RpcServerTest,
    DestructionAndRetainedDuplicateCompletionReleaseDescriptors
)
{
    const auto baseline = descriptors();
    Server::Completion retained;
    std::mutex mutex;
    {
        RunningServer server(
            config(),
            {{"auth.echo",
              [&](auto, auto, auto complete) -> Server::Cancellation
              {
                  std::lock_guard lock(mutex);
                  retained = std::move(complete);
                  return [] {};
              }}}
        );
        server.release = [&]
        {
            std::lock_guard lock(mutex);
            if (retained)
                retained(response());
        };
        RawPeer peer(server.port());
        peer.send(request());
        ASSERT_TRUE(
            until([&] { return server.server->stats().active == 1; })
        );
        server.server.reset();
        EXPECT_TRUE(peer.eof());
        {
            std::lock_guard lock(mutex);
            retained(response());
        }
        // A retained duplicate cannot post after the real completion.
        {
            std::lock_guard lock(mutex);
            retained(response());
        }
    }
    retained(response());
    retained = {};
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RpcServerTest,
    SlowResponseReaderReleasesItsSocketWithinWriteDeadline
)
{
    auto configured = config();
    configured.writeTimeout = 100ms;
    RunningServer server(
        configured,
        {{"auth.echo",
          [](auto input, auto, auto complete) -> Server::Cancellation
          {
              auto output = response();
              if (input.payload() == "large")
                  output.set_payload(std::string(240 * 1024, 'r'));
              complete(std::move(output));
              return {};
          }}}
    );
    RawPeer peer(server.port(), true);
    auto input = request();
    input.set_payload("large");
    peer.send(input);
    ASSERT_TRUE(
        until([&] { return server.server->stats().completed == 1; })
    );
    // A locked small receive window and finite server send buffer
    // keep the write pending after the actual handler has completed.
    EXPECT_EQ(server.server->stats().peers, 1);
    EXPECT_EQ(server.server->stats().physicalJobs, 1);
    const auto started = Clock::now();
    ASSERT_TRUE(until(
        [&]
        {
            return server.server->stats().peers == 0 &&
                   server.server->stats().physicalJobs == 0;
        },
        750ms
    ));
    EXPECT_LT(Clock::now() - started, 750ms);
    EXPECT_EQ(server.server->stats().active, 0);
    EXPECT_EQ(nativeCall(server, request()).status(), arena::rpc::OK);
}

TEST(
    RpcServerTest,
    ActiveCapacityCountsRefusedRequestAndAdmissionRecovers
)
{
    auto limits = config();
    limits.maxActive = 1;
    std::mutex mutex;
    Server::Completion held;
    RunningServer server(
        limits,
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              std::lock_guard lock(mutex);
              held = std::move(complete);
              return {};
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (held)
            std::exchange(held, {})(response());
    };
    const auto admitted = [&]
    {
        std::lock_guard lock(mutex);
        return bool(held);
    };

    RawPeer first(server.port());
    first.send(request());
    ASSERT_TRUE(until(admitted));
    RawPeer excess(server.port());
    excess.send(request());
    const auto rejected = excess.receive();
    ASSERT_TRUE(rejected);
    EXPECT_EQ(rejected->status(), arena::rpc::OVERLOADED);
    EXPECT_EQ(server.server->activeOverloads(), 1U);

    server.release();
    const auto complete = first.receive();
    ASSERT_TRUE(complete);
    EXPECT_EQ(complete->status(), arena::rpc::OK);
    ASSERT_TRUE(until(
        [&] { return server.server->stats().physicalJobs == 0; }
    ));

    RawPeer next(server.port());
    next.send(request());
    ASSERT_TRUE(until(admitted));
    server.release();
    const auto output = next.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::OK);
    EXPECT_EQ(server.server->activeOverloads(), 1U);
}

TEST(
    RpcServerTest,
    ForeignCompletionsSerializeAcrossMultipleExecutorWorkers
)
{
    std::mutex mutex;
    std::vector<Server::Completion> completions;
    std::atomic<int> entered{0}, overlapped{0};
    RunningServer server(
        config(),
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              if (entered.fetch_add(1) != 0)
                  ++overlapped;
              {
                  std::lock_guard lock(mutex);
                  completions.push_back(std::move(complete));
              }
              --entered;
              return {};
          }}},
        2
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        for (auto& complete : completions)
            complete(response(arena::rpc::CANCELLED));
    };
    std::vector<std::unique_ptr<RawPeer>> peers;
    for (int index = 0; index != 16; ++index)
    {
        peers.push_back(std::make_unique<RawPeer>(server.port()));
        peers.back()->send(request());
    }
    ASSERT_TRUE(until(
        [&]
        {
            std::lock_guard lock(mutex);
            return completions.size() == 16;
        }
    ));
    EXPECT_EQ(server.server->stats().active, 16);
    std::vector<std::thread> finishers;
    for (int index = 0; index != 16; ++index)
        finishers.emplace_back(
            [&, index]
            {
                completions[index](response());
                completions[index](response());
            }
        );
    for (auto& finisher : finishers)
        finisher.join();
    for (auto& peer : peers)
    {
        const auto output = peer->receive();
        ASSERT_TRUE(output);
        EXPECT_EQ(output->status(), arena::rpc::OK);
    }
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 0; })
    );
    EXPECT_EQ(server.server->stats().completed, 16);
    EXPECT_EQ(overlapped, 0);
}

TEST(
    RpcServerTest,
    StrictClientRejectsLegacySuccessWithoutReplayingRequest
)
{
    RunningServer server(config(), echo());
    boost::asio::io_context legacyIo;
    Tcp::acceptor listener(
        legacyIo,
        {boost::asio::ip::address_v4::loopback(), 0}
    );
    listener.non_blocking(true);
    const auto legacyEndpoint = listener.local_endpoint();
    std::atomic<int> requests{0}, transportFailures{0};
    std::jthread legacy(
        [&]
        {
            Tcp::socket peer(legacyIo);
            boost::system::error_code error;
            bool accepted = false;
            const bool ready = until(
                [&]
                {
                    listener.accept(peer, error);
                    accepted = !error;
                    return accepted ||
                           (error !=
                                boost::asio::error::would_block &&
                            error != boost::asio::error::try_again);
                }
            );
            if (!ready || !accepted)
            {
                ++transportFailures;
                return;
            }
            peer.non_blocking(true);
            const auto readExact =
                [&](char* bytes, std::size_t length)
            {
                std::size_t used = 0;
                bool failed = false;
                const bool done = until(
                    [&]
                    {
                        boost::system::error_code readError;
                        used += peer.read_some(
                            boost::asio::buffer(
                                bytes + used,
                                length - used
                            ),
                            readError
                        );
                        failed = readError &&
                                 readError != boost::asio::error::
                                                  would_block &&
                                 readError !=
                                     boost::asio::error::try_again;
                        return used == length || failed;
                    }
                );
                return done && !failed && used == length;
            };
            std::array<unsigned char, 4> header{};
            if (!readExact(
                    reinterpret_cast<char*>(header.data()),
                    header.size()
                ))
            {
                ++transportFailures;
                return;
            }
            std::uint32_t length = 0;
            for (const auto byte : header)
                length = (length << 8) | byte;
            if (!length || length > Client::maxFrame)
            {
                ++transportFailures;
                return;
            }
            std::string body(length, char{});
            arena::rpc::Request input;
            if (!readExact(body.data(), body.size()) ||
                !input.ParseFromString(body))
            {
                ++transportFailures;
                return;
            }
            ++requests;
            auto output = response();
            output.set_request_id(input.request_id());
            output.set_correlation_id(input.correlation_id());
            output.set_payload("legacy-success");
            // The old peer has no version field; a successful payload
            // cannot downgrade an explicitly versioned new call.
            body = output.SerializeAsString();
            std::string frame(4, char{});
            for (unsigned index = 0; index != 4; ++index)
                frame[index] = static_cast<char>(
                    body.size() >> (24 - 8 * index)
                );
            frame += body;
            peer.non_blocking(false);
            boost::asio::write(
                peer,
                boost::asio::buffer(frame),
                error
            );
            if (error)
                ++transportFailures;
            peer.close(error);
            const auto end = Clock::now() + 60ms;
            while (Clock::now() < end)
            {
                Tcp::socket replay(legacyIo);
                listener.accept(replay, error);
                if (!error)
                {
                    ++requests;
                    replay.close(error);
                }
                std::this_thread::sleep_for(1ms);
            }
        }
    );
    Client client(server.io.get_executor(), legacyEndpoint);
    auto promise = std::make_shared<
        std::promise<arena::rpc::Response>>();
    auto future = promise->get_future();
    auto accepted = client.call(
        request(),
        Options{},
        [promise](auto reply)
        { promise->set_value(std::move(reply)); }
    );
    const bool completed = future.wait_for(2s) ==
                           std::future_status::ready;
    if (!completed && accepted)
        accepted->cancel();
    legacy.join();
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(completed);
    const auto output = future.get();
    EXPECT_EQ(output.status(), arena::rpc::INCOMPATIBLE_VERSION);
    EXPECT_FALSE(output.retryable());
    EXPECT_EQ(requests, 1);
    EXPECT_EQ(transportFailures, 0);
    EXPECT_EQ(client.inflight(), 0);
}
arena::rpc::Response exchange(
    Client& client, arena::rpc::Request input, Options options = {}
)
{
    auto promise = std::make_shared<
        std::promise<arena::rpc::Response>>();
    auto future = promise->get_future();
    const auto accepted = client.call(
        std::move(input),
        options,
        [promise](auto output)
        { promise->set_value(std::move(output)); }
    );
    if (!accepted)
    {
        ADD_FAILURE() << "reuse call rejected: " << accepted.error();
        return response(accepted.error());
    }
    if (future.wait_for(2s) != std::future_status::ready)
    {
        accepted->cancel();
        ADD_FAILURE() << "reuse call did not finish";
        return response(arena::rpc::INTERNAL);
    }
    return future.get();
}

TEST(
    RpcServerTest,
    ThousandSequentialOptInCallsUseOneSocketAndFreshContexts
)
{
    const auto baseline = descriptors();
    {
        auto configured = config();
        configured.allowConnectionReuse = true;
        configured.readTimeout = 1000ms;
        std::atomic<int> calls{0};
        RunningServer server(
            configured,
            {{"auth.echo",
              [&](auto input, auto context, auto complete
              ) -> Server::Cancellation
              {
                  EXPECT_EQ(
                      context.correlationId,
                      input.correlation_id()
                  );
                  EXPECT_EQ(
                      context.servicePath,
                      (std::vector<std::string>{"lobby", "auth"})
                  );
                  EXPECT_GT(context.deadline, Clock::now());
                  ++calls;
                  auto output = response();
                  output.set_payload(input.payload());
                  complete(output);
                  complete(response(arena::rpc::INTERNAL));
                  return {};
              }}},
            3
        );
        Client client(
            server.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), server.port()},
            8,
            nullptr,
            Client::Config{1, 500ms}
        );
        for (int index = 0; index != 1000; ++index)
        {
            auto input = request();
            input.set_payload(std::to_string(index));
            input.set_correlation_id(
                "reuse-" + std::to_string(index)
            );
            const auto output = exchange(client, std::move(input));
            ASSERT_EQ(output.status(), arena::rpc::OK);
            ASSERT_EQ(output.payload(), std::to_string(index));
            ASSERT_EQ(
                output.correlation_id(),
                "reuse-" + std::to_string(index)
            );
            ASSERT_TRUE(output.keep_alive());
        }
        EXPECT_EQ(calls.load(), 1000);
        EXPECT_EQ(server.server->stats().accepted, 1000);
        EXPECT_EQ(server.server->stats().completed, 1000);
        EXPECT_EQ(client.stats().opened, 1);
        EXPECT_EQ(client.stats().reused, 999);
        EXPECT_EQ(client.stats().idleConnections, 1);
        EXPECT_EQ(server.server->stats().peers, 1);
        client.stop();
        server.server->stop();
        ASSERT_TRUE(until(
            [&] {
                return client.stats().stopped &&
                       server.server->stats().stopped;
            }
        ));
        EXPECT_EQ(client.stats().physicalCalls, 0);
        EXPECT_EQ(client.stats().physicalConnections, 0);
        EXPECT_EQ(client.stats().pendingIdleHandlers, 0);
        EXPECT_EQ(server.server->stats().pendingHandlers, 0);
        EXPECT_EQ(server.server->stats().physicalPeers, 0);
        EXPECT_EQ(server.server->stats().physicalJobs, 0);
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RpcServerTest,
    EitherDefaultOptOutKeepsUnaryCloseEvenForHandlerSuppliedAck
)
{
    for (const bool serverOptIn : {false, true})
    {
        auto configured = config();
        configured.allowConnectionReuse = serverOptIn;
        RunningServer server(
            configured,
            {{"auth.echo",
              [](auto, auto, auto complete) -> Server::Cancellation
              {
                  auto output = response();
                  output.set_keep_alive(true);
                  complete(std::move(output));
                  return {};
              }}}
        );
        Client client(
            server.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), server.port()},
            4,
            nullptr,
            Client::Config{serverOptIn ? 0u : 1u, 100ms}
        );
        for (int index = 0; index != 3; ++index)
        {
            const auto output = exchange(client, request());
            EXPECT_EQ(output.status(), arena::rpc::OK);
            EXPECT_FALSE(output.keep_alive());
        }
        EXPECT_EQ(client.stats().opened, 3);
        EXPECT_EQ(client.stats().reused, 0);
        EXPECT_EQ(client.stats().idleConnections, 0);
        client.stop();
        ASSERT_TRUE(until([&] { return client.stats().stopped; }));
    }
}

TEST(
    RpcServerTest,
    SequentialCyclesRevalidateAuthenticationMetadataAndDeadline
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    std::atomic<int> calls{0};
    RunningServer server(configured, echo(&calls));
    const std::vector<std::pair<
        std::function<void(arena::rpc::Request&)>,
        arena::rpc::Status>>
        invalid{
            {[](auto& input)
             { input.set_service_token(std::string(32, 'x')); },
             arena::rpc::UNAUTHENTICATED},
            {[](auto& input) { input.set_target_service("room"); },
             arena::rpc::INVALID_ARGUMENT},
            {[](auto& input) { input.set_protocol_version(99); },
             arena::rpc::INCOMPATIBLE_VERSION},
            {[](auto& input) { input.add_service_path("auth"); },
             arena::rpc::CALL_CYCLE},
            {[](auto& input) { input.set_deadline_unix_ms(1); },
             arena::rpc::DEADLINE_EXCEEDED}};
    for (const auto& [mutate, status] : invalid)
    {
        RawPeer peer(server.port());
        auto input = request();
        input.set_keep_alive(true);
        peer.send(input);
        auto first = peer.receive();
        ASSERT_TRUE(first);
        ASSERT_TRUE(first->keep_alive());
        input = request();
        input.set_request_id(72);
        input.set_correlation_id("fresh-second-cycle");
        input.set_keep_alive(true);
        mutate(input);
        peer.send(input);
        const auto second = peer.receive();
        ASSERT_TRUE(second);
        EXPECT_EQ(second->request_id(), 72);
        EXPECT_EQ(second->correlation_id(), "fresh-second-cycle");
        EXPECT_EQ(second->status(), status);
        EXPECT_FALSE(second->keep_alive());
        EXPECT_TRUE(peer.eof());
    }
    EXPECT_EQ(calls.load(), 5);
    EXPECT_EQ(server.server->stats().accepted, 5);
}

TEST(RpcServerTest, IdleCacheIsGlobalAcrossExactRoutesAndExpires)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    RunningServer first(configured, echo());
    RunningServer second(configured, echo());
    Client client(
        first.io.get_executor(),
        {boost::asio::ip::address_v4::loopback(), first.port()},
        4,
        nullptr,
        Client::Config{1, 200ms}
    );
    ASSERT_EQ(exchange(client, request()).status(), arena::rpc::OK);
    Options other;
    other.endpoint = Tcp::endpoint(
        boost::asio::ip::address_v4::loopback(),
        second.port()
    );
    ASSERT_EQ(
        exchange(client, request(), other).status(),
        arena::rpc::OK
    );
    ASSERT_TRUE(until([&] { return first.server->stats().peers == 0; }
    ));
    EXPECT_EQ(client.stats().idleConnections, 1);
    EXPECT_LE(client.stats().physicalConnections, 5);
    ASSERT_EQ(exchange(client, request()).status(), arena::rpc::OK);
    EXPECT_EQ(client.stats().opened, 3);
    EXPECT_EQ(client.stats().reused, 0);
    ASSERT_TRUE(
        until([&] { return client.stats().physicalConnections == 0; })
    );
    EXPECT_EQ(client.stats().idleConnections, 0);
    EXPECT_EQ(client.stats().pendingIdleHandlers, 0);
    client.stop();
    ASSERT_TRUE(until([&] { return client.stats().stopped; }));
}

TEST(
    RpcServerTest,
    IdlePeersConsumeServerCapacityWithoutHiddenCheckoutQueueOrRetry
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    configured.maxPeers = 1;
    configured.readTimeout = 1000ms;
    std::atomic<int> calls{0};
    RunningServer server(configured, echo(&calls));
    const Tcp::endpoint target(
        boost::asio::ip::address_v4::loopback(),
        server.port()
    );
    Client first(
        server.io.get_executor(),
        target,
        2,
        nullptr,
        Client::Config{1, 500ms}
    );
    Client second(
        server.io.get_executor(),
        target,
        2,
        nullptr,
        Client::Config{1, 500ms}
    );
    ASSERT_EQ(exchange(first, request()).status(), arena::rpc::OK);
    const auto rejected = exchange(second, request());
    EXPECT_NE(rejected.status(), arena::rpc::OK);
    EXPECT_EQ(calls.load(), 1);
    EXPECT_EQ(second.stats().opened, 1);
    EXPECT_EQ(second.stats().reused, 0);
    EXPECT_EQ(second.inflight(), 0);
    EXPECT_LE(server.server->stats().physicalPeers, 1);
    EXPECT_GE(server.server->stats().rejected, 1);
    first.stop();
    ASSERT_TRUE(until(
        [&]
        {
            return first.stats().stopped &&
                   server.server->stats().physicalPeers == 0;
        }
    ));
    // Only a new caller admission may try again after capacity is
    // available.
    ASSERT_EQ(exchange(second, request()).status(), arena::rpc::OK);
    EXPECT_EQ(calls.load(), 2);
    EXPECT_EQ(second.stats().opened, 2);
    second.stop();
    ASSERT_TRUE(until([&] { return second.stats().stopped; }));
}

TEST(
    RpcServerTest,
    OldCancellationCannotTouchNewCycleAndStopWaitsForRealHeldJob
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    std::mutex mutex;
    Server::Completion held;
    std::atomic<int> cancellations{0};
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto input, auto, auto complete) -> Server::Cancellation
          {
              if (input.payload() == "held")
              {
                  std::lock_guard lock(mutex);
                  held = std::move(complete);
                  return [&] { ++cancellations; };
              }
              complete(response());
              return {};
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (held)
        {
            auto complete = std::move(held);
            complete(response());
        }
    };
    Client client(
        server.io.get_executor(),
        {boost::asio::ip::address_v4::loopback(), server.port()},
        4,
        nullptr,
        Client::Config{1, 500ms}
    );
    std::promise<void> warm;
    auto warmDone = warm.get_future();
    auto old = client.call(
        request(),
        {},
        [&](auto output)
        {
            EXPECT_EQ(output.status(), arena::rpc::OK);
            warm.set_value();
        }
    );
    ASSERT_TRUE(old);
    ASSERT_EQ(warmDone.wait_for(2s), std::future_status::ready);
    ASSERT_TRUE(until([&]
                      { return client.stats().physicalCalls == 0; }));
    auto input = request();
    input.set_payload("held");
    std::atomic<int> replies{0};
    auto current = client.call(
        std::move(input),
        {},
        [&](auto output)
        {
            EXPECT_EQ(output.status(), arena::rpc::CANCELLED);
            ++replies;
        }
    );
    ASSERT_TRUE(current);
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 1; })
    );
    old->cancel();
    EXPECT_EQ(replies.load(), 0);
    EXPECT_EQ(client.stats().opened, 1);
    EXPECT_EQ(client.stats().reused, 1);
    client.stop();
    server.server->stop();
    ASSERT_TRUE(until(
        [&]
        {
            return replies.load() == 1 && cancellations.load() == 1 &&
                   client.stats().stopped;
        }
    ));
    EXPECT_EQ(server.server->stats().active, 1);
    EXPECT_FALSE(server.server->stats().stopped);
    server.release();
    ASSERT_TRUE(until([&] { return server.server->stats().stopped; })
    );
    EXPECT_EQ(server.server->stats().completed, 2);
    EXPECT_EQ(server.server->stats().pendingHandlers, 0);
    EXPECT_EQ(server.server->stats().physicalPeers, 0);
}

TEST(
    RpcServerTest, EarlyPipelinedBytesPoisonReuseBeforeAcknowledgement
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    std::mutex mutex;
    Server::Completion held;
    std::atomic<int> cancellations{0};
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              std::lock_guard lock(mutex);
              held = std::move(complete);
              return [&] { ++cancellations; };
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        if (held)
        {
            auto complete = std::move(held);
            complete(response());
        }
    };
    RawPeer peer(server.port());
    auto input = request();
    input.set_keep_alive(true);
    peer.send(input);
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 1; })
    );
    const char byte = 'x';
    boost::asio::write(peer.socket, boost::asio::buffer(&byte, 1));
    ASSERT_TRUE(until(
        [&]
        {
            return cancellations.load() == 1 &&
                   server.server->stats().peers == 0;
        }
    ));
    EXPECT_TRUE(peer.eof());
    EXPECT_EQ(server.server->stats().active, 1);
    server.release();
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 0; })
    );
    EXPECT_EQ(server.server->stats().accepted, 1);
    EXPECT_EQ(server.server->stats().completed, 1);
}

TEST(
    RpcServerTest,
    ConcurrentCallsHaveExclusiveSocketsAndNoAcquisitionQueue
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    configured.maxActive = 2;
    configured.maxPeers = 2;
    std::mutex mutex;
    std::vector<Server::Completion> held;
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              std::lock_guard lock(mutex);
              held.push_back(std::move(complete));
              return {};
          }}}
    );
    server.release = [&]
    {
        std::lock_guard lock(mutex);
        for (auto& complete : held)
            if (complete)
            {
                auto release = std::move(complete);
                release(response());
            }
    };
    Client client(
        server.io.get_executor(),
        {boost::asio::ip::address_v4::loopback(), server.port()},
        2,
        nullptr,
        Client::Config{2, 500ms}
    );
    std::atomic<int> callbacks{0};
    auto first = client.call(
        request(),
        {},
        [&](auto output)
        {
            EXPECT_EQ(output.status(), arena::rpc::OK);
            ++callbacks;
        }
    );
    auto second = client.call(
        request(),
        {},
        [&](auto output)
        {
            EXPECT_EQ(output.status(), arena::rpc::OK);
            ++callbacks;
        }
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    ASSERT_TRUE(
        until([&] { return server.server->stats().active == 2; })
    );
    auto rejected = client.call(
        request(),
        {},
        [&](auto) { ADD_FAILURE() << "rejection queued a callback"; }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), arena::rpc::OVERLOADED);
    EXPECT_EQ(client.stats().opened, 2);
    EXPECT_EQ(client.stats().reused, 0);
    EXPECT_EQ(server.server->stats().peers, 2);
    EXPECT_EQ(callbacks.load(), 0);
    server.release();
    ASSERT_TRUE(until(
        [&] {
            return callbacks.load() == 2 &&
                   client.stats().physicalCalls == 0;
        }
    ));
    EXPECT_EQ(client.stats().idleConnections, 2);
    EXPECT_EQ(client.stats().physicalConnections, 2);
    EXPECT_EQ(server.server->stats().accepted, 2);
    client.stop();
    server.server->stop();
    ASSERT_TRUE(until(
        [&] {
            return client.stats().stopped &&
                   server.server->stats().stopped;
        }
    ));
}

TEST(
    RpcServerTest,
    ReusedCallCancellationAndDeadlineCloseWithoutRetryAndRetainActualLoan
)
{
    for (const bool cancel : {true, false})
    {
        auto configured = config();
        configured.allowConnectionReuse = true;
        std::mutex mutex;
        Server::Completion held;
        std::atomic<int> cancellations{0};
        RunningServer server(
            configured,
            {{"auth.echo",
              [&](auto input, auto, auto complete
              ) -> Server::Cancellation
              {
                  if (input.payload() == "held")
                  {
                      std::lock_guard lock(mutex);
                      held = std::move(complete);
                      return [&] { ++cancellations; };
                  }
                  complete(response());
                  return {};
              }}}
        );
        server.release = [&]
        {
            std::lock_guard lock(mutex);
            if (held)
            {
                auto release = std::move(held);
                release(response());
            }
        };
        Client client(
            server.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), server.port()},
            2,
            nullptr,
            Client::Config{1, 500ms}
        );
        ASSERT_EQ(
            exchange(client, request()).status(),
            arena::rpc::OK
        );
        ASSERT_TRUE(
            until([&] { return client.stats().physicalCalls == 0; })
        );
        auto input = request();
        input.set_payload("held");
        Options options;
        options.timeout = cancel ? 1000ms : 60ms;
        std::atomic<int> callbacks{0};
        auto accepted = client.call(
            std::move(input),
            options,
            [&](auto output)
            {
                EXPECT_EQ(
                    output.status(),
                    cancel ? arena::rpc::CANCELLED
                           : arena::rpc::DEADLINE_EXCEEDED
                );
                EXPECT_FALSE(output.retryable());
                EXPECT_FALSE(output.keep_alive());
                ++callbacks;
            }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(
            until([&] { return server.server->stats().active == 1; })
        );
        if (cancel)
            accepted->cancel();
        ASSERT_TRUE(until(
            [&]
            {
                return callbacks.load() == 1 &&
                       cancellations.load() == 1 &&
                       client.stats().physicalCalls == 0 &&
                       client.stats().physicalConnections == 0;
            }
        ));
        EXPECT_EQ(client.stats().opened, 1);
        EXPECT_EQ(client.stats().reused, 1);
        EXPECT_EQ(server.server->stats().accepted, 2);
        EXPECT_EQ(server.server->stats().active, 1);
        EXPECT_EQ(server.server->stats().completed, 1);
        server.release();
        ASSERT_TRUE(
            until([&] { return server.server->stats().active == 0; })
        );
        ASSERT_EQ(
            exchange(client, request()).status(),
            arena::rpc::OK
        );
        EXPECT_EQ(client.stats().opened, 2);
        EXPECT_EQ(server.server->stats().accepted, 3);
        client.stop();
        server.server->stop();
        ASSERT_TRUE(until(
            [&] {
                return client.stats().stopped &&
                       server.server->stats().stopped;
            }
        ));
        EXPECT_EQ(callbacks.load(), 1);
    }
}

TEST(
    RpcServerTest,
    IgnoredMetadataAndReservedSlackDoNotEnterBoundedCompletionStorage
)
{
    for (const bool reuse : {false, true})
    {
        auto configured = config();
        configured.maxFrame = 128;
        configured.allowConnectionReuse = reuse;
        RunningServer server(
            configured,
            {{"auth.echo",
              [](auto input, auto, auto complete
              ) -> Server::Cancellation
              {
                  auto output = response();
                  output.set_request_id(
                      std::numeric_limits<std::uint64_t>::max()
                  );
                  output.set_protocol_version(99);
                  output.set_keep_alive(true);
                  output.set_correlation_id(
                      std::string(Client::maxFrame + 1, 'm')
                  );
                  output.mutable_payload()->reserve(4 * 1024 * 1024);
                  output.set_payload(
                      input.payload() == "oversized"
                          ? std::string(129, 'x')
                      : input.payload() == "final-bound"
                          ? std::string(118, 'f')
                          : "kept"
                  );
                  complete(std::move(output));
                  return {};
              }}}
        );
        Client client(
            server.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), server.port()},
            4,
            nullptr,
            Client::Config{reuse ? 1u : 0u, 500ms}
        );
        for (int index = 0; index != 2; ++index)
        {
            auto output = exchange(client, request());
            ASSERT_EQ(output.status(), arena::rpc::OK);
            EXPECT_EQ(output.payload(), "kept");
            EXPECT_EQ(output.correlation_id(), "server-contract");
            EXPECT_EQ(output.protocol_version(), protocolVersion);
            EXPECT_NE(
                output.request_id(),
                std::numeric_limits<std::uint64_t>::max()
            );
            EXPECT_EQ(output.keep_alive(), reuse);
        }
        EXPECT_EQ(client.stats().opened, reuse ? 1 : 2);
        EXPECT_EQ(client.stats().reused, reuse ? 1 : 0);
        auto input = request();
        for (const auto kind : {"oversized", "final-bound"})
        {
            input = request();
            input.set_payload(kind);
            const auto oversized = exchange(client, std::move(input));
            EXPECT_EQ(oversized.status(), arena::rpc::INTERNAL);
            EXPECT_TRUE(oversized.payload().empty());
            EXPECT_FALSE(oversized.keep_alive());
        }
        client.stop();
        server.server->stop();
        ASSERT_TRUE(until(
            [&] {
                return client.stats().stopped &&
                       server.server->stats().stopped;
            }
        ));
        EXPECT_EQ(server.server->stats().physicalJobs, 0);
    }
}

TEST(
    RpcServerTest,
    PhysicalJobCreditOutlivesDeadlineHandlerAndCancellationCapture
)
{
    auto configured = config();
    configured.allowConnectionReuse = true;
    configured.maxActive = 1;
    Server* owner = nullptr;
    std::atomic<int> released{0};
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto, auto, auto complete) -> Server::Cancellation
          {
              auto tail = std::shared_ptr<int>(
                  new int(0),
                  [&](int* value)
                  {
                      EXPECT_EQ(owner->stats().physicalJobs, 1);
                      EXPECT_EQ(owner->stats().active, 0);
                      if (owner->stats().stopping)
                          EXPECT_FALSE(owner->stats().stopped);
                      delete value;
                      ++released;
                  }
              );
              complete(response());
              return [tail] {};
          }}}
    );
    owner = server.server.get();
    Client client(
        server.io.get_executor(),
        {boost::asio::ip::address_v4::loopback(), server.port()},
        4,
        nullptr,
        Client::Config{1, 500ms}
    );
    for (int index = 1; index <= 2; ++index)
    {
        ASSERT_EQ(
            exchange(client, request()).status(),
            arena::rpc::OK
        );
        ASSERT_TRUE(until(
            [&]
            {
                return released.load() == index &&
                       owner->stats().physicalJobs == 0;
            }
        ));
    }
    EXPECT_EQ(client.stats().opened, 1);
    EXPECT_EQ(client.stats().reused, 1);
    client.stop();
    owner->stop();
    ASSERT_TRUE(until(
        [&]
        { return client.stats().stopped && owner->stats().stopped; }
    ));
    EXPECT_EQ(owner->stats().physicalJobs, 0);
}

TEST(
    RpcServerTest,
    CompletedPartialResponseRetainsCaptureAndAdmissionUntilTransportDrain
)
{
    const auto baseline = descriptors();
    {
        std::mutex mutex;
        Server::Completion pending;
        std::atomic<int> calls{0}, cancellations{0}, released{0},
            acceptedFd{-1};
        std::atomic<std::uint64_t> acceptedInode{0};
        Server* owner = nullptr;
        auto configured = config();
        configured.maxActive = 1;
        configured.maxPeers = 4;
        configured.maxBudget = 5s;
        configured.writeTimeout = 1000ms;
        RunningServer server(
            configured,
            {{"auth.echo",
              [&](auto, auto, auto complete) -> Server::Cancellation
              {
                  ++calls;
                  auto resource = std::shared_ptr<int>(
                      new int(0),
                      [&](int* value)
                      {
                          EXPECT_EQ(owner->stats().active, 0);
                          EXPECT_EQ(owner->stats().physicalJobs, 1);
                          EXPECT_FALSE(owner->stats().stopped);
                          struct stat current
                          {
                          };
                          const int status = ::fstat(
                              acceptedFd.load(),
                              &current
                          );
                          EXPECT_TRUE(
                              status == -1 ||
                              static_cast<std::uint64_t>(
                                  current.st_ino
                              ) != acceptedInode.load()
                          );
                          delete value;
                          ++released;
                      }
                  );
                  {
                      std::lock_guard lock(mutex);
                      pending = std::move(complete);
                  }
                  return [resource, &cancellations]
                  { ++cancellations; };
              }}}
        );
        owner = server.server.get();
        server.release = [&]
        {
            Server::Completion finish;
            {
                std::lock_guard lock(mutex);
                finish = std::move(pending);
            }
            if (finish)
                finish(response());
        };
        RawPeer peer(server.port(), true);
        peer.send(request(5s));
        ASSERT_TRUE(until(
            [&]
            {
                std::lock_guard lock(mutex);
                return static_cast<bool>(pending);
            }
        ));
        const int descriptor = acceptedDescriptor(
            server.port(),
            peer
        );
        ASSERT_GE(descriptor, 0);
        struct stat identity
        {
        };
        ASSERT_EQ(::fstat(descriptor, &identity), 0);
        acceptedFd.store(descriptor);
        acceptedInode.store(static_cast<std::uint64_t>(identity.st_ino
        ));
        const int smallSendBuffer = 4096;
        ASSERT_EQ(
            ::setsockopt(
                descriptor,
                SOL_SOCKET,
                SO_SNDBUF,
                &smallSendBuffer,
                sizeof(smallSendBuffer)
            ),
            0
        );
        Server::Completion finish;
        {
            std::lock_guard lock(mutex);
            finish = std::move(pending);
        }
        auto output = response();
        output.set_payload(std::string(240 * 1024, 'r'));
        finish(std::move(output));
        ASSERT_TRUE(until([&]
                          { return owner->stats().completed == 1; }));
        ASSERT_TRUE(
            until([&] { return peer.socket.available() > 0; }, 250ms)
        );
        // The client never reads and its small receive window cannot
        // absorb this frame. Give canceled job timers a turn; the
        // socket response is still incomplete.
        std::this_thread::sleep_for(20ms);
        ASSERT_EQ(owner->stats().peers, 1);
        EXPECT_GT(peer.socket.available(), 0);
        EXPECT_LT(peer.socket.available(), 240u * 1024u);
        EXPECT_EQ(owner->stats().active, 0);
        EXPECT_EQ(owner->stats().physicalJobs, 1);
        EXPECT_EQ(released.load(), 0);
        EXPECT_EQ(
            nativeCall(server, request()).status(),
            arena::rpc::OVERLOADED
        );
        EXPECT_EQ(calls.load(), 1);
        owner->stop(50ms);
        EXPECT_FALSE(owner->stats().stopped);
        ASSERT_TRUE(until([&] { return owner->stats().stopped; }));
        EXPECT_EQ(released.load(), 1);
        EXPECT_EQ(cancellations.load(), 0);
        EXPECT_EQ(owner->stats().physicalJobs, 0);
        EXPECT_EQ(owner->stats().physicalPeers, 0);
        EXPECT_EQ(owner->stats().pendingHandlers, 0);
        peer.close();
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RpcServerTest,
    CancellationCaptureSurvivesDeadlineOrDisconnectUntilRealCompletion
)
{
    for (const bool deadline : {false, true})
    {
        std::mutex mutex;
        Server::Completion pending;
        std::atomic<int> cancellations{0}, released{0};
        Server* owner = nullptr;
        auto configured = config();
        configured.maxActive = 1;
        configured.maxBudget = 5s;
        RunningServer server(
            configured,
            {{"auth.echo",
              [&](auto, auto, auto complete) -> Server::Cancellation
              {
                  auto resource = std::shared_ptr<int>(
                      new int(0),
                      [&](int* value)
                      {
                          EXPECT_EQ(owner->stats().active, 0);
                          EXPECT_EQ(owner->stats().physicalJobs, 1);
                          EXPECT_FALSE(owner->stats().stopped);
                          delete value;
                          ++released;
                      }
                  );
                  {
                      std::lock_guard lock(mutex);
                      pending = std::move(complete);
                  }
                  return [resource, &cancellations]
                  { ++cancellations; };
              }}}
        );
        owner = server.server.get();
        server.release = [&]
        {
            Server::Completion finish;
            {
                std::lock_guard lock(mutex);
                finish = std::move(pending);
            }
            if (finish)
                finish(response());
        };
        RawPeer peer(server.port());
        peer.send(request(deadline ? 100ms : 5s));
        ASSERT_TRUE(until(
            [&]
            {
                std::lock_guard lock(mutex);
                return static_cast<bool>(pending);
            }
        ));
        if (deadline)
        {
            const auto output = peer.receive();
            ASSERT_TRUE(output);
            EXPECT_EQ(
                output->status(),
                arena::rpc::DEADLINE_EXCEEDED
            );
            EXPECT_FALSE(output->keep_alive());
        }
        else
            peer.close();
        ASSERT_TRUE(until([&] { return cancellations.load() == 1; }));
        std::this_thread::sleep_for(10ms);
        EXPECT_EQ(released.load(), 0);
        EXPECT_EQ(owner->stats().active, 1);
        EXPECT_EQ(owner->stats().physicalJobs, 1);
        owner->stop();
        EXPECT_FALSE(owner->stats().stopped);
        server.release();
        ASSERT_TRUE(until([&] { return owner->stats().stopped; }));
        EXPECT_EQ(released.load(), 1);
        EXPECT_EQ(cancellations.load(), 1);
        EXPECT_EQ(owner->stats().accepted, 1);
        EXPECT_EQ(owner->stats().completed, 1);
        EXPECT_EQ(owner->stats().physicalJobs, 0);
        EXPECT_EQ(owner->stats().pendingHandlers, 0);
        peer.close();
    }
}

TEST(
    RpcServerTest,
    ReuseRetiresPreviousResponseLoanBeforeTheNextRequest
)
{
    std::atomic<int> calls{0}, released{0}, cancellations{0};
    Server* owner = nullptr;
    auto configured = config();
    configured.allowConnectionReuse = true;
    configured.maxActive = 1;
    RunningServer server(
        configured,
        {{"auth.echo",
          [&](auto input, auto, auto complete) -> Server::Cancellation
          {
              EXPECT_EQ(released.load(), calls.load());
              ++calls;
              auto resource = std::shared_ptr<int>(
                  new int(0),
                  [&](int* value)
                  {
                      EXPECT_EQ(owner->stats().active, 0);
                      EXPECT_EQ(owner->stats().physicalJobs, 1);
                      EXPECT_FALSE(owner->stats().stopped);
                      delete value;
                      ++released;
                  }
              );
              auto output = response();
              output.set_payload(input.payload());
              complete(std::move(output));
              return [resource, &cancellations] { ++cancellations; };
          }}}
    );
    owner = server.server.get();
    RawPeer peer(server.port());
    for (unsigned index = 1; index <= 5; ++index)
    {
        auto input = request();
        input.set_keep_alive(true);
        input.set_request_id(index);
        input.set_correlation_id(
            "response-loan-" + std::to_string(index)
        );
        input.set_payload(
            std::string(208, static_cast<char>('a' + index))
        );
        peer.send(input);
        const auto output = peer.receive();
        ASSERT_TRUE(output);
        EXPECT_EQ(output->status(), arena::rpc::OK);
        EXPECT_TRUE(output->keep_alive());
        EXPECT_EQ(output->request_id(), index);
        EXPECT_EQ(output->correlation_id(), input.correlation_id());
        EXPECT_EQ(output->payload(), input.payload());
        ASSERT_TRUE(until(
            [&]
            {
                return released.load() == static_cast<int>(index) &&
                       owner->stats().physicalJobs == 0;
            }
        ));
        EXPECT_EQ(owner->stats().peers, 1);
    }
    EXPECT_EQ(cancellations.load(), 0);
    EXPECT_EQ(owner->stats().accepted, 5);
    EXPECT_EQ(owner->stats().completed, 5);
    peer.close();
    owner->stop();
    ASSERT_TRUE(until([&] { return owner->stats().stopped; }));
    EXPECT_EQ(owner->stats().physicalJobs, 0);
    EXPECT_EQ(owner->stats().physicalPeers, 0);
    EXPECT_EQ(owner->stats().pendingHandlers, 0);
}

Server::Config strictWireConfig()
{
    auto result = config();
    result.strictRequestWire = true;
    result.maxPeers = result.maxActive = 1;
    result.maxFrame = 17404;
    return result;
}

TEST(
    RpcServerTest,
    W3cTraceParentFollowsTrustedContextAcrossReusedNativeChildCalls
)
{
    const std::string first =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-ff";
    const std::string second =
        "00-11111111111111111111111111111111-2222222222222222-fe";
    const auto firstParent = tracing::parseTraceParent(first);
    const auto secondParent = tracing::parseTraceParent(second);
    ASSERT_TRUE(firstParent);
    ASSERT_TRUE(secondParent);
    const auto baseline = descriptors();
    struct Observation
    {
        std::string service, wire;
        Context context;
    };
    std::mutex observationMutex;
    std::vector<Observation> observed;
    const auto observe = [&](std::string service,
                             const auto& input,
                             const Context& context)
    {
        std::lock_guard lock(observationMutex);
        observed.push_back(
            {std::move(service), input.traceparent(), context}
        );
    };
    {
        auto storageConfig = config();
        storageConfig.service = "storage";
        storageConfig.callerTokens = {{"auth", std::string(32, 't')}};
        storageConfig.strictRequestWire = true;
        storageConfig.allowConnectionReuse = true;
        storageConfig.readTimeout = 1000ms;
        RunningServer storage(
            storageConfig,
            {{"storage.echo",
              [&](auto input, Context context, auto complete
              ) -> Server::Cancellation
              {
                  observe("storage", input, context);
                  auto output = response();
                  output.set_payload(input.payload());
                  complete(std::move(output));
                  return {};
              }}}
        );
        Client child(
            storage.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), storage.port()},
            4,
            nullptr,
            Client::Config{1, 500ms}
        );
        auto authConfig = config();
        authConfig.strictRequestWire = true;
        authConfig.allowConnectionReuse = true;
        authConfig.readTimeout = 1000ms;
        RunningServer auth(
            authConfig,
            {{"auth.forward",
              [&](auto input, Context context, auto complete
              ) -> Server::Cancellation
              {
                  observe("auth", input, context);
                  auto forwarded = request();
                  forwarded.set_method("storage.echo");
                  forwarded.set_caller_service("auth");
                  forwarded.set_target_service("storage");
                  forwarded.set_service_token(std::string(32, 't'));
                  forwarded.set_payload(input.payload());
                  Options options;
                  options.context = std::move(context);
                  const auto admitted = child.call(
                      std::move(forwarded),
                      options,
                      [complete](auto output) mutable
                      { complete(std::move(output)); }
                  );
                  if (!admitted)
                  {
                      complete(response(admitted.error()));
                      return {};
                  }
                  return [call = *admitted] { call.cancel(); };
              }}}
        );
        Client caller(
            auth.io.get_executor(),
            {boost::asio::ip::address_v4::loopback(), auth.port()},
            4,
            nullptr,
            Client::Config{1, 500ms}
        );
        for (unsigned index = 0; index < 3; ++index)
        {
            const auto
                parent = index == 1
                             ? std::optional<tracing::TraceParent>{}
                             : (index == 0 ? firstParent
                                           : secondParent);
            const auto correlation = "legacy-parent-" +
                                     std::to_string(index);
            Options options;
            options.context = Context{
                Clock::now() + 1s,
                correlation,
                {"lobby"},
                {},
                parent};
            auto input = request();
            input.set_method("auth.forward");
            input.set_payload("call-" + std::to_string(index));
            // A trusted absent context must erase a reused message's
            // old wire parent, and a new parent must replace it.
            input.set_traceparent(first);
            const auto output = exchange(caller, input, options);
            ASSERT_EQ(output.status(), arena::rpc::OK);
            EXPECT_EQ(output.payload(), input.payload());
            EXPECT_EQ(output.correlation_id(), correlation);
            std::lock_guard lock(observationMutex);
            ASSERT_EQ(observed.size(), (index + 1) * 2);
            for (unsigned hop = 0; hop < 2; ++hop)
            {
                const auto& item = observed[index * 2 + hop];
                EXPECT_EQ(item.service, hop ? "storage" : "auth");
                EXPECT_EQ(
                    item.wire,
                    parent ? std::string(parent->view()) : ""
                );
                ASSERT_EQ(
                    item.context.traceParent.has_value(),
                    parent.has_value()
                );
                if (parent)
                {
                    EXPECT_EQ(
                        item.context.traceParent->view(),
                        parent->view()
                    );
                }
                EXPECT_EQ(item.context.correlationId, correlation);
                EXPECT_EQ(
                    item.context.servicePath,
                    hop ? (std::vector<std::string>{
                              "lobby",
                              "auth",
                              "storage"})
                        : (std::vector<std::string>{"lobby", "auth"})
                );
                EXPECT_GT(item.context.deadline, Clock::now());
            }
        }
        EXPECT_EQ(caller.stats().opened, 1U);
        EXPECT_EQ(caller.stats().reused, 2U);
        EXPECT_EQ(child.stats().opened, 1U);
        EXPECT_EQ(child.stats().reused, 2U);
        caller.stop();
        child.stop();
        auth.server->stop();
        storage.server->stop();
        ASSERT_TRUE(until(
            [&]
            {
                return caller.stats().stopped &&
                       child.stats().stopped &&
                       auth.server->stats().stopped &&
                       storage.server->stats().stopped;
            }
        ));
        EXPECT_EQ(caller.stats().physicalCalls, 0U);
        EXPECT_EQ(child.stats().physicalCalls, 0U);
        EXPECT_EQ(auth.server->stats().physicalJobs, 0U);
        EXPECT_EQ(storage.server->stats().physicalJobs, 0U);
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RpcServerTest,
    AuthenticatedServerSpanOwnsDownstreamContextAndResult
)
{
    using arena::logging::WriteResult;
    using arena::logging::WriteState;
    constexpr std::string_view incoming =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const auto parent = tracing::parseTraceParent(incoming);
    ASSERT_TRUE(parent);
    std::mutex witnessMutex;
    std::vector<tracing::TraceParent> handedOff;
    std::vector<std::string> records;
    auto configured = config();
    configured.tracer = std::make_shared<tracing::Tracer>(
        tracing::Service::Auth,
        [&](std::string_view record)
        {
            std::lock_guard lock(witnessMutex);
            records.emplace_back(record);
            return WriteResult{record.size(), WriteState::Progress};
        }
    );
    RunningServer server(
        std::move(configured),
        {{"auth.echo",
          [&](auto input, auto context, auto complete)
          {
              if (context.traceParent)
              {
                  std::lock_guard lock(witnessMutex);
                  handedOff.push_back(*context.traceParent);
              }
              complete(response(
                  input.payload() == "refused"
                      ? arena::rpc::UNAVAILABLE
                      : arena::rpc::OK
              ));
              return Server::Cancellation{};
          }}}
    );
    for (const auto status :
         {arena::rpc::OK, arena::rpc::UNAVAILABLE})
    {
        RawPeer peer(server.port());
        auto input = request();
        input.set_traceparent(incoming.data(), incoming.size());
        if (status != arena::rpc::OK)
            input.set_payload("refused");
        peer.send(input);
        const auto output = peer.receive();
        ASSERT_TRUE(output);
        EXPECT_EQ(output->status(), status);
    }
    {
        RawPeer peer(server.port());
        peer.send(request());
        ASSERT_TRUE(peer.receive());
    }
    std::lock_guard lock(witnessMutex);
    ASSERT_EQ(records.size(), 2u);
    ASSERT_EQ(handedOff.size(), 2u);
    EXPECT_NE(handedOff[0].parentId(), handedOff[1].parentId());
    for (std::size_t i = 0; i < records.size(); ++i)
    {
        google::protobuf::Struct doc;
        ASSERT_TRUE(google::protobuf::util::JsonStringToMessage(
                        records[i],
                        &doc
        )
                        .ok());
        const auto& resource = doc.fields()
                                   .at("resourceSpans")
                                   .list_value()
                                   .values(0);
        const auto& scope = resource.struct_value()
                                .fields()
                                .at("scopeSpans")
                                .list_value()
                                .values(0);
        const auto& span = scope.struct_value()
                               .fields()
                               .at("spans")
                               .list_value()
                               .values(0)
                               .struct_value()
                               .fields();
        EXPECT_EQ(span.at("name").string_value(), "auth.echo");
        EXPECT_EQ(
            span.at("traceId").string_value(),
            parent->traceId()
        );
        EXPECT_EQ(
            span.at("parentSpanId").string_value(),
            parent->parentId()
        );
        EXPECT_EQ(
            span.at("spanId").string_value(),
            handedOff[i].parentId()
        );
        EXPECT_NE(handedOff[i].parentId(), parent->parentId());
        EXPECT_EQ(
            span.at("status")
                .struct_value()
                .fields()
                .at("code")
                .number_value(),
            i ? 2.0 : 1.0
        );
    }
}

TEST(RpcServerTest, InvalidTraceParentNeverReachesBusinessOrResponse)
{
    const std::string valid =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    std::vector<std::string> invalid;
    auto value = valid;
    value.replace(3, 32, 32, '0');
    invalid.push_back(value);
    value = valid;
    value.replace(36, 16, 16, '0');
    invalid.push_back(value);
    value = valid;
    value[3] = 'A';
    invalid.push_back(value);
    value = valid;
    value.replace(0, 2, "01");
    invalid.push_back(value);
    invalid.push_back(valid.substr(0, 54));
    invalid.push_back("bad");
    for (const bool strict : {false, true})
    {
        auto configured = config();
        configured.strictRequestWire = strict;
        std::atomic<int> calls{0};
        RunningServer server(configured, echo(&calls));
        for (const auto& text : invalid)
        {
            RawPeer peer(server.port());
            auto input = request();
            input.set_traceparent(text);
            peer.send(input);
            const auto output = peer.receive();
            ASSERT_TRUE(output);
            EXPECT_EQ(output->status(), arena::rpc::INVALID_ARGUMENT);
            EXPECT_TRUE(output->payload().empty());
            EXPECT_EQ(
                output->SerializeAsString().find(text),
                std::string::npos
            );
        }
        EXPECT_EQ(calls.load(), 0);
        EXPECT_EQ(server.server->stats().accepted, 0U);
    }
}

TEST(
    RpcServerTest,
    StrictRequestWireBoundsUniqueTraceParentBeforeAnyJob
)
{
    const auto base = request().SerializeAsString();
    const std::string valid =
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const auto field = std::string("\x6a\x37", 2) + valid;
    const std::vector<std::string> invalid{
        base + field + field,
        base + std::string("\x6a\x38", 2) + valid + "x",
        base + std::string("\x68\x01", 2)};
    std::atomic<int> calls{0};
    RunningServer server(strictWireConfig(), echo(&calls));
    std::uint64_t rejected = 0;
    for (const auto& body : invalid)
    {
        RawPeer peer(server.port());
        peer.sendBody(body);
        EXPECT_FALSE(peer.receive());
        ++rejected;
        ASSERT_TRUE(until(
            [&]
            {
                return server.server->stats().rejected == rejected &&
                       server.server->stats().physicalPeers == 0;
            }
        ));
        EXPECT_EQ(calls.load(), 0);
        EXPECT_EQ(server.server->stats().physicalJobs, 0U);
    }
}

TEST(
    RpcServerTest,
    StrictRequestWireAcceptsMaximumMetadataAndManifestSizedOpaquePayload
)
{
    auto configured = strictWireConfig();
    configured.service = std::string(32, 'a');
    const auto caller = std::string(32, 'l');
    const auto token = std::string(256, 's');
    const auto methodName = std::string(64, 'm');
    configured.callerTokens = {{caller, token}};
    std::atomic<int> calls{0};
    Server::Handlers handlers{
        {methodName,
         [&calls](auto input, auto, auto complete)
             -> Server::Cancellation
         {
             ++calls;
             auto output = response();
             output.set_payload(input.payload());
             complete(std::move(output));
             return {};
         }}};
    RunningServer server(configured, std::move(handlers));
    auto input = request();
    input.set_request_id(UINT64_MAX);
    input.set_correlation_id(std::string(64, 'c'));
    input.set_method(methodName);
    input.set_idempotency_key(std::string(128, 'k'));
    input.set_service_token(token);
    input.set_caller_service(caller);
    input.set_target_service(configured.service);
    input.clear_service_path();
    for (unsigned index = 0; index < maxServiceHops - 2; ++index)
        input.add_service_path(
            std::string(31, 'p') + char('a' + index)
        );
    input.add_service_path(caller);
    input.set_payload(std::string(16112, '\0'));
    ASSERT_LE(input.ByteSizeLong(), configured.maxFrame);
    RawPeer peer(server.port());
    peer.send(input);
    const auto output = peer.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::OK);
    EXPECT_EQ(output->request_id(), UINT64_MAX);
    EXPECT_EQ(output->correlation_id(), input.correlation_id());
    EXPECT_EQ(output->payload(), input.payload());
    EXPECT_EQ(calls.load(), 1);
    EXPECT_EQ(server.server->stats().accepted, 1);
    EXPECT_EQ(server.server->stats().rejected, 0);
}

TEST(
    RpcServerTest,
    StrictRequestWireAcceptsFragmentedFramesAndKeepsPayloadOpaque
)
{
    std::atomic<int> calls{0};
    RunningServer server(strictWireConfig(), echo(&calls));
    auto input = request();
    input.set_payload(std::string("\x7a\0\x7b\x7c\x08\x80", 6));
    RawPeer peer(server.port());
    peer.send(input, true);
    const auto output = peer.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::OK);
    EXPECT_EQ(output->payload(), input.payload());
    EXPECT_EQ(calls.load(), 1);
    EXPECT_EQ(server.server->stats().accepted, 1);
    EXPECT_EQ(server.server->stats().rejected, 0);
}

TEST(
    RpcServerTest,
    StrictRequestWireRejectsLiteralAmplificationBeforeAnyJob
)
{
    std::atomic<int> calls{0};
    RunningServer server(strictWireConfig(), echo(&calls));
    std::uint64_t rejected = 0;
    // Literal protobuf fields: path(10, length0), unknown(15,
    // length0), unknown(15, varint0). No protobuf parser builds these
    // fixtures.
    for (const auto key : {char(0x52), char(0x7a), char(0x78)})
    {
        std::string body;
        body.reserve(17404);
        for (unsigned index = 0; index < 8702; ++index)
        {
            body.push_back(key);
            body.push_back('\0');
        }
        RawPeer peer(server.port());
        peer.sendBody(body);
        EXPECT_FALSE(peer.receive());
        EXPECT_TRUE(peer.eof());
        ++rejected;
        ASSERT_TRUE(until(
            [&]
            {
                const auto state = server.server->stats();
                return state.rejected == rejected &&
                       state.physicalPeers == 0;
            }
        ));
        EXPECT_EQ(calls.load(), 0);
        EXPECT_EQ(server.server->stats().accepted, 0);
        EXPECT_EQ(server.server->stats().completed, 0);
        EXPECT_EQ(server.server->stats().physicalJobs, 0);
    }
}

TEST(
    RpcServerTest,
    StrictRequestWireRejectsMalformedFlatFieldsBeforeAnyJob
)
{
    const auto valid = request().SerializeAsString();
    const std::vector<std::string> malformed{
        valid + std::string(
                    "\x7a\0",
                    2
                ), // Unknown length-delimited field.
        valid + std::string("\x7b\x7c", 2), // Unknown wire group.
        valid + std::string("\x08\x48", 2), // Duplicate request_id.
        valid + std::string("\x32\0\x32\0", 4), // Duplicate payload.
        valid +
            std::string("\x30\0", 2), // Payload with wrong wire type.
        valid + std::string("\x60\x02", 2), // Boolean out of range.
        std::string(1, '\0'),               // Field zero.
        std::string(1, char(0x80)),         // Truncated key varint.
        std::string("\x08\x80", 2),  // Truncated scalar varint.
        std::string("\x32\x80", 2),  // Truncated length varint.
        std::string("\x32\x02x", 3), // Declared length past frame.
        std::string("\x08", 1) + std::string(9, char(0xff)) + char(2),
        std::string("\x08", 1) + std::string(10, char(0x80)) +
            char(0),
        std::string("\x32", 1) + std::string(9, char(0xff)) + char(2),
        std::string("\x40\x80\x80\x80\x80\x10", 6) // uint32 overflow.
    };
    std::atomic<int> calls{0};
    RunningServer server(strictWireConfig(), echo(&calls));
    std::uint64_t rejected = 0;
    for (const auto& body : malformed)
    {
        SCOPED_TRACE(rejected);
        RawPeer peer(server.port());
        peer.sendBody(body);
        EXPECT_FALSE(peer.receive());
        ++rejected;
        ASSERT_TRUE(until(
            [&]
            {
                const auto state = server.server->stats();
                return state.rejected == rejected &&
                       state.physicalPeers == 0;
            }
        ));
        EXPECT_EQ(calls.load(), 0);
        EXPECT_EQ(server.server->stats().accepted, 0);
        EXPECT_EQ(server.server->stats().physicalJobs, 0);
    }
}

TEST(
    RpcServerTest,
    StrictRequestWireBoundsMetadataAndPreservesExistingHopBoundary
)
{
    std::vector<arena::rpc::Request> oversized;
    auto input = request();
    input.set_correlation_id(std::string(65, 'c'));
    oversized.push_back(input);
    input = request();
    input.set_method(std::string(65, 'm'));
    oversized.push_back(input);
    input = request();
    input.set_idempotency_key(std::string(129, 'k'));
    oversized.push_back(input);
    input = request();
    input.set_service_token(std::string(257, 's'));
    oversized.push_back(input);
    input = request();
    input.set_caller_service(std::string(33, 'l'));
    oversized.push_back(input);
    input = request();
    input.set_target_service(std::string(33, 'a'));
    oversized.push_back(input);
    input = request();
    input.set_service_path(0, std::string(33, 'l'));
    oversized.push_back(input);
    input = request();
    for (unsigned index = 0; index < maxServiceHops; ++index)
        input.add_service_path("role" + std::to_string(index));
    oversized.push_back(input);
    std::atomic<int> calls{0};
    RunningServer server(strictWireConfig(), echo(&calls));
    std::uint64_t rejected = 0;
    for (const auto& value : oversized)
    {
        SCOPED_TRACE(rejected);
        RawPeer peer(server.port());
        peer.send(value);
        EXPECT_FALSE(peer.receive());
        ++rejected;
        ASSERT_TRUE(until(
            [&]
            {
                const auto state = server.server->stats();
                return state.rejected == rejected &&
                       state.physicalPeers == 0;
            }
        ));
        EXPECT_EQ(server.server->stats().accepted, 0);
        EXPECT_EQ(server.server->stats().physicalJobs, 0);
    }
    // Exactly8paths pass the finite wire shape but retain the
    // original semantic CALL_CYCLE response, rather than weakening
    // that gate.
    input = request();
    input.clear_service_path();
    for (unsigned index = 0; index < maxServiceHops - 1; ++index)
        input.add_service_path("role" + std::to_string(index));
    input.add_service_path("lobby");
    RawPeer peer(server.port());
    peer.send(input);
    const auto output = peer.receive();
    ASSERT_TRUE(output);
    EXPECT_EQ(output->status(), arena::rpc::CALL_CYCLE);
    EXPECT_EQ(calls.load(), 0);
    EXPECT_EQ(server.server->stats().accepted, 0);
    EXPECT_EQ(server.server->stats().physicalJobs, 0);
}

TEST(
    RpcServerTest,
    DefaultRequestWireRetainsUnknownDuplicateAndGroupCompatibility
)
{
    auto configured = config();
    EXPECT_FALSE(configured.strictRequestWire);
    std::atomic<int> calls{0};
    RunningServer server(configured, echo(&calls));
    const std::array<std::string, 3> suffixes{
        std::string("\x7a\0", 2),
        std::string("\x08\x48", 2),
        std::string("\x7b\x7c", 2)};
    for (std::size_t index = 0; index < suffixes.size(); ++index)
    {
        RawPeer peer(server.port());
        auto input = request();
        input.set_payload("legacy-wire");
        peer.sendBody(input.SerializeAsString() + suffixes[index]);
        const auto output = peer.receive();
        ASSERT_TRUE(output);
        EXPECT_EQ(output->status(), arena::rpc::OK);
        EXPECT_EQ(output->request_id(), index == 1 ? 72 : 71);
        EXPECT_EQ(output->payload(), input.payload());
        ASSERT_TRUE(until(
            [&] { return server.server->stats().physicalJobs == 0; }
        ));
    }
    EXPECT_EQ(calls.load(), 3);
    EXPECT_EQ(server.server->stats().accepted, 3);
    EXPECT_EQ(server.server->stats().rejected, 0);
}

TEST(
    RpcServerTest,
    StrictRequestWireClosesNewMalformedPeerWhileOldActualJobRetainsCredit
)
{
    struct Held
    {
        std::mutex mutex;
        Server::Completion completion;
        void finish()
        {
            Server::Completion actual;
            {
                std::lock_guard lock(mutex);
                actual = std::move(completion);
            }
            if (actual)
                actual(response());
        }
    };
    const auto held = std::make_shared<Held>();
    std::atomic<int> calls{0}, cancellations{0};
    RunningServer server(
        strictWireConfig(),
        {{"auth.echo",
          [held, &calls, &cancellations](auto, auto, auto complete)
              -> Server::Cancellation
          {
              {
                  std::lock_guard lock(held->mutex);
                  held->completion = std::move(complete);
              }
              ++calls;
              return [&cancellations] { ++cancellations; };
          }}}
    );
    server.release = [held] { held->finish(); };
    RawPeer original(server.port());
    original.send(request());
    ASSERT_TRUE(until([&] { return calls.load() == 1; }));
    original.close();
    ASSERT_TRUE(until(
        [&]
        {
            const auto state = server.server->stats();
            return cancellations.load() == 1 &&
                   state.physicalPeers == 0;
        }
    ));
    EXPECT_EQ(server.server->stats().physicalJobs, 1);
    {
        RawPeer malformed(server.port());
        malformed.sendBody(
            request().SerializeAsString() + std::string("\x7a\0", 2)
        );
        EXPECT_FALSE(malformed.receive());
        ASSERT_TRUE(until(
            [&]
            {
                const auto state = server.server->stats();
                return state.rejected == 1 &&
                       state.physicalPeers == 0;
            }
        ));
    }
    EXPECT_EQ(calls.load(), 1);
    EXPECT_EQ(server.server->stats().accepted, 1);
    EXPECT_EQ(server.server->stats().physicalJobs, 1);
    server.server->stop();
    EXPECT_FALSE(server.server->stats().stopped);
    held->finish();
    ASSERT_TRUE(until([&] { return server.server->stats().stopped; })
    );
    EXPECT_EQ(server.server->stats().completed, 1);
    EXPECT_EQ(server.server->stats().physicalJobs, 0);
    EXPECT_EQ(server.server->stats().physicalPeers, 0);
    EXPECT_EQ(server.server->stats().pendingHandlers, 0);
}

TEST(
    RpcServerTest,
    StrictRequestWireRevalidatesEverySequentialReuseCycle
)
{
    auto configured = strictWireConfig();
    configured.allowConnectionReuse = true;
    std::atomic<int> calls{0};
    RunningServer server(configured, echo(&calls));
    RawPeer peer(server.port());
    auto input = request();
    input.set_keep_alive(true);
    peer.send(input);
    const auto first = peer.receive();
    ASSERT_TRUE(first);
    EXPECT_EQ(first->status(), arena::rpc::OK);
    EXPECT_TRUE(first->keep_alive());
    ASSERT_TRUE(until(
        [&] { return server.server->stats().physicalJobs == 0; }
    ));
    input = request();
    input.set_keep_alive(true);
    input.set_request_id(72);
    peer.sendBody(
        input.SerializeAsString() + std::string("\x7a\0", 2)
    );
    EXPECT_FALSE(peer.receive());
    EXPECT_TRUE(peer.eof());
    ASSERT_TRUE(until(
        [&]
        {
            const auto state = server.server->stats();
            return state.rejected == 1 && state.physicalPeers == 0;
        }
    ));
    EXPECT_EQ(calls.load(), 1);
    EXPECT_EQ(server.server->stats().accepted, 1);
    EXPECT_EQ(server.server->stats().completed, 1);
    EXPECT_EQ(server.server->stats().physicalJobs, 0);
}

} // namespace
} // namespace arena::internal_rpc
