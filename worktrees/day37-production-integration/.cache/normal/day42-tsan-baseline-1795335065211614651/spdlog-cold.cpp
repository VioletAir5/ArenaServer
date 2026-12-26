#include <barrier>
#include <string_view>
#include <thread>
#include <vector>
#include <spdlog/spdlog.h>

int main(int argc, char** argv) {
    if (argc > 1 && std::string_view(argv[1]) == "warm")
        (void)spdlog::default_logger();
    constexpr int count = 24;
    std::barrier start(count);
    std::vector<std::thread> workers;
    for (int i=0;i<count;++i)
        workers.emplace_back([&,i] {
            start.arrive_and_wait();
            spdlog::info("normal initialization {}", i);
        });
    for (auto& worker : workers)
        worker.join();
}
