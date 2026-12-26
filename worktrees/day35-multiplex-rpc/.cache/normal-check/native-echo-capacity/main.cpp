#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <boost/asio/io_context.hpp>
#include <boost/asio/executor_work_guard.hpp>
#include "rpc/MultiplexedClient.h"
#include "rpc/MultiplexedServer.h"

using namespace arena::internal_rpc;
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;
int main()
{
    constexpr std::size_t target = 100000;
    constexpr std::size_t window = 960;
    const std::string token(48, 'k');
    const std::string body(32, 'm');
    boost::asio::io_context io;
    Tcp::acceptor listener(io, {boost::asio::ip::address_v4::loopback(), 0});
    Tcp::socket clientSocket(io);
    clientSocket.connect(listener.local_endpoint());
    auto serverSocket = listener.accept();
    listener.close();
    MultiplexedChannel::Limits limits{16 * 1024, 4096, 4 * 1024 * 1024};
    Server::Config options;
    options.service = "lobby";
    options.callerTokens.emplace("gateway", token);
    options.maxActive = 1024;
    options.strictRequestWire = true;
    MultiplexedServer server(std::move(serverSocket), std::move(options),
        {{"lobby.echo", [](arena::rpc::Request request, Context, Server::Completion complete) {
            arena::rpc::Response response;
            response.set_payload(std::move(*request.mutable_payload()));
            complete(std::move(response));
            return Server::Cancellation{};
        }}}, limits);
    MultiplexedClient client(std::move(clientSocket), {1024, limits});
    std::condition_variable progress;
    std::mutex mutex;
    std::size_t pending = 0, synchronous = 0, asynchronous = 0, attempts = 0;
    std::vector<std::int64_t> latency;
    latency.reserve(target);
    server.start();
    client.start();
    auto work = boost::asio::make_work_guard(io);
    std::jthread first([&] { io.run(); });
    std::jthread second([&] { io.run(); });
    const auto begin = Clock::now();
    const auto end = begin + 35s;
    for (; attempts < target; ++attempts)
    {
        {
            std::unique_lock lock(mutex);
            if (!progress.wait_until(lock, end, [&] { return pending < window; }) ||
                Clock::now() >= end)
                break;
            ++pending;
        }
        arena::rpc::Request request;
        request.set_method("lobby.echo");
        request.set_caller_service("gateway");
        request.set_target_service("lobby");
        request.set_service_token(token);
        request.set_payload(body);
        const auto sent = Clock::now();
        if (!client.call(std::move(request), {}, [&, sent](auto response) {
            const auto lag = std::chrono::duration_cast<std::chrono::microseconds>(
                Clock::now() - sent).count();
            {
                std::lock_guard lock(mutex);
                if (response.status() == arena::rpc::OK && response.payload() == body)
                    latency.push_back(lag);
                else
                    ++asynchronous;
                --pending;
            }
            progress.notify_one();
        }))
        {
            std::lock_guard lock(mutex);
            ++synchronous;
            --pending;
        }
    }
    bool completed;
    {
        std::unique_lock lock(mutex);
        completed = progress.wait_until(lock, end + 2s, [&] { return pending == 0; });
    }
    const auto elapsed = std::chrono::duration<double>(Clock::now() - begin).count();
    client.stop();
    server.stop();
    const auto until = Clock::now() + 3s;
    while ((!client.stats().stopped || !server.stats().stopped) && Clock::now() < until)
        std::this_thread::sleep_for(1ms);
    const auto clientStats = client.stats();
    const auto serverStats = server.stats();
    work.reset();
    if (!clientStats.stopped || !serverStats.stopped)
        io.stop();
    first.join();
    second.join();

    std::sort(latency.begin(), latency.end());
    const auto p99 = latency.empty() ? 0 : latency.at(((latency.size() * 99 + 99) / 100) - 1);
    std::cout << std::fixed << std::setprecision(6)
              << "{\"attempted\":" << attempts << ",\"completed_ok\":" << latency.size()
              << ",\"sync_rejected\":" << synchronous << ",\"async_error\":" << asynchronous
              << ",\"elapsed_seconds\":" << elapsed
              << ",\"echo_per_second\":" << latency.size() / elapsed
              << ",\"echo_p99_us\":" << p99 << ",\"server_accepted\":" << serverStats.accepted
              << ",\"server_completed\":" << serverStats.completed << ",\"client_active\":"
              << clientStats.active << ",\"server_active\":" << serverStats.active
              << ",\"drained\":" << (clientStats.stopped && serverStats.stopped ? "true" : "false")
              << "}\n";
    return completed && clientStats.stopped && serverStats.stopped ? 0 : 1;
}
