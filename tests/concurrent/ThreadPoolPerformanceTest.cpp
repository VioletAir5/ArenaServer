#include <gtest/gtest.h>

#include "concurrent/ThreadPool.h"

#include <atomic>
#include <chrono>
#include <iostream>
#include <vector>

namespace service::test
{

TEST(ThreadPoolPerformanceTest, SingleProducer)
{
    constexpr size_t workerCount = 4;
    constexpr size_t queueSize = 65536;
    constexpr size_t taskCount = 1'000'000;

    ThreadPool pool(workerCount, queueSize);
    pool.start();

    std::atomic<size_t> completed{0};

    const auto start =
        std::chrono::steady_clock::now();

    for (size_t i = 0; i < taskCount; ++i)
    {
        pool.submit([&completed] {
            completed.fetch_add(
                1,
                std::memory_order_relaxed
            );
        });
    }

    pool.shutdown();

    const auto end =
        std::chrono::steady_clock::now();

    const std::chrono::duration<double> elapsed =
        end - start;

    const double throughput =
        static_cast<double>(taskCount)
        / elapsed.count();

    std::cout
        << "\n[ThreadPool Single Producer]\n"
        << "Workers:     " << workerCount << '\n'
        << "Tasks:       " << taskCount << '\n'
        << "Time:        " << elapsed.count() << " sec\n"
        << "Throughput:  "
        << static_cast<size_t>(throughput)
        << " tasks/sec\n";

    EXPECT_EQ(completed.load(), taskCount);
}

TEST(ThreadPoolPerformanceTest, MultiProducer)
{
    constexpr size_t workerCount = 4;
    constexpr size_t producerCount = 4;

    constexpr size_t queueSize = 65536;

    constexpr size_t taskCount = 1'000'000;
    constexpr size_t tasksPerProducer =
        taskCount / producerCount;

    ThreadPool pool(workerCount, queueSize);
    pool.start();

    std::atomic<size_t> completed{0};

    std::vector<std::thread> producers;
    producers.reserve(producerCount);

    const auto start =
        std::chrono::steady_clock::now();

    for (size_t i = 0; i < producerCount; ++i)
    {
        producers.emplace_back([&] {
            for (size_t j = 0;
                 j < tasksPerProducer;
                 ++j)
            {
                pool.submit([&completed] {
                    completed.fetch_add(
                        1,
                        std::memory_order_relaxed
                    );
                });
            }
        });
    }

    for (auto& producer : producers)
    {
        producer.join();
    }

    pool.shutdown();

    const auto end =
        std::chrono::steady_clock::now();

    const std::chrono::duration<double> elapsed =
        end - start;

    const double throughput =
        static_cast<double>(taskCount)
        / elapsed.count();

    std::cout
        << "\n[ThreadPool Multi Producer]\n"
        << "Workers:     " << workerCount << '\n'
        << "Producers:   " << producerCount << '\n'
        << "Tasks:       " << taskCount << '\n'
        << "Time:        " << elapsed.count() << " sec\n"
        << "Throughput:  "
        << static_cast<size_t>(throughput)
        << " tasks/sec\n";

    EXPECT_EQ(completed.load(), taskCount);
}

}