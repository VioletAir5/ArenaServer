#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>

void snapshot(const char* phase) {
    std::cout << phase << '\n';
    for (const auto& entry : std::filesystem::directory_iterator("/proc/self/task")) {
        std::ifstream file(entry.path()/"comm");
        std::string value;
        if (std::getline(file,value))
            std::cout << value << '\n';
    }
    std::size_t descriptor_count = 0;
    for (const auto& entry : std::filesystem::directory_iterator("/proc/self/fd"))
        if (entry.is_symlink())
            ++descriptor_count;
    std::cout << "fds=" << descriptor_count << '\n';
}
int main() {
    using namespace std::chrono_literals;
    snapshot("before");
    std::thread([]{}).join();
    std::this_thread::sleep_for(100ms);
    snapshot("after");
}
