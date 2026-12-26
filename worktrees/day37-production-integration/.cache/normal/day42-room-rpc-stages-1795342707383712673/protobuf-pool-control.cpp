#include <atomic>
#include <barrier>
#include <chrono>
#include <cstdlib>
#include <thread>

#include <google/protobuf/descriptor.h>

int main(int argc, char**)
{
    using google::protobuf::DescriptorPool;
    if (argc == 2)
        (void)DescriptorPool::generated_pool();
    std::barrier gate(3);
    std::atomic<unsigned> total{0};
    auto inspect = [&](bool fastPath)
    {
        gate.arrive_and_wait();
        if (fastPath)
            std::this_thread::sleep_for(std::chrono::milliseconds(30));
        total += static_cast<unsigned>(DescriptorPool::generated_pool()->FindFileByName("google/protobuf/descriptor.proto") == nullptr);
    };
    std::thread first(inspect, false);
    std::thread second(inspect, true);
    gate.arrive_and_wait();
    first.join();
    second.join();
    return total == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
