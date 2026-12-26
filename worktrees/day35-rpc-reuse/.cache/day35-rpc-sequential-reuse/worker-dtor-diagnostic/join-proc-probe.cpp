#include <atomic>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <thread>
#include <unistd.h>
std::size_t countTasks() {
 std::size_t n=0;
 for(const auto& entry:std::filesystem::directory_iterator("/proc/self/task")){(void)entry;++n;}
 return n;
}
int main(){
 const auto initial=countTasks();
 unsigned inflated=0,visible=0;int firstTid=0;std::size_t firstCount=0;
 for(unsigned i=0;i<3000;++i){
  std::atomic<int> id{0};
  std::thread([&]{id.store(static_cast<int>(::gettid()));}).join();
  const auto count=countTasks();
  if(count>initial){++inflated;if(!firstTid){firstTid=id.load();firstCount=count;}}
  if(std::filesystem::exists("/proc/self/task/"+std::to_string(id.load())))++visible;
 }
 const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(2);
 while(countTasks()!=initial && std::chrono::steady_clock::now()<end)std::this_thread::yield();
 const auto final=countTasks();
 std::printf("{\"iterations\":3000,\"initial\":%zu,\"inflated_counts\":%u,\"joined_tid_still_visible\":%u,\"first_joined_tid\":%d,\"first_inflated_count\":%zu,\"final\":%zu}\n",initial,inflated,visible,firstTid,firstCount,final);
 return final==initial?0:1;
}
