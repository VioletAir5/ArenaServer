#include <atomic>
#include <barrier>
#include <chrono>
#include <cstdlib>
#include <thread>

#include <google/protobuf/unknown_field_set.h>

int main(int argc, char**)
{
    using google::protobuf::UnknownFieldSet;
    if (argc == 2 && !UnknownFieldSet::default_instance().empty())
        return EXIT_FAILURE;
    std::barrier gate(3);
    std::atomic<unsigned> total{0};
    auto inspect = [&](bool fastPath)
    {
        gate.arrive_and_wait();
        if (fastPath)
            std::this_thread::sleep_for(std::chrono::milliseconds(30));
        total += static_cast<unsigned>(UnknownFieldSet::default_instance().field_count());
    };
    std::thread first(inspect, false);
    std::thread second(inspect, true);
    gate.arrive_and_wait();
    first.join();
    second.join();
    return total == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
