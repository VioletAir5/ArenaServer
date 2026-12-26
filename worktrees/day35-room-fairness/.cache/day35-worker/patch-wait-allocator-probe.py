from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness');p=root/'tests/room/RoomWorkerTest.cpp';s=p.read_text().replace('#include <boost/asio/io_context.hpp>','#include <boost/asio/io_context.hpp>\n#include <boost/asio/detail/thread_info_base.hpp>');point=s.index('extern "C" int __real_fdatasync(int);')
s=s[:point]+'''extern "C" void* realWaitAllocation(boost::asio::detail::thread_info_base*,std::size_t) asm("__real__ZN5boost4asio6detail16thread_info_base8allocateEPS2_m");
extern "C" void* wrappedWaitAllocation(boost::asio::detail::thread_info_base*,std::size_t) asm("__wrap__ZN5boost4asio6detail16thread_info_base8allocateEPS2_m");
extern "C" void* wrappedWaitAllocation(boost::asio::detail::thread_info_base* info,std::size_t size)
{
    if(failScheduling.load()==1)
    {
        void* frames[32];const auto n=::backtrace(frames,32);
        for(int i=0;i<n;++i)
        {
            Dl_info symbol{};
            if(::dladdr(frames[i],&symbol)&&symbol.dli_sname&&std::strcmp(symbol.dli_sname,"_ZN7service4room10RoomWorker5State14armComputePollEv")==0 && failScheduling.exchange(0))
            {++failedScheduling;throw std::bad_alloc{};}
        }
    }
    return realWaitAllocation(info,size);
}
'''+s[point:];p.write_text(s)
p=root/'tests/room/CMakeLists.txt';s=p.read_text().replace('-Wl,--wrap=_Znwm','-Wl,--wrap=_Znwm -Wl,--wrap=_ZN5boost4asio6detail16thread_info_base8allocateEPS2_m');p.write_text(s)
p=root/'.cache/day35-worker/run-focused.py';s=p.read_text().replace("link[1:1]=['-rdynamic'","link.insert(1,'-Wl,--wrap=_ZN5boost4asio6detail16thread_info_base8allocateEPS2_m')\nlink[1:1]=['-rdynamic'");p.write_text(s)