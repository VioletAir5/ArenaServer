#include <gtest/gtest.h>

#include "concurrent/ThreadPool.h"

#include <atomic>
#include <chrono>
#include <future>
#include <stdexcept>
#include <thread>
#include <vector>

using namespace std::chrono_literals;


namespace 
{
    
    class TestThreadPool : public service::ThreadPool
    {
    public:
        using ThreadPool::ThreadPool;
    
        std::atomic<int> workerStarts{0};
        std::atomic<int> workerStops{0};
        std::atomic<int> beforeCount{0};
        std::atomic<int> afterCount{0};
    
    protected:
        void onWorkerStart() noexcept override
        {
            workerStarts.fetch_add(
                1,
                std::memory_order_relaxed
            );
        }
    
        void onWorkerStop() noexcept override
        {
            workerStops.fetch_add(
                1,
                std::memory_order_relaxed
            );
        }
    
        void beforeExecute(service::Task&) noexcept override
        {
            beforeCount.fetch_add(
                1,
                std::memory_order_relaxed
            );
        }
    
        void afterExecute() noexcept override
        {
            afterCount.fetch_add(
                1,
                std::memory_order_relaxed
            );
        }
    };
} // namespace 

namespace service::test
{

TEST(ThreadPoolTest, StartAndShutdown)
{
    ThreadPool pool(4, 100);

    EXPECT_NO_THROW(pool.start());
    EXPECT_NO_THROW(pool.shutdown());
}

TEST(ThreadPoolTest, CannotStartTwice)
{
    ThreadPool pool(4, 100);

    pool.start();

    EXPECT_THROW(
        pool.start(),
        std::runtime_error
    );

    pool.shutdown();
}

TEST(ThreadPoolTest, SubmitReturnsFutureResult)
{
    ThreadPool pool(4, 100);
    pool.start();

    auto future = pool.submit([] {
        return 42;
    });

    EXPECT_EQ(future.get(), 42);

    pool.shutdown();
}

TEST(ThreadPoolTest, SubmitTaskWithArguments)
{
    ThreadPool pool(4, 100);
    pool.start();

    auto future = pool.submit(
        [](int a, int b) {
            return a + b;
        },
        10,
        20
    );

    EXPECT_EQ(future.get(), 30);

    pool.shutdown();
}

TEST(ThreadPoolTest, SubmitVoidTask)
{
    ThreadPool pool(4, 100);
    pool.start();

    std::atomic<int> value{0};

    auto future = pool.submit([&value] {
        value.store(123);
    });

    future.get();

    EXPECT_EQ(value.load(), 123);

    pool.shutdown();
}

TEST(ThreadPoolTest, MultipleTasksReturnCorrectResults)
{
    ThreadPool pool(4, 100);
    pool.start();

    constexpr int taskCount = 1000;

    std::vector<std::future<int>> futures;
    futures.reserve(taskCount);

    for (int i = 0; i < taskCount; ++i)
    {
        futures.emplace_back(
            pool.submit([i] {
                return i * 2;
            })
        );
    }

    for (int i = 0; i < taskCount; ++i)
    {
        EXPECT_EQ(futures[i].get(), i * 2);
    }

    pool.shutdown();
}

TEST(ThreadPoolTest, TaskExceptionPropagatesThroughFuture)
{
    ThreadPool pool(4, 100);
    pool.start();

    auto future = pool.submit([]() -> int {
        throw std::runtime_error("task failed");
    });

    EXPECT_THROW(
        future.get(),
        std::runtime_error
    );

    pool.shutdown();
}

TEST(ThreadPoolTest, RejectSubmitBeforeStart)
{
    ThreadPool pool(4, 100);

    EXPECT_THROW(
        pool.submit([] {
            return 42;
        }),
        std::runtime_error
    );
}

TEST(ThreadPoolTest, RejectSubmitAfterShutdown)
{
    ThreadPool pool(4, 100);

    pool.start();
    pool.shutdown();

    EXPECT_THROW(
        pool.submit([] {
            return 42;
        }),
        std::runtime_error
    );
}

TEST(ThreadPoolTest, GracefulShutdownCompletesQueuedTasks)
{
    ThreadPool pool(4, 1000);
    pool.start();

    constexpr int taskCount = 500;

    std::atomic<int> completed{0};

    for (int i = 0; i < taskCount; ++i)
    {
        pool.submit([&completed] {
            std::this_thread::sleep_for(100us);
            completed.fetch_add(1, std::memory_order_relaxed);
        });
    }

    pool.shutdown();

    EXPECT_EQ(completed.load(), taskCount);
}

TEST(ThreadPoolTest, ConcurrentSubmit)
{
    ThreadPool pool(4, 1000);
    pool.start();

    constexpr int producerCount = 4;
    constexpr int tasksPerProducer = 250;

    std::atomic<int> completed{0};

    std::vector<std::thread> producers;

    for (int i = 0; i < producerCount; ++i)
    {
        producers.emplace_back([&] {
            for (int j = 0; j < tasksPerProducer; ++j)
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

    EXPECT_EQ(
        completed.load(),
        producerCount * tasksPerProducer
    );
}

TEST(ThreadPoolTest, MultipleShutdownIsSafe)
{
    ThreadPool pool(4, 100);

    pool.start();

    EXPECT_NO_THROW(pool.shutdown());
    EXPECT_NO_THROW(pool.shutdown());
}

TEST(ThreadPoolTest, ShutdownBeforeStartIsSafe)
{
    ThreadPool pool(4, 100);

    EXPECT_NO_THROW(pool.shutdown());
}

TEST(ThreadPoolTest, DestructorPerformsGracefulShutdown)
{
    std::atomic<int> completed{0};

    {
        ThreadPool pool(4, 100);

        pool.start();

        for (int i = 0; i < 50; ++i)
        {
            pool.submit([&completed] {
                std::this_thread::sleep_for(100us);
                completed.fetch_add(
                    1,
                    std::memory_order_relaxed
                );
            });
        }
    }

    EXPECT_EQ(completed.load(), 50);
}

TEST(ThreadPoolTest, WorkerHooksAreCalled)
{
    constexpr int workerCount = 4;
    constexpr int taskCount = 100;

    TestThreadPool pool(workerCount, 200);

    pool.start();

    std::vector<std::future<void>> futures;

    for (int i = 0; i < taskCount; ++i)
    {
        futures.emplace_back(
            pool.submit([] {})
        );
    }

    for (auto& future : futures)
    {
        future.get();
    }

    pool.shutdown();

    EXPECT_EQ(pool.workerStarts.load(), workerCount);
    EXPECT_EQ(pool.workerStops.load(), workerCount);

    EXPECT_EQ(pool.beforeCount.load(), taskCount);
    EXPECT_EQ(pool.afterCount.load(), taskCount);
}

} // namespace service::test

