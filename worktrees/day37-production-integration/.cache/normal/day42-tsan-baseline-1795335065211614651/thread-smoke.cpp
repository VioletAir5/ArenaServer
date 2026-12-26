#include <atomic>
#include <thread>
int main() {
    std::atomic<int> value{};
    std::thread writer([&]{ value.store(42); });
    writer.join();
    return value.load() != 42;
}
