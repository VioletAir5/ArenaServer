#include <utility>
#include <boost/asio/io_context.hpp>
#include "runtime/TimerCancellation.h"
#include <cassert>
int main()
{
    boost::asio::io_context owner;
    boost::asio::steady_timer timer(owner);
    timer.expires_after(std::chrono::hours(1));
    bool completed = false;
    timer.async_wait([&](const boost::system::error_code& value) {
        assert(value == boost::asio::error::operation_aborted);
        completed = true;
    });
    boost::system::error_code result = boost::asio::error::operation_aborted;
    arena::runtime::cancelTimer(timer, result);
    assert(!result && !completed);
    owner.run();
    assert(completed);
}
