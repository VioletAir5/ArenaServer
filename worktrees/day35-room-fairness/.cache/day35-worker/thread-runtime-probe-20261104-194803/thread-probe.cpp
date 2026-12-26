
#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <pthread.h>
#include <string>
#include <thread>
#include <unistd.h>
void tasks(const char* phase)
{
    std::cout<<"{\"phase\":\""<<phase<<"\",\"pid\":"<<::getpid()<<",\"tasks\":[";
    bool first=true;
    for(const auto& entry:std::filesystem::directory_iterator("/proc/self/task"))
    {
        std::ifstream comm(entry.path()/"comm"),wchan(entry.path()/"wchan");
        std::string name="<gone>",wait="<gone>";std::getline(comm,name);std::getline(wchan,wait);
        if(!first)std::cout<<",";first=false;
        std::cout<<"{\"tid\":"<<entry.path().filename().string()<<",\"comm\":\""<<name<<"\",\"wchan\":\""<<wait<<"\"}";
    }
    std::cout<<"]}\n"<<std::flush;
}
int main()
{
    pthread_setname_np(pthread_self(),"micro-main");
    tasks("before");
    std::atomic<bool> entered{false},release{false};
    std::thread worker([&]{pthread_setname_np(pthread_self(),"micro-child");entered.store(true);entered.notify_all();release.wait(false);});
    entered.wait(false);tasks("during");release.store(true);release.notify_all();worker.join();
    tasks("after-join");std::this_thread::sleep_for(std::chrono::milliseconds(100));tasks("after-join-100ms");
}
