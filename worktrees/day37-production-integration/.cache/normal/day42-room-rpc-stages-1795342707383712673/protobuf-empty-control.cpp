#include <atomic>
#include <barrier>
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
    auto inspect = [&]
    {
        gate.arrive_and_wait();
        total += static_cast<unsigned>(UnknownFieldSet::default_instance().field_count());
    };
    std::thread first(inspect);
    std::thread second(inspect);
    gate.arrive_and_wait();
    first.join();
    second.join();
    return total == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
