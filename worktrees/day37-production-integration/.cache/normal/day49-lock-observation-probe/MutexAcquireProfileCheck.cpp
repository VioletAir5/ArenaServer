#include <atomic>
#include <cassert>
#include <cerrno>
#include <chrono>
#include <mutex>
#include <thread>

namespace
{
std::mutex shared;
std::mutex independent;
std::atomic<bool> ready{};
unsigned critical{};
} // namespace

__attribute__((noinline)) void control()
{
    for (unsigned i = 0; i != 10000; ++i)
    {
        const std::lock_guard lock(independent);
        ++critical;
    }
}

__attribute__((noinline)) void waitForHolder()
{
    ready.store(true, std::memory_order_release);
    errno = EDOM;
    const std::lock_guard lock(shared);
    assert(errno == EDOM);
}

int main()
{
    using namespace std::chrono_literals;
    control();
    std::unique_lock lock(shared);
    std::thread waiter(waitForHolder);
    while (!ready.load(std::memory_order_acquire))
        std::this_thread::yield();
    std::this_thread::sleep_for(70ms);
    lock.unlock();
    waiter.join();
    assert(critical == 10000);
}
